"""
用户资源路由（/api/v1/users）
=============================
RESTful 约定：
- 认证相关操作（login/refresh/logout）已迁至 /api/v1/auth 资源
- 本路由只保留"用户"资源本身的端点
- 新建账户是对用户集合的添加，用 POST /users 表达；管理员身份不在页面权限范围内
- 账户下线用状态变更表达：PATCH /users/{userId}/status（停用/启用），历史数据一律保留不删
- 批量撤销令牌建模为删除用户的 tokens 子资源：DELETE /users/{userId}/tokens
"""
from fastapi import APIRouter, Depends, Query
from typing import Optional

from app.core.response import success
from app.core.auth import get_current_user
from app.dependencies.auth import CurrentUser, get_current_user_info, require_admin
from app.dependencies.pagination import PaginationParams, get_page_params
from app.services.user_service import UserService
from app.services.user_status import UserStatusService
from app.schemas.user import (
    ChangePasswordRequest,
    CreateUserRequest,
    UpdateUserGrantsRequest,
    UpdateUserStatusRequest,
)
from app.schemas.exception import BusinessException, ErrorCode

user_api = APIRouter(
    prefix="/api/v1/users",
    tags=["Users"],
)


@user_api.get("/me")
async def get_me(
    current_user: dict = Depends(get_current_user),
    service: UserService = Depends(),
):
    """
    获取当前登录用户信息（个人中心）
    - 需要有效的 Access Token
    - 返回完整用户信息含权限、登录时间、Token过期时间
    """
    profile = await service.get_profile(current_user)
    return success(data=profile)


@user_api.delete("/{user_id}/tokens")
async def revoke_user_tokens(
    user_id: str,
    current_user: dict = Depends(get_current_user),
    service: UserService = Depends(),
):
    """
    撤销指定用户的所有刷新令牌（管理员功能）
    - 需要有效的 Access Token
    - 当前用户需有管理员权限，否则返回 403
    """
    # 权限检查：无权限返回 403（而不是 HTTP 200 + 业务错误码）
    if current_user.get("grant") != "admin":
        raise BusinessException(
            code=ErrorCode.USER_NOT_PERMISSION,
            message="无权限执行此操作",
            status_code=403,
        )

    await service.revoke_all_user_tokens(user_id)
    return success(message=f"已撤销用户 {user_id} 的所有令牌")


@user_api.put("/me/password")
async def change_my_password(
    req: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user_info),
    service: UserService = Depends(),
):
    """
    修改自己的登录密码（个人中心）
    - 校验旧密码；成功后本人所有刷新令牌作废，前端需清登录态并跳回登录页
    """
    await service.change_own_password(
        current_user.user_id, req.old_password, req.new_password
    )
    return success(message="密码已修改，请使用新密码重新登录")


@user_api.get("")
async def list_users(
    page: PaginationParams = Depends(get_page_params),
    keyword: Optional[str] = Query(None, description="按工号或姓名模糊搜索"),
    section: Optional[str] = Query(None, description="按科别精确过滤"),
    user: CurrentUser = Depends(require_admin),
    service: UserService = Depends(),
):
    """
    用户权限列表（管理员专用，供权限分配页搜索与展示，不返回密码）
    """
    data = await service.list_users(page=page, keyword=keyword, section=section)
    return success(data=data)


@user_api.post("")
async def create_user(
    req: CreateUserRequest,
    user: CurrentUser = Depends(require_admin),
    service: UserService = Depends(),
):
    """
    创建普通账户（管理员专用）
    - 初始密码与工号一致，建号后由本人在个人中心修改
    - 造不出管理员：USERGRANT 固定非管理员，管理员身份只能由程序员在数据库设置
    """
    item = await service.create_user(req, user.user_id)
    return success(
        data=item,
        message=f"已创建账户 {item.user_id}，初始密码即工号",
    )


@user_api.patch("/{user_id}/grants")
async def update_user_grants(
    user_id: str,
    req: UpdateUserGrantsRequest,
    current_user: CurrentUser = Depends(require_admin),
    service: UserService = Depends(),
):
    """
    写入某个人的模块权限档位（管理员专用，不含管理员身份）
    - 不允许修改自己，避免误操作把唯一的管理员入口关掉
    - admin 字段不再写库：传了与现状不同的值整次请求被 400 拒绝
    - 保存后撤销对方刷新令牌；Access Token 是无状态 JWT（默认 30 分钟），
      因此对方的新权限最长在该期限内生效，页面需如实提示
    """
    await service.update_grants(user_id, current_user.user_id, req)
    return success(message=f"已更新用户 {user_id} 的权限")


@user_api.get("/{user_id}/record-summary")
async def get_record_summary(
    user_id: str,
    current_user: CurrentUser = Depends(require_admin),
    service: UserStatusService = Depends(),
):
    """
    这个人在系统里留下的记录规模（管理员专用，只读）
    注：不提供删除账户/删除记录的接口，按产品决定只做停用，历史数据一律保留。
    - 供停用确认框展示：点检、应用商店、知识库、消息、样品/过站/校准等各多少条
    """
    summary = await service.record_summary(user_id)
    return success(data=summary)


@user_api.patch("/{user_id}/status")
async def update_user_status(
    user_id: str,
    req: UpdateUserStatusRequest,
    current_user: CurrentUser = Depends(require_admin),
    service: UserStatusService = Depends(),
):
    """
    停用 / 启用账户（管理员专用，替代原先设想的删除方案，不删任何历史数据）
    - 状态写在 USERGRANT：停用为 'disabled'，启用恢复为空串（非管理员）
    - 不能操作自己，也不能停用管理员，避免唯一管理入口被关掉
    - 停用即刻作废全部刷新令牌；Access Token 是无状态 JWT，对方最长还能用 30 分钟
    - 遗留角色值（'ICT'、'PE'）会在停用时被覆盖，原始值记在后端日志里
    """
    data = await service.set_status(user_id, current_user.user_id, req.disabled)
    if req.disabled:
        message = f"已停用账户 {data.user_id}，{data.total} 条记录保留在系统里"
    else:
        message = f"已启用账户 {data.user_id}，该账户按普通用户恢复"
    return success(data=data, message=message)
