"""
模块权限解析
============
所有模块权限判断的唯一入口：读库 → 归一化 → 比较档位。

设计取舍：
- 每次请求实时读库，不缓存。权限变更（含停用）要求"保存即生效"，
  缓存会把误解锁的窗口拉长到缓存过期，得不偿失；单行查询成本很低。
- 影子模式（PERMISSION_ENFORCE=shadow，默认）：照常计算并记警告，但不拦请求。
  便于先上线代码、再逐人分配档位，最后把开关切到 on。
"""

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import logger
from app.core.permissions import (
    MODULE_BY_CODE, MODULES, is_admin_grant, is_disabled_grant, levels_from_values,
)
from app.models.user_db import User
from app.schemas.exception import BusinessException, ErrorCode


async def effective_levels(db, user_id: str) -> dict[str, int]:
    """某个账号在各模块上的有效档位（admin 取上限，disabled 一律 0）"""
    columns = [getattr(User, module.column) for module in MODULES]
    stmt = select(*columns, User.USERGRANT).where(User.USERID == user_id)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise BusinessException(
            code=ErrorCode.USER_NOT_EXIST,
            message="当前用户不存在，请重新登录",
            status_code=401,
        )
    return levels_from_values(
        {module.code: getattr(row, module.column) for module in MODULES},
        is_admin=is_admin_grant(row.USERGRANT),
        disabled=is_disabled_grant(row.USERGRANT),
    )


async def effective_level(db, user_id: str, code: str) -> int:
    """单个模块的当前档位（端点内做二次判断时用，如跨课别、审核动作）"""
    return (await effective_levels(db, user_id))[code]


async def enforce_level(db, user_id: str, code: str, level: int) -> int:
    """
    校验档位；不足时抛 403，影子模式下只记日志。
    :return: 当前档位（供端点继续做业务判断）
    """
    module = MODULE_BY_CODE[code]
    required = max(0, min(level, module.max_level))
    has = await effective_level(db, user_id, code)
    if has >= required:
        return has

    message = f"没有「{module.name}」的「{module.label(required)}」权限，请联系管理员分配"
    if settings.permission_enforced:
        raise BusinessException(
            code=ErrorCode.USER_NOT_PERMISSION,
            message=message,
            status_code=403,
        )
    logger.warning(
        f"[permission:shadow] 本应拒绝但放行: user={user_id} module={code} "
        f"need={required} has={has}"
    )
    return has
