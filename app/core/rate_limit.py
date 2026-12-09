"""
限流中间件
基于内存的简单限流，防止暴力破解

关键设计：
    中间件位于应用异常处理器（ExceptionMiddleware）作用域之外，
    在这里 raise HTTPException 不会经过注册的异常处理器，会被最外层
    ServerErrorMiddleware 捕获变成 500。因此超限时必须直接返回响应，
    而不能抛异常。
"""
import time
from collections import defaultdict
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.logging import logger
from app.core.response import ErrorResponse


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    限流中间件：对指定路径进行请求频率限制
    """

    def __init__(
        self,
        app,
        path_limits: dict = None,
        default_limit: int = 60,
        default_window: int = 60,
    ):
        """
        :param path_limits: 路径限流配置 {路径前缀: (窗口秒数, 最大请求数)}
        :param default_limit: 默认窗口内最大请求数
        :param default_window: 默认窗口秒数
        """
        super().__init__(app)
        self.path_limits = path_limits or {
            "/api/v1/auth/login": (60, 10),      # 登录：60秒内最多10次
            "/api/v1/auth/refresh": (60, 20),    # 刷新：60秒内最多20次
            "/api/v1/auth/change-password": (60, 5),   # 免登录改密：防原密码爆破
            "/api/v1/auth/account-apply": (600, 3),    # 账号申请：10分钟内最多3次
        }
        self.default_limit = default_limit
        self.default_window = default_window
        # {ip: {path_prefix: [(timestamp, ...)]}}
        self._requests: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        # 惰性清理计数：每处理 N 次命中限流路径的请求，回收一次过期状态，
        # 避免不再访问的 IP 永久驻留内存导致无界增长
        self._cleanup_interval = 100
        self._request_count = 0

    async def dispatch(self, request: Request, call_next):
        # 只对配置的路径进行限流
        matched_prefix = None
        for prefix in self.path_limits:
            if request.url.path.startswith(prefix):
                matched_prefix = prefix
                break

        if matched_prefix is None:
            return await call_next(request)

        client_ip = request.client.host if request.client else "unknown"
        window, limit = self.path_limits[matched_prefix]
        now = time.time()

        # 定期回收过期状态，防止内存无界增长
        self._request_count += 1
        if self._request_count >= self._cleanup_interval:
            self._cleanup_expired(now)
            self._request_count = 0

        # 清理过期记录
        records = self._requests[client_ip][matched_prefix]
        self._requests[client_ip][matched_prefix] = [
            t for t in records if now - t < window
        ]

        # 检查是否超限：直接返回统一格式的 429 响应
        # （不能在中间件里 raise HTTPException，异常不会经过应用注册的异常处理器）
        active_records = self._requests[client_ip][matched_prefix]
        if len(active_records) >= limit:
            logger.warning(f"限流触发: IP={client_ip}, path={matched_prefix}, count={len(active_records)}")
            return JSONResponse(
                status_code=429,
                content=ErrorResponse(
                    code=429,
                    message="请求过于频繁，请稍后再试",
                    data=None,
                ).dict(),
            )

        # 记录本次请求
        active_records.append(now)

        return await call_next(request)

    def _cleanup_expired(self, now: float) -> None:
        """
        回收所有路径下过期的时间戳记录，并删除已清空的 IP 条目
        """
        empty_ips = []
        for ip, paths in self._requests.items():
            for prefix in list(paths.keys()):
                window, _ = self.path_limits.get(prefix, (self.default_window, self.default_limit))
                paths[prefix] = [t for t in paths[prefix] if now - t < window]
                if not paths[prefix]:
                    del paths[prefix]
            if not paths:
                empty_ips.append(ip)
        for ip in empty_ips:
            del self._requests[ip]
