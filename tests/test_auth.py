"""
双Token认证机制测试
"""
import sys
import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.auth import (
    create_access_token,
    create_refresh_token_string,
    decode_access_token,
)
from app.schemas.user import LoginRequest, UserInfo, LoginResponse


# ==================== Access Token 测试 ====================

class TestAccessToken:
    """Access Token 生成与验证测试"""

    def test_create_access_token_success(self):
        """正常生成 Access Token"""
        token = create_access_token({"sub": "A001", "username": "test", "grant": "admin"})
        assert isinstance(token, str)
        assert len(token) > 0

    def test_decode_access_token_success(self):
        """正常解码 Access Token"""
        data = {"sub": "A001", "username": "test", "grant": "admin"}
        token = create_access_token(data)
        payload = decode_access_token(token)

        assert payload["sub"] == "A001"
        assert payload["username"] == "test"
        assert payload["grant"] == "admin"
        assert payload["type"] == "access"
        assert "exp" in payload

    def test_decode_access_token_expired(self):
        """过期的 Access Token 应抛出异常"""
        from fastapi import HTTPException

        token = create_access_token(
            {"sub": "A001"},
            expires_delta=timedelta(seconds=-1),
        )
        with pytest.raises(HTTPException) as exc_info:
            decode_access_token(token)
        assert exc_info.value.status_code == 401

    def test_decode_access_token_invalid(self):
        """无效的 Token 应抛出异常"""
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            decode_access_token("invalid.token.string")
        assert exc_info.value.status_code == 401

    def test_access_token_contains_type_field(self):
        """Access Token 应包含 type=access 字段"""
        token = create_access_token({"sub": "A001"})
        payload = decode_access_token(token)
        assert payload["type"] == "access"

    def test_access_token_custom_expiry(self):
        """自定义过期时间"""
        token = create_access_token(
            {"sub": "A001"},
            expires_delta=timedelta(minutes=5),
        )
        payload = decode_access_token(token)
        assert payload["sub"] == "A001"


# ==================== Refresh Token 测试 ====================

class TestRefreshToken:
    """Refresh Token 生成测试"""

    def test_create_refresh_token_length(self):
        """刷新令牌应为128位十六进制字符串"""
        token = create_refresh_token_string()
        assert len(token) == 128

    def test_create_refresh_token_uniqueness(self):
        """每次生成的刷新令牌应唯一"""
        tokens = {create_refresh_token_string() for _ in range(100)}
        assert len(tokens) == 100

    def test_create_refresh_token_hex(self):
        """刷新令牌应为有效的十六进制字符串"""
        token = create_refresh_token_string()
        int(token, 16)  # 不抛异常说明是合法十六进制


# ==================== Schema 测试 ====================

class TestSchemas:
    """Schema 数据验证测试"""

    def test_login_request_valid(self):
        """登录请求正常验证"""
        req = LoginRequest(username="admin", password="123456")
        assert req.username == "admin"
        assert req.password == "123456"

    def test_login_request_missing_field(self):
        """登录请求缺少必填字段应报错"""
        with pytest.raises(Exception):
            LoginRequest(username="admin")

    def test_user_info_from_attributes(self):
        """UserInfo 应支持从对象属性构造"""
        info = UserInfo(userid="A001", username="test", usergrant="admin", usersection="ICT")
        assert info.userid == "A001"
        data = info.model_dump()
        assert "userid" in data
        assert "password" not in data  # 确保不含密码


# ==================== UserService 业务逻辑测试 ====================
# 使用 mock 绕过数据库驱动依赖

def _get_user_service(mock_db):
    """创建 UserService 实例（绕过数据库驱动 import）"""
    # 先 mock 掉数据库引擎模块，避免 import 时触发 aioodbc
    if "app.core.database" not in sys.modules:
        sys.modules["app.core.database"] = MagicMock()
    if "app.dependencies.db" not in sys.modules:
        sys.modules["app.dependencies.db"] = MagicMock()

    from app.services.user_service import UserService
    service = UserService.__new__(UserService)
    service.db = mock_db
    return service


class TestUserService:
    """UserService 业务逻辑测试（使用 mock）"""

    @pytest.fixture
    def mock_db(self):
        """创建 mock 数据库会话"""
        return AsyncMock()

    @pytest.fixture
    def user_service(self, mock_db):
        """创建 UserService 实例"""
        return _get_user_service(mock_db)

    @pytest.mark.asyncio
    async def test_authenticate_user_not_found(self, user_service, mock_db):
        """用户不存在时应抛出 BusinessException"""
        from app.schemas.exception import BusinessException, ErrorCode

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(BusinessException) as exc_info:
            await user_service.authenticate("nonexistent", "password")

        assert exc_info.value.code == ErrorCode.USER_NOT_EXIST

    @pytest.mark.asyncio
    async def test_authenticate_wrong_password(self, user_service, mock_db):
        """密码错误时应抛出 BusinessException"""
        from app.schemas.exception import BusinessException, ErrorCode
        from app.models.user_db import User

        mock_user = User(USERID="A001", USERNAME="admin", USERPASS="correct_pass")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_user
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(BusinessException) as exc_info:
            await user_service.authenticate("admin", "wrong_pass")

        assert exc_info.value.code == ErrorCode.PASSWORD_ERROR

    @pytest.mark.asyncio
    async def test_authenticate_success(self, user_service, mock_db):
        """正确的用户名密码应返回 User 对象"""
        from app.models.user_db import User

        mock_user = User(USERID="A001", USERNAME="admin", USERPASS="123456")
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_user
        mock_db.execute = AsyncMock(return_value=mock_result)

        user = await user_service.authenticate("admin", "123456")
        assert user.USERID == "A001"

    @pytest.mark.asyncio
    async def test_logout_revokes_token(self, user_service, mock_db):
        """登出应撤销刷新令牌"""
        from app.models.refresh_token import RefreshToken

        mock_token = RefreshToken(
            id=1,
            token="test_token",
            user_id="A001",
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
            is_revoked=False,
        )
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_token
        mock_db.execute = AsyncMock(return_value=mock_result)
        mock_db.commit = AsyncMock()

        await user_service.logout("test_token")

        assert mock_token.is_revoked is True
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_logout_nonexistent_token(self, user_service, mock_db):
        """登出不存在的令牌不应报错"""
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_db.execute = AsyncMock(return_value=mock_result)

        # 不应抛出异常
        await user_service.logout("nonexistent_token")

    @pytest.mark.asyncio
    async def test_revoke_all_user_tokens(self, user_service, mock_db):
        """批量撤销应更新所有未撤销的令牌"""
        mock_db.execute = AsyncMock()
        mock_db.commit = AsyncMock()

        await user_service.revoke_all_user_tokens("A001")

        mock_db.execute.assert_called_once()
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_refresh_expired_token(self, user_service, mock_db):
        """过期的刷新令牌应抛出异常"""
        from app.schemas.exception import BusinessException, ErrorCode
        from app.models.refresh_token import RefreshToken

        mock_token = RefreshToken(
            id=1,
            token="expired_token",
            user_id="A001",
            expires_at=datetime.now(timezone.utc) - timedelta(days=1),  # 已过期
            is_revoked=False,
        )
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_token
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(BusinessException) as exc_info:
            await user_service.refresh("expired_token")

        assert exc_info.value.code == ErrorCode.TOKEN_EXPIRED

    @pytest.mark.asyncio
    async def test_refresh_revoked_token(self, user_service, mock_db):
        """已撤销的刷新令牌应抛出异常"""
        from app.schemas.exception import BusinessException, ErrorCode

        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None  # is_revoked=True 的查不到
        mock_db.execute = AsyncMock(return_value=mock_result)

        with pytest.raises(BusinessException) as exc_info:
            await user_service.refresh("revoked_token")

        assert exc_info.value.code == ErrorCode.TOKEN_ERROR


# ==================== 限流中间件测试 ====================

class TestRateLimitMiddleware:
    """限流中间件测试"""

    def test_rate_limit_config(self):
        """限流配置应正确初始化"""
        # mock 掉 loguru 避免导入问题
        if "loguru" not in sys.modules:
            sys.modules["loguru"] = MagicMock()

        from app.core.rate_limit import RateLimitMiddleware
        from fastapi import FastAPI

        app = FastAPI()
        middleware = RateLimitMiddleware(app)

        assert "/api/user/login" in middleware.path_limits
        assert "/api/user/refresh" in middleware.path_limits
        login_window, login_limit = middleware.path_limits["/api/user/login"]
        assert login_window == 60
        assert login_limit == 10
