"""
模块权限依赖
============
用法：路由参数里写 `user: CurrentUser = Depends(require_module("sample", 2))`。
依赖返回 CurrentUser，端点仍可拿 user_id / section。
"""

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.dependencies.auth import (
    CurrentUser,
    get_current_user_info,
    get_current_user_info_flexible,
    get_current_user_info_from_query,
)
from app.dependencies.db import get_db
from app.services.permission_service import enforce_level


def require_module(code: str, level: int = 1):
    """生成"需要某模块至少 N 档"的依赖（Header 里的 Bearer Token）"""

    async def dependency(
        user: CurrentUser = Depends(get_current_user_info),
        db: AsyncSession = Depends(get_db),
    ) -> CurrentUser:
        await enforce_level(db, user.user_id, code, level)
        return user

    return dependency


def require_module_from_query(code: str, level: int = 1):
    """同上，但 Token 从 query 参数取（<a> 原生下载无法设置 Header）"""

    async def dependency(
        user: CurrentUser = Depends(get_current_user_info_from_query),
        db: AsyncSession = Depends(get_db),
    ) -> CurrentUser:
        await enforce_level(db, user.user_id, code, level)
        return user

    return dependency


def require_module_flexible(code: str, level: int = 1):
    """同上，但 Token 支持 Header 或 query 参数（同一端点兼顾 axios 与 <a> 原生下载）"""

    async def dependency(
        user: CurrentUser = Depends(get_current_user_info_flexible),
        db: AsyncSession = Depends(get_db),
    ) -> CurrentUser:
        await enforce_level(db, user.user_id, code, level)
        return user

    return dependency
