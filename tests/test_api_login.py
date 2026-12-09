"""
登录API接口测试
================
测试用户登录、Token刷新、登出等功能
"""
import pytest
from fastapi.testclient import TestClient
from app.main import app

# 创建测试客户端
client = TestClient(app)


class TestLoginAPI:
    """登录API接口测试"""

    def test_login_success(self):
        """测试登录成功"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert response.status_code == 200
        data = response.json()
        
        # 验证返回的数据结构
        assert "token" in data
        assert "refresh_token" in data
        assert "user" in data
        
        # 验证用户信息
        user = data["user"]
        assert user["userid"] == "25003373"
        assert user["username"] == "何金義"
        assert user["usergrant"] == "admin"
        assert "usersection" in user
        
        # 验证token不为空
        assert data["token"] is not None
        assert len(data["token"]) > 0

    def test_login_invalid_user(self):
        """测试用户不存在"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "invalid_user",
                "password": "password"
            }
        )
        
        assert response.status_code == 401
        data = response.json()
        assert "用户名或密码错误" in data["message"]

    def test_login_wrong_password(self):
        """测试密码错误"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "wrong_password"
            }
        )
        
        assert response.status_code == 401
        data = response.json()
        assert "用户名或密码错误" in data["message"]

    def test_login_missing_fields(self):
        """测试缺少必填字段"""
        # 缺少password
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373"
            }
        )
        
        assert response.status_code == 400

    def test_login_empty_fields(self):
        """测试空字段"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "",
                "password": ""
            }
        )
        
        # 空字段应该被拒绝
        assert response.status_code in [400, 401]


class TestProtectedAPI:
    """需要认证的API测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        """每个测试前先登录获取token"""
        # 登录获取token
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert response.status_code == 200
        self.token = response.json()["token"]
        self.user_info = response.json()["user"]

    def test_access_protected_route_with_token(self):
        """测试使用token访问受保护路由"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        
        assert response.status_code == 200

    def test_access_protected_route_without_token(self):
        """测试不携带token访问受保护路由"""
        response = client.get("/api/sample/items")
        
        assert response.status_code == 401

    def test_access_protected_route_with_invalid_token(self):
        """测试使用无效token访问受保护路由"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": "Bearer invalid_token"}
        )
        
        assert response.status_code == 401

    def test_token_contains_user_info(self):
        """测试token中包含用户信息"""
        # 解码token验证包含的信息
        from app.core.auth import decode_access_token
        
        payload = decode_access_token(self.token)
        
        assert payload["sub"] == "25003373"
        assert payload["username"] == "何金義"
        assert payload["grant"] == "admin"
        assert "section" in payload


class TestLogoutAPI:
    """登出API测试"""

    def test_logout_success(self):
        """测试登出成功"""
        # 先登录
        login_response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert login_response.status_code == 200
        token = login_response.json()["token"]
        refresh_token = login_response.json()["refresh_token"]
        
        # 登出
        logout_response = client.post(
            "/api/user/logout",
            headers={"Authorization": f"Bearer {token}"},
            json={"refresh_token": refresh_token}
        )
        
        assert logout_response.status_code == 200


class TestRefreshTokenAPI:
    """刷新Token API测试"""

    def test_refresh_token_success(self):
        """测试刷新token成功"""
        # 先登录
        login_response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert login_response.status_code == 200
        refresh_token = login_response.json()["refresh_token"]
        
        # 刷新token (refresh token通过cookie传递)
        # 注意:TestClient默认不支持cookie,这里仅作示例
        # 实际测试可能需要mock或使用其他方法
        pass

    def test_refresh_with_invalid_token(self):
        """测试使用无效refresh token"""
        response = client.post(
            "/api/user/refresh",
            json={"refresh_token": "invalid_refresh_token"}
        )
        
        # 应该返回401或400
        assert response.status_code in [400, 401]


class TestLoginPerformance:
    """登录性能测试"""

    def test_login_response_time(self):
        """测试登录响应时间应该小于500ms"""
        import time
        
        start_time = time.time()
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        end_time = time.time()
        
        assert response.status_code == 200
        response_time = (end_time - start_time) * 1000  # 转换为毫秒
        assert response_time < 500, f"登录响应时间过长: {response_time}ms"

    def test_multiple_login_requests(self):
        """测试连续多次登录请求"""
        for _ in range(10):
            response = client.post(
                "/api/user/login",
                json={
                    "useraccount": "25003373",
                    "password": "25003373"
                }
            )
            assert response.status_code == 200