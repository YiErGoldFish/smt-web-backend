"""
全局异常处理模块
================
本模块提供FastAPI应用的全局异常处理机制，确保所有异常都能被捕获并返回统一格式的错误响应。

异常处理优先级（从高到低）：
--------------------------
1. BusinessException: 自定义业务异常（优先级最高）
   - 用于业务逻辑中的可控异常
   - 返回自定义的错误码和消息
   - HTTP状态码可自定义（默认200）

2. RequestValidationError: FastAPI参数验证异常
   - 请求参数不符合Schema定义时触发
   - 返回详细的参数错误信息
   - HTTP状态码：400

3. StarletteHTTPException: HTTP异常（404、405等）
   - 路由不存在、方法不允许等HTTP错误
   - 返回标准HTTP错误响应
   - HTTP状态码：对应的HTTP错误码

4. Exception: 所有未捕获的Python异常（兜底）
   - 捕获所有未被上述处理器捕获的异常
   - 返回通用错误消息，详细信息只记录日志
   - HTTP状态码：500

错误响应格式：
-------------
{
    "code": 错误码,
    "message": 错误消息,
    "data": 错误详情（可选）
}

使用示例：
    # 在业务代码中抛出异常
    from app.schemas.exception import BusinessException, ErrorCode
    
    if user is None:
        raise BusinessException(
            code=ErrorCode.USER_NOT_EXIST,
            message="用户不存在",
            status_code=401
        )
    
    # 在main.py中注册异常处理器
    from app.core.exceptions_handler import register_globel_exception_handles
    register_globel_exception_handles(app)

注意：
    所有异常都会被记录到日志中，
    生产环境只返回通用错误消息，避免暴露敏感信息。
"""

from fastapi import Request,FastAPI
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.status import HTTP_500_INTERNAL_SERVER_ERROR
from app.core.logging import logger
from app.core.response import ErrorResponse
from app.schemas.exception import BusinessException,ErrorCode

def register_globel_exception_handles(app:FastAPI):
    """
    注册全局异常处理器
    
    为FastAPI应用注册所有异常处理器，
    确保所有异常都能被捕获并返回统一格式的错误响应。
    
    参数：
        app: FastAPI应用实例
        
    使用示例：
        app = FastAPI()
        register_globel_exception_handles(app)
    
    注意：
        异常处理器按优先级从高到低注册，
        优先级高的处理器会优先捕获异常。
    """

    # 处理自定义业务异常（优先级最高）
    @app.exception_handler(BusinessException)
    async def business_exception_handler(request:Request,exc:BusinessException):
        """
        处理业务异常
        :param request:
        :param exc:
        :return:
        """
        logger.error("BusinessException: {} {} - {}", request.method, request.url, exc)

        return JSONResponse(
            status_code = exc.status_code,
            content = ErrorResponse(
                code = exc.code,
                message = exc.message,
                data = exc.data
            ).dict()
        )

    # 处理FastAPI参数验证异常
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request:Request,exc:RequestValidationError):
        """
        处理参数验证异常
        :param request:
        :param exc:
        :return:
        """
        errors=[]
        for err in exc.errors():
            field="->".join(map(str,err["loc"]))
            errors.append(f"{field}:{err['msg']}")
        error_msg ="参数校验失败"+";".join(errors)
        logger.error("{} {} - {}", request.method, request.url, error_msg)

        return JSONResponse(
            status_code = 400,
            content = ErrorResponse(
                code = ErrorCode.PARAM_ERROR,
                message = "参数错误",
                data = exc.errors()
            ).dict()
        )

    # 处理Starlette所有HTTP异常（关键！覆盖404/405/413等所有HTTP错误）
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request:Request,exc:StarletteHTTPException):
        """
        覆盖 FastAPI默认的HTTP错误格式，包括404、405等
        :param request:
        :param exc:
        :return:
        """
        # Token 过期（401 + "Token已过期"）是正常刷新流程，仅 WARN 级别记录，不打印堆栈
        # 未携带凭据（401 + "Not authenticated"）多为前端登录竞态（新 token 写入前
        # 组件即发请求），拦截器会自动 refresh 兜底重试，同样降级为 WARN
        if exc.status_code == 401 and exc.detail in ("Token已过期", "Not authenticated"):
            logger.warning("{} {} - {}", request.method, request.url, exc.detail)
        else:
            # 日志参数用占位符传入（而非 f-string 拼接）：loguru 收到 kwargs 时会对消息执行
            # .format()，若 exc.detail 内含 {}（如 SQLAlchemy 参数 {'pk_1': 1}）会被误当占位符报 KeyError；
            # loguru 无 exc_info 参数，打印堆栈需用 opt(exception=True)
            logger.opt(exception=True).error("HTTP格式错误 {} {} - {}", request.method, request.url, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content = ErrorResponse(
                code=exc.status_code,
                message=exc.detail,
                data=None
            ).dict()
        )

    # 兜底：处理所有未被捕获的Python异常
    @app.exception_handler(Exception)
    async def global_exception_handler(request:Request,exc:Exception):
        """
        生产环境：只返回通用错误信息，详细错误只记录日志
        :param request:
        :param exc:
        :return:
        """
        logger.opt(exception=True).error("未捕获的系统异常：{} {} - {}", request.method, request.url, exc)
        return JSONResponse(
            status_code=HTTP_500_INTERNAL_SERVER_ERROR,
            content=ErrorResponse(
                code=ErrorCode.SERVER_ERROR,
                message="服务器内部错误，请稍后再试",
                data=None
            ).dict()
        )


