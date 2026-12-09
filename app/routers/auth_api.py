"""
认证资源路由（/api/v1/auth）
============================
RESTful 约定：
- 登录/刷新/登出是对"认证凭据"这一资源的操作，统一挂在 /auth 资源下
- Refresh Token 通过 HttpOnly Cookie 下发，Cookie path 与刷新端点路径一致
"""
from fastapi import APIRouter, Depends, Request, Response
from app.core.response import ApiResponse, success
from app.core.logging import logger
from app.services.user_service import UserService
from app.schemas.user import (
    LoginRequest, ChangePasswordByAccountRequest, AccountApplyRequest,
)
from app.schemas.exception import BusinessException, ErrorCode

auth_api = APIRouter(
    prefix="/api/v1/auth",
    tags=["Auth"],
)

# Refresh Token Cookie 的作用域：仅刷新端点可见
REFRESH_COOKIE_PATH = "/api/v1/auth/refresh"


@auth_api.post("/login")
async def login(
    request: Request,
    req: LoginRequest,
    service: UserService = Depends(),
):
    """
    用户登录
    - 验证用户凭据
    - 生成 Access Token 和 Refresh Token
    - Refresh Token 同时通过 HttpOnly Cookie 下发
    """
    # 安全约束：日志只记录账号，严禁记录密码（请求体已由中间件脱敏）
    logger.info(f"接收到登录请求 - useraccount: {req.useraccount}")

    device_info = request.headers.get("user-agent", "unknown")    # 设备信息,看看操作系统，识别恶意爬虫
    result = await service.login(req.useraccount, req.password, device_info)

    # 构造响应，Refresh Token 通过 HttpOnly Cookie 下发
    response = Response(
        content=ApiResponse(
            code=200,
            message="登录成功",
            data={
                "token": result.token,
                "user": result.user.model_dump(),
            },
        ).model_dump_json(),
        media_type="application/json",
    )

    # 设置 Refresh Token 的 HttpOnly Cookie
    response.set_cookie(
        key="refresh_token",
        value=result.refresh_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=7 * 24 * 3600,  # 与 REFRESH_TOKEN_EXPIRE_DAYS 一致
        path=REFRESH_COOKIE_PATH,
    )

    return response


@auth_api.post("/change-password")
async def change_password_by_account(
    req: ChangePasswordByAccountRequest,
    service: UserService = Depends(),
):
    """
    登录页自助改密（免登录）
    - 工号 + 原密码校验通过后写入新密码，并撤销该用户全部刷新令牌
    - 凭据错误返回 400 而不是 401，避免前端把 401 当成令牌过期去走刷新流程
    """
    logger.info(f"接收到登录页改密请求 - useraccount: {req.useraccount}")
    await service.change_password_by_account(
        req.useraccount, req.old_password, req.new_password
    )
    return success(message="密码已修改，请使用新密码登录")


@auth_api.post("/account-apply")
async def account_apply(
    req: AccountApplyRequest,
    service: UserService = Depends(),
):
    """
    登录页账号申请（免登录，申请制）
    - 校验工号后给所有管理员各发一条站内消息，管理员在消息中心处理后到权限分配页建号
    """
    count = await service.apply_account(req)
    return success(message=f"申请已提交，已通知 {count} 位管理员")


@auth_api.post("/refresh")
async def refresh(
    request: Request,
    service: UserService = Depends(),
):
    """
    刷新令牌
    - 从 Cookie 中读取 Refresh Token
    - 验证通过后生成新的 Access Token 和 Refresh Token（轮转）
    """
    refresh_token_str = request.cookies.get("refresh_token")
    if not refresh_token_str:
        # 统一错误契约：认证类失败一律抛业务异常返回 401，
        # 而不是 fail()（会被序列化成 HTTP 200，前端无法按状态码拦截）
        raise BusinessException(
            code=ErrorCode.TOKEN_ERROR,
            message="未提供刷新令牌，请重新登录",
            status_code=401,
        )

    device_info = request.headers.get("user-agent", "unknown")
    result = await service.refresh(refresh_token_str, device_info)

    # 构造响应
    response = Response(
        content=ApiResponse(
            code=200,
            message="令牌刷新成功",
            data={
                "token": result.token,
            },
        ).model_dump_json(),
        media_type="application/json",
    )

    # 轮转：设置新的 Refresh Token Cookie
    response.set_cookie(
        key="refresh_token",
        value=result.refresh_token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=7 * 24 * 3600,
        path=REFRESH_COOKIE_PATH,
    )

    return response


@auth_api.post("/logout")
async def logout(
    request: Request,
    service: UserService = Depends(),
):
    """
    登出
    - 撤销 Refresh Token
    - 清除 Cookie
    """
    refresh_token_str = request.cookies.get("refresh_token")
    if refresh_token_str:
        await service.logout(refresh_token_str)

    response = Response(
        content=ApiResponse(code=200, message="已退出登录", data=None).model_dump_json(),
        media_type="application/json",
    )
    response.delete_cookie(key="refresh_token", path=REFRESH_COOKIE_PATH)

    return response
