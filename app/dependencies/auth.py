"""
认证依赖项
=========
提供便捷的认证依赖项,用于获取当前用户信息
"""

from typing import Optional
from fastapi import Depends, HTTPException, Query, Request, status
from app.core.auth import decode_access_token, get_current_user, get_current_user_from_query
from app.schemas.exception import BusinessException, ErrorCode


class CurrentUser:
    """
    当前用户信息类
    封装从JWT Token中提取的用户信息
    """
    def __init__(self, payload: dict):
        self.user_id: str = payload.get("sub")
        self.username: Optional[str] = payload.get("username")
        self.grant: Optional[str] = payload.get("grant")
        self.section: Optional[str] = payload.get("section")
        self._payload = payload

    @property
    def is_admin(self) -> bool:
        """判断是否为管理员"""
        return self.grant == "admin"

    def has_permission(self, required_grant: str) -> bool:
        """
        检查是否具有指定权限
        :param required_grant: 所需权限级别
        """
        return self.grant == required_grant or self.is_admin

    def __repr__(self):
        return f"<User {self.user_id} ({self.username})>"


async def get_current_user_info(current_user: dict = Depends(get_current_user)) -> CurrentUser:
    """
    获取当前用户信息的便捷依赖项
    
    使用示例:
        @router.get("/protected")
        async def protected_route(user: CurrentUser = Depends(get_current_user_info)):
            return {
                "user_id": user.user_id,
                "section": user.section,
                "is_admin": user.is_admin
            }
    
    :param current_user: JWT payload
    :return: CurrentUser实例
    """
    return CurrentUser(current_user)


async def get_current_user_info_from_query(current_user: dict = Depends(get_current_user_from_query)) -> CurrentUser:
    """
    从 query 参数 token 获取当前用户信息的便捷依赖项

    用于浏览器原生下载（<a> 标签无法设置 Authorization Header）场景，
    与 get_current_user_info 等价，仅 token 来源不同（query 参数而非 Header）。
    """
    return CurrentUser(current_user)


async def get_current_user_info_flexible(
    request: Request,
    token: Optional[str] = Query(None, description="Access Token（<img>/<a> 等无法设置 Authorization Header 的场景）"),
) -> CurrentUser:
    """
    Header 优先、query 兜底的认证依赖

    同一端点要同时服务 axios（可带 Header）与 <img src>（只能拼 ?token=）两类调用方，
    拆成两个端点只是把 token 的搬运问题挪到 URL 设计上，故合并为一个依赖。
    两者都没有时按 401 处理，与 decode_access_token 的失败形态一致。
    """
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        payload = decode_access_token(auth_header[7:].strip())
    elif token:
        payload = decode_access_token(token)
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无效的认证凭据",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return CurrentUser(payload)


async def require_admin(user: CurrentUser = Depends(get_current_user_info)) -> CurrentUser:
    """
    管理员权限依赖：非 admin 直接抛 403。
    用于日常点检管理端点等需要管理员身份的资源操作。
    """
    if not user.is_admin:
        raise BusinessException(
            code=ErrorCode.USER_NOT_PERMISSION,
            message="无权限执行此操作（需要管理员）",
            status_code=403,
        )
    return user


# 便捷导出
__all__ = ["CurrentUser", "get_current_user_info", "get_current_user_info_from_query", "get_current_user_info_flexible", "require_admin"]