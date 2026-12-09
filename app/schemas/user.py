"""
用户相关 Schema
"""
from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional, Literal

from app.core.permissions import module_max


class LoginRequest(BaseModel):
    """登录请求"""
    useraccount: str              # 用户账号
    password: str                 # 用户密码


class UserInfo(BaseModel):
    """用户信息（返回给前端，不含密码）"""
    userid: str
    username: Optional[str] = None
    usergrant: Optional[str] = None
    usersection: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class LoginResponse(BaseModel):
    """登录响应数据"""
    token: str                    # Access Token
    refresh_token: str            # Refresh Token（同时通过Cookie下发）
    user: UserInfo


class RefreshResponse(BaseModel):
    """刷新令牌响应数据"""
    token: str                    # Access Token
    refresh_token: str            # 新的 Refresh Token（轮转）


# ---- 个人中心 ----

class ProfilePermissions(BaseModel):
    """功能权限档位（0=不可访问，上限见 app/core/permissions.py）"""
    production: int = 0
    inquire: int = 0
    sample: int = 0
    ict: int = 0
    check: int = 0
    rack: int = 0
    glass: int = 0
    knowledge: int = 0
    appstore: int = 0


class ProfileResponse(BaseModel):
    """个人中心响应（GET /users/me）"""
    user_id: str
    username: Optional[str] = None
    section: Optional[str] = None
    grant: Literal["admin", "user"] = "user"
    permissions: ProfilePermissions
    # 后端是否已开启档位拦截：false 时前端不隐藏入口，保持过渡期行为
    permission_enforce: bool = False
    login_time: Optional[str] = None
    token_expire: Optional[str] = None


# ---- 修改密码 ----

class ChangePasswordRequest(BaseModel):
    """自助改密码请求（PUT /users/me/password）"""
    old_password: str
    new_password: str


class ChangePasswordByAccountRequest(BaseModel):
    """登录页免登录改密码请求（POST /auth/change-password）"""
    useraccount: str
    old_password: str
    new_password: str


class AccountApplyRequest(BaseModel):
    """登录页账号申请（POST /auth/account-apply）；长度校验在 service 里统一走 400 信封"""
    user_id: str
    username: str
    section: Optional[str] = None
    reason: Optional[str] = None


# ---- 管理员权限分配 ----

class GrantUserItem(BaseModel):
    """权限分配页的一行（不含密码）；字段与 app/core/permissions.py 的模块 code 一一对应"""
    user_id: str
    username: Optional[str] = None
    section: Optional[str] = None
    admin: bool = False
    disabled: bool = False       # USERGRANT='disabled'：已停用，不能登录也不能续令牌
    production: int = 0
    inquire: int = 0
    sample: int = 0
    ict: int = 0
    check: int = 0
    rack: int = 0
    glass: int = 0
    knowledge: int = 0
    appstore: int = 0

    model_config = ConfigDict(from_attributes=True)


class GrantUserPage(BaseModel):
    """权限分配页的分列结果"""
    total: int = 0
    page_number: int = 1
    page_size: int = 50
    items: List[GrantUserItem] = Field(default_factory=list)


class UpdateUserGrantsRequest(BaseModel):
    """
    写入某个人的模块权限档位（PATCH /users/{userId}/grants）
    全量覆盖：未传的模块按 0 落库，前端每次提交都带齐 9 个模块。
    每档上限由 app/core/permissions.py 决定；超上限直接 422。
    FT 配方（FTRECIPEGRANT）被其他线上软件共用，本接口既不读也不写。
    admin 不由本接口写入：管理员身份只能由程序员在数据库设置。字段保留是为了识别误传——
    传值与库中现状相同则忽略（兼容旧前端包），不同则整次请求被拒。
    """
    admin: Optional[bool] = None
    production: int = Field(0, ge=0, le=module_max("production"))
    inquire: int = Field(0, ge=0, le=module_max("inquire"))
    sample: int = Field(0, ge=0, le=module_max("sample"))
    ict: int = Field(0, ge=0, le=module_max("ict"))
    check: int = Field(0, ge=0, le=module_max("check"))
    rack: int = Field(0, ge=0, le=module_max("rack"))
    glass: int = Field(0, ge=0, le=module_max("glass"))
    knowledge: int = Field(0, ge=0, le=module_max("knowledge"))
    appstore: int = Field(0, ge=0, le=module_max("appstore"))


class CreateUserRequest(BaseModel):
    """
    管理员创建普通账户（POST /api/v1/users）
    初始密码等于工号（USERPASS 是 char(20)，工号 char(8) 一定放得下），
    建号后由本人在个人中心改密码。
    不接受 admin：页面不能创建管理员，USERGRANT 固定落非管理员。
    长度与字符合法性放到 service 里校验，先 strip 再判，错误才能走统一信封返回。
    """
    user_id: str
    username: Optional[str] = None
    section: Optional[str] = None
    production: int = Field(0, ge=0, le=module_max("production"))
    inquire: int = Field(0, ge=0, le=module_max("inquire"))
    sample: int = Field(0, ge=0, le=module_max("sample"))
    ict: int = Field(0, ge=0, le=module_max("ict"))
    check: int = Field(0, ge=0, le=module_max("check"))
    rack: int = Field(0, ge=0, le=module_max("rack"))
    glass: int = Field(0, ge=0, le=module_max("glass"))
    knowledge: int = Field(0, ge=0, le=module_max("knowledge"))
    appstore: int = Field(0, ge=0, le=module_max("appstore"))


# ---- 停用 / 启用账户 ----

class RecordSummaryItem(BaseModel):
    """这个人名下某类数据的条数。停用不会删除任何一条，只让他进不来系统"""
    key: str
    label: str
    count: int


class RecordSummaryResponse(BaseModel):
    """停用前的记录清单（GET /api/v1/users/{userId}/record-summary）"""
    user_id: str
    username: Optional[str] = None
    section: Optional[str] = None
    admin: bool = False
    disabled: bool = False
    items: List[RecordSummaryItem] = Field(default_factory=list)
    total: int = 0
    # 未失效的登录令牌另算：它不是"留下的记录"，停用后当场作废，混进 total 会让
    # 确认框显示 14、成功提示显示 13 两个对不上的数
    active_tokens: int = 0


class UpdateUserStatusRequest(BaseModel):
    """
    停用或启用账户（PATCH /api/v1/users/{userId}/status）
    停用会把 USERGRANT 写成 'disabled'，原来的值（空串或 'ICT' 这类遗留角色）会被覆盖，
    启用则统一恢复为空串（非管理员）。管理员身份不在本接口的可逆范围内。
    """
    disabled: bool
