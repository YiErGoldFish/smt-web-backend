"""
@Time : 2022/5/25 14:34
@Author : GoldFish
@File : user_service.py
@Description:用户服务层   处理登录、令牌刷新、登出等业务逻辑
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.dependencies.pagination import PaginationParams
from app.core.logging import logger
from app.core.auth import (
    create_access_token,
    create_refresh_token_string,
    decode_access_token,
    REFRESH_TOKEN_EXPIRE_DAYS,
)
from app.core.config import settings
from app.core.permissions import (
    MODULES, levels_from_values,
    ADMIN_GRANT_VALUE, DISABLED_GRANT_VALUE,
    is_admin_grant, is_disabled_grant,
)
from app.models.user_db import User
from app.models.refresh_token import RefreshToken
from app.models.message_db import Message, db_now
from app.schemas.user import (
    UserInfo, LoginResponse, RefreshResponse, ProfileResponse, ProfilePermissions,
    GrantUserItem, UpdateUserGrantsRequest, CreateUserRequest, AccountApplyRequest,
)
from app.schemas.exception import BusinessException, ErrorCode

# USERPASS 是 varchar(20) 明文列，超长写入会被 SQL Server 直接拒掉
_USERPASS_MAX_LEN = 20
# USERID 是 char(8) 主键
_USERID_MAX_LEN = 8
# 权限分配页只需要这些列，选列查询可避免把 USERPASS 读出会话
# FTRECIPEGRANT 不在此列：它被其他线上软件共用，本系统不读不写
_GRANT_COLUMNS = (
    User.USERID, User.USERNAME, User.USERSECTION, User.USERGRANT,
    User.PRODUCTIONGRANT, User.INQUIREGRANT, User.SAMPLEGRANT,
    User.ICTADDGRANT, User.CHECKGRANT, User.RACKGRANT,
    User.GLASSGRANT, User.KNOWLEDGEGRANT, User.APPSTOREGRANT,
)


def _disabled_error() -> BusinessException:
    return BusinessException(
        code=ErrorCode.USER_NOT_PERMISSION,
        message="该账户已停用，请联系管理员",
        status_code=401,
    )


def build_token_data(user: User) -> dict:
    """
    构造 Access Token 载荷（login 与 refresh 共用的唯一入口）

    注意：数据库为 CHAR 定长列，所有字段必须 strip() 去除尾随空格，
    否则后续基于 grant/section 的权限判断会失效。
    """
    return {
        "sub": user.USERID,
        "username": user.USERNAME.strip() if user.USERNAME else None,
        "grant": user.USERGRANT.strip() if user.USERGRANT else None,
        "section": user.USERSECTION.strip() if user.USERSECTION else None,
    }


class UserService:
    """
    用户服务，通过依赖注入获取数据库会话
    """

    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def authenticate(self, username: str, password: str) -> User:
        """
        验证用户凭据
        :raises BusinessException: 用户不存在或密码错误
        """
        stmt = select(User).where(User.USERID == username)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        # 日志只记录用户ID，禁止直接打印ORM对象（repr会包含密码字段）
        logger.debug(f"用户查询完成: user_id={user.USERID if user else None}")

        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message="用户名或密码错误",
                status_code=401,
            )

        # 停用先于密码校验：密码输对也进不来，且提示要能说明原因而不是"密码错误"
        if is_disabled_grant(user.USERGRANT):
            logger.info(f"停用账户尝试登录: user_id={user.USERID.strip()}")
            raise _disabled_error()

        # 明文比对（生产环境应改为哈希校验）
        # 注意:数据库字段可能是定长CHAR类型,需要strip()去除空格；
        # USERPASS 允许为 NULL，需先判空避免 AttributeError
        if not user.USERPASS or user.USERPASS.strip() != password:
            raise BusinessException(
                code=ErrorCode.PASSWORD_ERROR,
                message="用户名或密码错误",
                status_code=401,
            )

        return user

    async def login(self, useraccount: str, password: str, device_info: str = None) -> LoginResponse:
        """
        用户登录，生成双Token
        :param useraccount: 用户账号
        :param password: 密码
        :param device_info: 设备信息（User-Agent）
        :return: LoginResponse
        """
        # 1. 验证用户
        user = await self.authenticate(useraccount, password)

        # 提前提取用户数据,避免commit后访问对象属性
        user_id = user.USERID
        user_name = user.USERNAME.strip() if user.USERNAME else None
        user_grant = user.USERGRANT.strip() if user.USERGRANT else None
        user_section = user.USERSECTION.strip() if user.USERSECTION else None

        # 2. 生成 Access Token（统一走 build_token_data，与 refresh 保持一致）
        token_data = build_token_data(user)
        access_token = create_access_token(token_data)

        # 3. 生成 Refresh Token（安全随机字符串）
        refresh_token_str = create_refresh_token_string()

        # 4. 单设备登录限制：撤销该用户之前的所有刷新令牌
        revoked = 0
        if settings.SINGLE_DEVICE_LOGIN:
            revoked = await self._revoke_all_user_tokens(user_id)

        # 5. 存储刷新令牌到数据库
        refresh_token_record = RefreshToken(
            token=refresh_token_str,
            user_id=user_id,
            device_info=device_info,
            expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
        )
        self.db.add(refresh_token_record)
        await self.db.commit()

        # 有其他设备被顶下线时提醒本人；首次登录（无旧会话）不打扰
        if revoked and settings.SECURITY_NOTIFY_ENABLED:
            from app.services.notification_service import notify_security

            device = (device_info or "未知设备").strip()[:150]
            await notify_security(
                self.db, user_id,
                "账号登录提醒",
                "\n".join([
                    f"登录时间：{datetime.now():%Y-%m-%d %H:%M}",
                    f"登录设备：{device}",
                    "",
                    "该账号在其他设备上的登录状态已失效（单设备登录）。如非本人操作，请立即修改密码。",
                ]),
                ref_type="security",
                ref_id="login",
            )

        # 6. 构造响应
        user_info = UserInfo(
            userid=user_id,
            username=user_name,
            usergrant=user_grant,
            usersection=user_section,
        )

        return LoginResponse(
            token=access_token,
            refresh_token=refresh_token_str,
            user=user_info,
        )

    async def refresh(self, refresh_token_str: str, device_info: str = None) -> RefreshResponse:
        """
        刷新令牌：验证刷新令牌，生成新的访问令牌，轮转刷新令牌
        :param refresh_token_str: 刷新令牌字符串
        :param device_info: 设备信息
        :return: RefreshResponse
        :raises BusinessException: 令牌无效或已过期
        """
        # 1. 查询刷新令牌记录
        stmt = select(RefreshToken).where(
            RefreshToken.token == refresh_token_str,
            RefreshToken.is_revoked == False,
        )
        result = await self.db.execute(stmt)
        token_record = result.scalar_one_or_none()

        if token_record is None:
            raise BusinessException(
                code=ErrorCode.TOKEN_ERROR,
                message="无效的刷新令牌",
                status_code=401,
            )

        # 2. 检查是否过期
        if token_record.expires_at < datetime.utcnow():
            raise BusinessException(
                code=ErrorCode.TOKEN_EXPIRED,
                message="刷新令牌已过期，请重新登录",
                status_code=401,
            )

        # 3. 查询用户
        stmt = select(User).where(User.USERID == token_record.user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message="用户不存在",
                status_code=401,
            )

        # 停用后不再续发新令牌：刷新是"长期在线"的唯一通道，堵住它对方最多还能用
        # 手里那张 Access Token 到其自然过期（默认 30 分钟）
        if is_disabled_grant(user.USERGRANT):
            raise _disabled_error()

        # 4. 撤销旧刷新令牌（轮转机制）
        token_record.is_revoked = True

        # 5. 生成新的 Access Token（与 login 使用同一载荷构造，避免刷新后声明漂移）
        token_data = build_token_data(user)
        new_access_token = create_access_token(token_data)

        # 6. 生成新的 Refresh Token
        new_refresh_token_str = create_refresh_token_string()
        new_token_record = RefreshToken(
            token=new_refresh_token_str,
            user_id=user.USERID,
            device_info=device_info or token_record.device_info,
            expires_at=datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
        )
        self.db.add(new_token_record)
        await self.db.commit()

        return RefreshResponse(
            token=new_access_token,
            refresh_token=new_refresh_token_str,
        )

    async def logout(self, refresh_token_str: str) -> None:
        """
        登出：撤销指定的刷新令牌
        :param refresh_token_str: 刷新令牌字符串
        """
        stmt = select(RefreshToken).where(RefreshToken.token == refresh_token_str)
        result = await self.db.execute(stmt)
        token_record = result.scalar_one_or_none()

        if token_record:
            token_record.is_revoked = True
            await self.db.commit()

    async def revoke_all_user_tokens(self, user_id: str) -> None:
        """
        批量撤销指定用户的所有刷新令牌（管理员功能）
        :param user_id: 用户ID
        """
        await self._revoke_all_user_tokens(user_id)
        await self.db.commit()

    async def _revoke_all_user_tokens(self, user_id: str) -> int:
        """
        内部方法：撤销用户所有刷新令牌，返回被撤销的数量
        """
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.is_revoked == False,
            )
            .values(is_revoked=True)
        )
        result = await self.db.execute(stmt)
        return result.rowcount or 0

    # ---- 自助修改密码 ----

    async def change_own_password(
        self, user_id: str, old_password: str, new_password: str
    ) -> None:
        """
        校验旧密码后写入新密码，并撤销本人全部刷新令牌（改完必须重新登录）
        密码目前仍为明文存储，这里不做强度策略，只挡空值、与旧密码相同和超出列宽三种情况。
        """
        if not new_password or not new_password.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="新密码不能为空",
                status_code=400,
            )
        if len(new_password) > _USERPASS_MAX_LEN:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"新密码不能超过 {_USERPASS_MAX_LEN} 位",
                status_code=400,
            )

        stmt = select(User).where(User.USERID == user_id)
        user = (await self.db.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message="用户不存在",
                status_code=401,
            )

        # 与 authenticate 保持同一比对口径：定长列需 strip 尾随空格
        # 这里用 400 而不是 401：Access Token 本身有效，错的只是请求体里的旧密码。
        # 前端拦截器把 401 当作"令牌过期"，会先静默 refresh 再重放，把一次简单失败放大成一圈往返。
        if not user.USERPASS or user.USERPASS.strip() != old_password:
            raise BusinessException(
                code=ErrorCode.PASSWORD_ERROR,
                message="旧密码不正确",
                status_code=400,
            )
        if new_password.strip() == user.USERPASS.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="新密码不能与旧密码相同",
                status_code=400,
            )

        user.USERPASS = new_password
        # 改密后旧设备的刷新令牌全部作废，避免"密码改了、老会话还能续期"
        await self._revoke_all_user_tokens(user_id)
        await self.db.commit()
        if settings.SECURITY_NOTIFY_ENABLED:
            from app.services.notification_service import notify_security

            await notify_security(
                self.db, user_id,
                "登录密码已修改",
                "\n".join([
                    f"修改时间：{datetime.now():%Y-%m-%d %H:%M}",
                    "",
                    "密码修改后其他设备上的登录状态已失效。如非本人操作，请立即联系管理员。",
                ]),
                ref_type="security",
                ref_id="password_change",
            )

    async def change_password_by_account(
        self, useraccount: str, old_password: str, new_password: str
    ) -> None:
        """
        登录页免登录改密：工号 + 原密码校验通过后写入新密码。
        工号不存在与原密码错误统一返回 400「工号或原密码不正确」，避免账号枚举；
        也不返回 401，否则前端拦截器会把它当成令牌过期去刷新重放。
        """
        if not useraccount or not useraccount.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="请输入工号", status_code=400
            )
        if not new_password or not new_password.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="新密码不能为空", status_code=400
            )
        if len(new_password) > _USERPASS_MAX_LEN:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"新密码不能超过 {_USERPASS_MAX_LEN} 位",
                status_code=400,
            )

        stmt = select(User).where(User.USERID == useraccount.strip())
        user = (await self.db.execute(stmt)).scalar_one_or_none()
        if user is None or not user.USERPASS or user.USERPASS.strip() != old_password:
            raise BusinessException(
                code=ErrorCode.PASSWORD_ERROR,
                message="工号或原密码不正确",
                status_code=400,
            )
        if is_disabled_grant(user.USERGRANT):
            logger.info(f"停用账户尝试自助改密: user_id={user.USERID.strip()}")
            raise BusinessException(
                code=ErrorCode.USER_NOT_PERMISSION,
                message="该账户已停用，请联系管理员",
                status_code=400,
            )
        if new_password.strip() == user.USERPASS.strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="新密码不能与旧密码相同",
                status_code=400,
            )

        user_id = user.USERID.strip()
        user.USERPASS = new_password
        # 改完旧会话全部作废，避免"密码改了、老设备还能续期"
        await self._revoke_all_user_tokens(user_id)
        await self.db.commit()
        logger.info(f"登录页自助改密成功: user_id={user_id}")
        if settings.SECURITY_NOTIFY_ENABLED:
            from app.services.notification_service import notify_security

            await notify_security(
                self.db, user_id,
                "登录密码已修改",
                "\n".join([
                    f"修改时间：{datetime.now():%Y-%m-%d %H:%M}",
                    "",
                    "密码修改后其他设备上的登录状态已失效。如非本人操作，请立即联系管理员。",
                ]),
                ref_type="security",
                ref_id="password_change",
            )

    async def apply_account(self, req: AccountApplyRequest) -> int:
        """
        登录页账号申请（申请制）：校验工号后给每位管理员各发一条站内消息。
        返回实际通知的管理员人数。
        """
        user_id = (req.user_id or "").strip()
        if not user_id:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="工号不能为空", status_code=400
            )
        if len(user_id) > _USERID_MAX_LEN:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"工号不能超过 {_USERID_MAX_LEN} 位",
                status_code=400,
            )
        if any(ch.isspace() for ch in user_id):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="工号不能包含空格", status_code=400
            )
        username = (req.username or "").strip()
        if not username:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="姓名不能为空", status_code=400
            )
        if len(username) > 20:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="姓名不能超过 20 位", status_code=400
            )
        section = (req.section or "").strip() or None
        if section and len(section) > 8:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="科别不能超过 8 位", status_code=400
            )
        reason = (req.reason or "").strip()
        if len(reason) > 200:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="申请理由不能超过 200 位", status_code=400
            )

        exists = (
            await self.db.execute(select(User.USERID).where(User.USERID == user_id))
        ).scalar_one_or_none()
        if exists is not None:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"工号 {user_id} 已有账户，请直接登录（初始密码为工号）或联系管理员重置密码",
                status_code=400,
            )

        # USERGRANT 存在历史脏值，管理员判定统一走 is_admin_grant
        rows = (await self.db.execute(select(User.USERID, User.USERGRANT))).all()
        admin_ids = [
            (row.USERID or "").strip()
            for row in rows
            if is_admin_grant(row.USERGRANT)
        ]
        if not admin_ids:
            raise BusinessException(
                code=ErrorCode.SERVER_ERROR,
                message="系统暂无管理员，请联系 IT 处理",
                status_code=500,
            )

        title = f"账号申请：{username}（{user_id}）"
        content = "\n".join(
            [
                f"申请人：{username}（{user_id}）",
                f"科别：{section or '未填写'}",
                f"申请理由：{reason or '未填写'}",
                f"提交时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
                "",
                "请到「权限分配」页创建账户（初始密码为工号），并通知本人登录后修改密码。",
            ]
        )
        for admin_id in admin_ids:
            self.db.add(
                Message(
                    MSG_TYPE="account_apply",
                    TARGET_USERID=admin_id,
                    SENDER_USERID=None,
                    SENDER_NAME=username,
                    TITLE=title[:100],
                    CONTENT=content[:4000],
                    REF_TYPE="account_apply",
                    REF_ID=user_id,
                    STATUS="open",
                    CREATED_AT=db_now(),
                )
            )
        await self.db.commit()
        logger.info(
            f"账号申请已通知管理员: applicant={user_id}, admins={len(admin_ids)}"
        )
        return len(admin_ids)

    # ---- 管理员权限分配 ----

    async def list_users(
        self,
        page: PaginationParams,
        keyword: Optional[str] = None,
        section: Optional[str] = None,
    ) -> dict:
        """
        权限分配页的用户列表，可按工号/姓名模糊搜索、按科别精确过滤
        :return: {"total", "page_number", "page_size", "items"}
        """
        stmt = select(*_GRANT_COLUMNS)
        count_stmt = select(func.count()).select_from(User)

        kw = (keyword or "").strip()
        if kw:
            cond = or_(User.USERID.like(f"%{kw}%"), User.USERNAME.like(f"%{kw}%"))
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        sec = (section or "").strip()
        if sec:
            cond = User.USERSECTION == sec
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = (await self.db.execute(count_stmt)).scalar() or 0
        stmt = stmt.order_by(User.USERID).offset(page.offset).limit(page.page_size)
        rows = (await self.db.execute(stmt)).all()

        return {
            "total": total,
            "page_number": page.page_number,
            "page_size": page.page_size,
            "items": [self._to_grant_item(row) for row in rows],
        }

    async def update_grants(
        self, user_id: str, actor_id: str, req: UpdateUserGrantsRequest
    ) -> None:
        """
        写入某个人的模块权限档位（不含管理员身份），并撤销其刷新令牌让新档位尽快生效
        :raises BusinessException: 改自己（会把唯一管理员权限操作入口关掉）、
                                   试图变更管理员身份、用户不存在
        """
        target_id = (user_id or "").strip()
        if target_id == (actor_id or "").strip():
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="不能修改自己的权限",
                status_code=400,
            )

        stmt = select(User).where(User.USERID == target_id)
        user = (await self.db.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message=f"用户不存在: {target_id}",
                status_code=404,
            )

        # 管理员身份只能由程序员在数据库设置，页面既不授予也不吊销。
        # 传值与库中现状相同则忽略（旧前端包仍会带 admin），不同则整次请求被拒。
        is_admin_now = is_admin_grant(user.USERGRANT)
        if req.admin is not None and req.admin != is_admin_now:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="管理员权限不能通过页面变更，请联系程序员在数据库设置",
                status_code=400,
            )

        # 停用期间不受理档位变更：管理员应该先想清楚要不要让这个人回来，
        # 否则停用->改权限->启用 的顺序一错就容易把刚封的账户又放出去
        if is_disabled_grant(user.USERGRANT):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="该账户已停用，请先启用后再分配权限",
                status_code=400,
            )

        user.PRODUCTIONGRANT = req.production
        user.INQUIREGRANT = req.inquire
        user.SAMPLEGRANT = req.sample
        user.ICTADDGRANT = req.ict
        user.CHECKGRANT = req.check
        user.RACKGRANT = req.rack
        user.GLASSGRANT = req.glass
        user.KNOWLEDGEGRANT = req.knowledge
        user.APPSTOREGRANT = req.appstore
        # FTRECIPEGRANT 保持原值：该列被其他线上软件共用
        await self._revoke_all_user_tokens(target_id)
        await self.db.commit()

    async def create_user(self, req: CreateUserRequest, actor_id: str) -> GrantUserItem:
        """
        管理员创建普通账户：初始密码 = 工号，权限档位按请求写入
        USERGRANT 固定空串——本接口造不出管理员，管理员只能由程序员在数据库设置。
        :raises BusinessException: 工号非法/重名
        """
        user_id = (req.user_id or "").strip()
        if not user_id:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="工号不能为空", status_code=400
            )
        if len(user_id) > _USERID_MAX_LEN:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message=f"工号不能超过 {_USERID_MAX_LEN} 位",
                status_code=400,
            )
        # 工号同时是初始密码和登录凭据，内部空白会让人怎么输都对不上
        if any(ch.isspace() for ch in user_id):
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="工号不能包含空格", status_code=400
            )

        username = (req.username or "").strip() or user_id
        if len(username) > 20:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="姓名不能超过 20 位", status_code=400
            )
        section = (req.section or "").strip() or None
        if section and len(section) > 8:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message="科别不能超过 8 位", status_code=400
            )

        exists = (
            await self.db.execute(select(User.USERID).where(User.USERID == user_id))
        ).scalar_one_or_none()
        if exists is not None:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message=f"工号已存在: {user_id}", status_code=400
            )

        self.db.add(
            User(
                USERID=user_id,
                USERNAME=username,
                USERPASS=user_id,
                USERGRANT="",
                USERSECTION=section,
                PRODUCTIONGRANT=req.production,
                INQUIREGRANT=req.inquire,
                SAMPLEGRANT=req.sample,
                ICTADDGRANT=req.ict,
                CHECKGRANT=req.check,
                RACKGRANT=req.rack,
                GLASSGRANT=req.glass,
                KNOWLEDGEGRANT=req.knowledge,
                APPSTOREGRANT=req.appstore,
            )
        )
        try:
            await self.db.commit()
        except IntegrityError:
            # 并发下两个管理员同时建同一个工号，前面的查重会漏，靠主键兜住
            await self.db.rollback()
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR, message=f"工号已存在: {user_id}", status_code=400
            )

        logger.info(f"管理员建号: actor={(actor_id or '').strip() or '未知'} -> {user_id}")
        return GrantUserItem(
            user_id=user_id,
            username=username,
            section=section,
            admin=False,
            production=req.production,
            inquire=req.inquire,
            sample=req.sample,
            ict=req.ict,
            check=req.check,
            rack=req.rack,
            glass=req.glass,
            knowledge=req.knowledge,
            appstore=req.appstore,
        )

    @staticmethod
    def _to_grant_item(row) -> GrantUserItem:
        """定长列统一 strip()；admin 判定口径与 CurrentUser.is_admin 保持一致"""
        return GrantUserItem(
            user_id=(row.USERID or "").strip(),
            username=(row.USERNAME or "").strip() or None,
            section=(row.USERSECTION or "").strip() or None,
            admin=is_admin_grant(row.USERGRANT),
            disabled=is_disabled_grant(row.USERGRANT),
            production=row.PRODUCTIONGRANT or 0,
            inquire=row.INQUIREGRANT or 0,
            sample=row.SAMPLEGRANT or 0,
            ict=row.ICTADDGRANT or 0,
            check=row.CHECKGRANT or 0,
            rack=row.RACKGRANT or 0,
            glass=row.GLASSGRANT or 0,
            knowledge=row.KNOWLEDGEGRANT or 0,
            appstore=row.APPSTOREGRANT or 0,
        )

    async def get_profile(self, token_payload: dict) -> ProfileResponse:
        """
        获取当前登录用户的完整个人信息（个人中心）
        :param token_payload: JWT 载荷（含 sub/iat/exp 等）
        :return: ProfileResponse
        """
        from datetime import datetime, timezone

        user_id = token_payload["sub"]

        # 查询数据库获取最新用户信息与权限
        stmt = select(User).where(User.USERID == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if user is None:
            raise BusinessException(
                code=ErrorCode.USER_NOT_EXIST,
                message="用户不存在",
                status_code=401,
            )

        # 权限映射：直接返回有效档位（admin 取上限，NULL 取模块默认档）
        levels = levels_from_values(
            {module.code: getattr(user, module.column) for module in MODULES},
            is_admin=is_admin_grant(user.USERGRANT),
            disabled=is_disabled_grant(user.USERGRANT),
        )
        permissions = ProfilePermissions(**levels)

        # 从 JWT 提取登录时间与过期时间
        iat = token_payload.get("iat")
        exp = token_payload.get("exp")
        login_time = (
            datetime.fromtimestamp(iat, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if iat else None
        )
        token_expire = (
            datetime.fromtimestamp(exp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            if exp else None
        )

        return ProfileResponse(
            user_id=user_id,
            username=user.USERNAME.strip() if user.USERNAME else None,
            section=user.USERSECTION.strip() if user.USERSECTION else None,
            # grant 只有 admin/user 两个对外值：库里可能有 'ICT' 这类遗留值，
            # 原样返回会让 ProfileResponse 的 Literal 校验直接 500
            grant=ADMIN_GRANT_VALUE if is_admin_grant(user.USERGRANT) else "user",
            permissions=permissions,
            permission_enforce=settings.permission_enforced,
            login_time=login_time,
            token_expire=token_expire,
        )
