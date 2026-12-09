"""
刷新令牌数据模型
================
本模块定义刷新令牌数据表模型，用于存储和管理用户的刷新令牌。

数据表说明：
-----------
表名：REFRESH_TOKEN
用途：存储用户的刷新令牌，支持Token轮转和撤销机制

设计理念：
---------
刷新令牌使用安全随机字符串（128位十六进制）而非JWT，
原因：
1. 安全性：随机字符串无法被伪造或解析
2. 可撤销：存储在数据库中，可以随时撤销
3. 轮转机制：每次刷新生成新Token，旧Token立即失效
4. 设备追踪：记录设备信息，便于安全审计

字段说明：
---------
- id: 自增主键
- token: 刷新令牌字符串（128位十六进制，唯一索引）
- user_id: 关联用户ID（索引，便于查询用户的所有Token）
- device_info: 设备信息（User-Agent等）
- expires_at: 过期时间（UTC时间）
- created_at: 创建时间（UTC时间）
- is_revoked: 是否已撤销（默认False）

Token生命周期：
--------------
1. 创建：用户登录时生成，有效期7天
2. 使用：Access Token过期后，用于刷新获取新Token
3. 轮转：每次刷新后，旧Token标记为已撤销，生成新Token
4. 撤销：用户登出或管理员强制撤销

使用示例：
    from app.models.refresh_token import RefreshToken
    from datetime import datetime, timedelta, timezone
    
    # 创建刷新令牌
    refresh_token = RefreshToken(
        token="abc123...",  # 128位十六进制字符串
        user_id="12345678",
        device_info="Mozilla/5.0...",
        expires_at=datetime.now(timezone.utc) + timedelta(days=7)
    )
    
    # 查询有效令牌
    stmt = select(RefreshToken).where(
        RefreshToken.token == "abc123...",
        RefreshToken.is_revoked == False
    )
    
    # 撤销令牌
    token_record.is_revoked = True

安全特性：
---------
- HttpOnly Cookie：防止XSS攻击
- Token轮转：防止Token重放攻击
- 数据库存储：支持即时撤销
- 设备追踪：便于安全审计
"""

from sqlmodel import SQLModel, Field
from typing import Optional
from datetime import datetime, timezone


class RefreshToken(SQLModel, table=True):
    """
    刷新令牌数据模型
    
    存储用户的刷新令牌，支持Token轮转和撤销机制。
    
    表名：REFRESH_TOKEN
    主键：id（自增）
    
    属性说明：
    ----------
    id: int - 自增主键
    token: str - 刷新令牌字符串（128位十六进制，唯一索引）
    user_id: str - 关联用户ID（索引）
    device_info: str - 设备信息（User-Agent等）
    expires_at: datetime - 过期时间（UTC时间）
    created_at: datetime - 创建时间（UTC时间）
    is_revoked: bool - 是否已撤销
    
    使用示例：
        # 创建刷新令牌
        refresh_token = RefreshToken(
            token=secrets.token_hex(64),
            user_id="12345678",
            expires_at=datetime.now(timezone.utc) + timedelta(days=7)
        )
        
        # 检查令牌是否有效
        if not token_record.is_revoked and token_record.expires_at > datetime.now(timezone.utc):
            # 令牌有效，可以刷新
            pass
    
    注意：
        expires_at使用UTC时间，确保跨时区一致性
    """
    __tablename__ = "REFRESH_TOKEN"

    id: Optional[int] = Field(default=None, primary_key=True)
    token: str = Field(max_length=128, unique=True, index=True)  # 刷新令牌（128位十六进制）
    user_id: str = Field(max_length=8, index=True)               # 关联用户ID
    device_info: Optional[str] = Field(default=None, max_length=256)  # 设备信息
    expires_at: datetime                                          # 过期时间（UTC）
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc)) # 创建时间（UTC）
    is_revoked: bool = Field(default=False)                       # 是否已撤销
