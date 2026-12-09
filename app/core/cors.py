"""
全局 CORS 模块
==============
项目曾使用 Starlette CORSMiddleware，但它注册后位于异常处理作用域之外
的中间件链中间：当 BaseHTTPMiddleware（日志/限流）参与时，路由抛异常产生的
错误响应可能绕过 CORS 加头，浏览器把 500 误报为
"No 'Access-Control-Allow-Origin' header"（CORS 拦截假象）。

本模块基于同样的配置参数实现一个纯 ASGI CORS 包装器，注册在所有中间件
最外层（main.py 中最后 add_middleware），保证**任何响应**——包括全局异常
处理器产出的 400/401/404/500——都携带 CORS 头。

行为与 Starlette CORSMiddleware 对齐：
- 白名单匹配（精确 origin）或 "*" 全放行
- allow_credentials=True 时回显具体 Origin（不与 * 共用）
- 预检 OPTIONS 直接短路返回 200，带 allow-methods/headers/max-age
"""
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import logger
from app.core.response import ErrorResponse
from app.schemas.exception import ErrorCode


class GlobalCORSMiddleware:
    """纯 ASGI CORS 中间件：挂在最外层，覆盖所有成功/错误响应"""

    def __init__(
        self,
        app: ASGIApp,
        allow_origins: list = None,
        allow_credentials: bool = True,
        allow_methods: list = None,
        allow_headers: list = None,
        max_age: int = 600,
    ):
        self.app = app
        self.allow_all = "*" in (allow_origins or [])
        self.allow_origins = set(allow_origins or [])
        self.allow_credentials = allow_credentials
        # "*" 展开为显式方法列表：携带凭据时浏览器不认通配符
        methods = allow_methods or ["GET"]
        if "*" in methods:
            methods = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
        self.allow_methods = ", ".join(sorted(m.upper() for m in methods))
        # "*" 表示放行任意请求头
        self.allow_all_headers = "*" in (allow_headers or [])
        self.allow_headers = ", ".join(sorted(h.lower() for h in (allow_headers or [])))
        self.max_age = max_age

    def _origin_allowed(self, origin: str) -> bool:
        return self.allow_all or origin in self.allow_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        origin = headers.get("origin", "")

        # 同源请求（无 Origin 头）或不在白名单：原样放行，不加任何 CORS 头
        if not origin or not self._origin_allowed(origin):
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        # 预检请求：直接短路响应（不进入后续中间件/路由）
        if method == "OPTIONS" and "access-control-request-method" in headers:
            response = PlainTextResponse("OK", status_code=200)
            self._apply_preflight_headers(response.headers, origin, headers)
            await response(scope, receive, send)
            return

        # 实际请求：拦截响应头阶段，统一注入 CORS 头（含异常处理器产出的响应）
        async def send_with_cors(message: Message):
            if message["type"] == "http.response.start":
                resp_headers = MutableHeaders(scope=message)
                self._apply_simple_headers(resp_headers, origin, headers)
            await send(message)

        try:
            await self.app(scope, receive, send_with_cors)
        except Exception as exc:
            # 异常穿透到最外层（绕过了应用异常处理器）时，由本层直接渲染
            # 统一错误信封并带上 CORS 头，避免 ServerErrorMiddleware 产出无头响应
            # 导致浏览器把 500 误报为 CORS 拦截
            # 异常信息作为格式化参数传入（而非 f-string 拼接），
            # 避免消息内包含 {}（如 SQLAlchemy 参数 {'pk_1': 1}）时 loguru 误当占位符报 KeyError
            logger.opt(exception=True).error(
                "CORS 外层兜底捕获异常：{} {} - {}", scope['method'], scope['path'], exc
            )
            error = JSONResponse(
                status_code=500,
                content=ErrorResponse(
                    code=ErrorCode.SERVER_ERROR,
                    message="服务器内部错误，请稍后再试",
                    data=None,
                ).dict(),
            )

            async def send_error_with_cors(message: Message):
                if message["type"] == "http.response.start":
                    self._apply_simple_headers(MutableHeaders(scope=message), origin, headers)
                await send(message)

            await error(scope, receive, send_error_with_cors)

    def _apply_simple_headers(self, resp: MutableHeaders, origin: str, req: Headers):
        resp["Access-Control-Allow-Origin"] = "*" if (self.allow_all and not self.allow_credentials) else origin
        if self.allow_credentials:
            resp["Access-Control-Allow-Credentials"] = "true"
        resp.add_vary_header("Origin")
        # 暴露自定义响应头给前端 JS 读取（日志中间件写入的追踪头）
        resp["Access-Control-Expose-Headers"] = "X-Request-ID, X-Response-Time"

    def _apply_preflight_headers(self, resp: MutableHeaders, origin: str, req: Headers):
        resp["Access-Control-Allow-Origin"] = "*" if (self.allow_all and not self.allow_credentials) else origin
        if self.allow_credentials:
            resp["Access-Control-Allow-Credentials"] = "true"
        resp.add_vary_header("Origin")
        resp["Access-Control-Allow-Methods"] = self.allow_methods
        resp["Access-Control-Max-Age"] = str(self.max_age)
        requested = req.get("access-control-request-headers", "")
        # 回显请求头（等效于放行任意头）：携带凭据时浏览器不认 "*" 通配符
        if (self.allow_all_headers or self.allow_headers) and requested:
            resp["Access-Control-Allow-Headers"] = requested
        elif self.allow_headers:
            resp["Access-Control-Allow-Headers"] = self.allow_headers
