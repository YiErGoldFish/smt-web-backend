"""
全局中间件模块
==============
本模块提供FastAPI应用的中间件功能，主要包括：
- 请求日志中间件：记录每个请求的开始和结束
- 请求ID追踪：为每个请求生成唯一ID，便于日志追踪
- 性能监控：记录请求处理时间

中间件执行流程：
---------------
1. 请求到达时：
   - 生成或获取request_id（从请求头X-Request-ID）
   - 将request_id存入上下文变量（ContextVar）
   - 记录请求开始日志（方法、路径、request_id）
   - 记录开始时间

2. 处理请求：
   - 调用下一个中间件或路由处理器
   - 捕获异常并记录

3. 响应返回时：
   - 计算处理时间
   - 记录请求完成日志（状态码、处理时间、request_id）
   - 将request_id和处理时间添加到响应头

使用示例：
    # 在main.py中注册中间件
    app.middleware("http")(request_logging_middleware)
    
    # 在业务代码中获取request_id
    request_id = request.state.request_id

响应头说明：
- X-Request-ID: 请求唯一标识，便于追踪
- X-Response-Time: 请求处理时间（秒），便于性能监控

注意：
    request_id使用ContextVar存储，可在异步环境中安全传递，
    日志模块会自动从ContextVar中读取request_id并添加到日志中。
"""

from app.core.logging import logger
from app.core.context import request_id_context_var
from fastapi import Request
import asyncio
import re
import traceback
import uuid
import time


async def request_logging_middleware(request: Request, call_next):
    supplied_id = request.headers.get("X-Request-ID", "")
    request_id = supplied_id if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", supplied_id) else str(uuid.uuid4())
    context_token = request_id_context_var.set(request_id)
    request.state.request_id = request_id
    start_time = time.perf_counter()
    method, path = request.method, request.url.path

    try:
        logger.info("Request started | {} {!r} | request_id={}", method, path, request_id)
        response = await call_next(request)
        process_time = time.perf_counter() - start_time
        level = "ERROR" if response.status_code >= 500 else "WARNING" if process_time >= 5 else "INFO"
        logger.log(level, "Request finished | {} {!r} | status={} | duration={:.4f}s | request_id={}",
                   method, path, response.status_code, process_time, request_id)
        response.headers["X-Response-Time"] = f"{process_time:.4f}s"
        response.headers["X-Request-ID"] = request_id
        return response
    except asyncio.CancelledError:
        logger.warning("Request cancelled | {} {!r} | duration={:.4f}s | request_id={}",
                       method, path, time.perf_counter() - start_time, request_id)
        raise
    except Exception as exc:
        # 异常原文可能包含 SQL 参数或凭据，只记录类型和调用位置。
        stack = " > ".join(f"{frame.filename}:{frame.lineno}:{frame.name}" for frame in traceback.extract_tb(exc.__traceback__))
        logger.error("Request failed | {} {!r} | duration={:.4f}s | error_type={} | stack={} | request_id={}",
                     method, path, time.perf_counter() - start_time, type(exc).__name__, stack, request_id)
        raise
    finally:
        request_id_context_var.reset(context_token)


