"""
依赖项模块
=========
集中导出所有依赖项,方便使用
"""

from app.dependencies.auth import CurrentUser, get_current_user_info, get_current_user_info_flexible, get_current_user_info_from_query, require_admin
from app.dependencies.db import get_db
from app.dependencies.pagination import PaginationParams, get_page_params
from app.dependencies.permissions import require_module, require_module_flexible, require_module_from_query

__all__ = [
    "CurrentUser",
    "get_current_user_info",
    "get_current_user_info_flexible",
    "get_current_user_info_from_query",
    "require_admin",
    "require_module",
    "require_module_flexible",
    "require_module_from_query",
    "get_db",
    "PaginationParams",
    "get_page_params",
]