"""
用户数据模型
============
本模块定义用户数据表模型，映射数据库中的ICT_ADDUSER表。

数据表说明：
-----------
表名：ICT_ADDUSER
用途：存储SMT产线系统的用户信息，包括工号、用户名、权限等

字段说明：
---------
- USERID: 用户工号（主键，最大长度8）
- USERNAME: 用户名（最大长度20）
- USERPASS: 用户密码（最大长度20，注意：当前为明文存储，生产环境应改为哈希）
- USERGRANT: 用户权限级别（最大长度10）
- USERSECTION: 用户所属科别（最大长度8）
- ICTADDGRANT: ICT权限（整数）
- RACKGRANT: 料塔权限（整数）
- FTRECIPEGRANT: FT配方权限（整数，本系统不读写：该列被其他线上软件共用）
- SAMPLEGRANT: 样品到期点检权限（整数，对应 /line/sample）
- GLASSGRANT: 玻璃权限（整数）
- CHECKGRANT: 开班点检权限（整数，对应 /line/check）
- PRODUCTIONGRANT: 生产数据管理权限（整数，对应 /line/product）
- INQUIREGRANT: 一键查询权限（整数，对应 /line/inquire）
- KNOWLEDGEGRANT: 工程知识仓库权限（整数，对应 /tower/knowledge）
- APPSTOREGRANT: 内部应用商店权限（整数，对应 /tower/appstore）

权限说明：
---------
各 *GRANT 列统一为档位制，含义按模块不同（详见 app/core/permissions.py）：
- 0: 不可访问
- 1: 只读
- 2: 新增/编辑/执行/上传
- 3: 删除/审核/维护配置
- 4: 跨课别或删除他人数据（仅部分模块有）

开班点检（CHECKGRANT）的分级含义：
- 0: 不能访问点检模块
- 1: 只能查看任务、记录与统计
- 2: 可执行点检（提交结果、上传证据图）
- 3: 可维护设备、模板、步骤与计划

USERGRANT 为 'admin' 的账号隐含 3 档，并且只有它可以处理他人上传的证据图片。

使用示例：
    from app.models.user_db import User
    from sqlalchemy import select
    
    # 查询用户
    stmt = select(User).where(User.USERNAME == "张三")
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    # 创建用户（通常通过数据库管理工具创建）
    user = User(
        USERID="12345678",
        USERNAME="张三",
        USERPASS="password123",
        USERGRANT="admin",
        USERSECTION="生产科"
    )

注意：
    当前密码字段USERPASS为明文存储，
    生产环境应改为哈希存储（如bcrypt），
    并在认证时使用哈希比对。
"""

from sqlmodel import SQLModel,Field
from typing import Optional

class User(SQLModel,table = True):
    """
    用户数据模型
    
    映射数据库表ICT_ADDUSER，存储用户基本信息和权限配置。
    
    表名：ICT_ADDUSER
    主键：USERID（工号）
    
    属性说明：
    ----------
    USERID: str - 用户工号，唯一标识，最大长度8
    USERNAME: str - 用户名，用于登录，最大长度20
    USERPASS: str - 用户密码，最大长度20（明文存储，需改进）
    USERGRANT: str - 用户权限级别，最大长度10
    USERSECTION: str - 用户所属科别，最大长度8
    ICTADDGRANT: int - ICT模块权限级别
    RACKGRANT: int - 料塔模块权限级别
    FTRECIPEGRANT: int - FT配方模块权限级别
    SAMPLEGRANT: int - 样品到期点检模块权限级别
    GLASSGRANT: int - 玻璃模块权限级别
    CHECKGRANT: int - 开班点检模块权限级别
    
    使用示例：
        # 查询用户
        user = await db.execute(select(User).where(User.USERID == "12345678"))
        
        # 访问用户属性
        print(user.USERNAME)
        print(user.USERGRANT)
    """
    __tablename__ = 'ICT_ADDUSER'

    USERID:Optional[str] = Field(max_length=8,primary_key=True)  # 工号（主键）
    USERNAME:Optional[str] = Field(max_length=20)                # 用户名
    USERPASS:Optional[str] = Field(max_length=20)                # 密码（明文，需改进）
    USERGRANT:Optional[str] = Field(max_length=10)               # 权限级别
    USERSECTION:Optional[str] =Field(max_length=8)               # 所属科别
    ICTADDGRANT:Optional[int] = None                             # ICT权限
    RACKGRANT:Optional[int] = None                               # 料塔权限
    FTRECIPEGRANT:Optional[int] = None                           # FT配方权限（其他软件共用，本系统不读写）
    SAMPLEGRANT:Optional[int] = None                             # 样品到期点检权限（/line/sample）
    GLASSGRANT:Optional[int] = None                              # 玻璃权限
    CHECKGRANT:Optional[int] = None                              # 开班点检权限（/line/check）
    PRODUCTIONGRANT:Optional[int] = None                         # 生产数据管理权限（/line/product）
    INQUIREGRANT:Optional[int] = None                            # 一键查询权限（/line/inquire）
    KNOWLEDGEGRANT:Optional[int] = None                          # 工程知识仓库权限（/tower/knowledge）
    APPSTOREGRANT:Optional[int] = None                           # 内部应用商店权限（/tower/appstore）