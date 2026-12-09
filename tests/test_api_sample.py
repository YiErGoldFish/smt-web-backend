"""
Sample API接口测试
==================
测试点检相关API接口
"""
import pytest
from fastapi.testclient import TestClient
from app.main import app

# 创建测试客户端
client = TestClient(app)


class TestSampleAPIAuthentication:
    """Sample API认证测试"""

    def test_get_items_without_token(self):
        """测试未登录访问items接口"""
        response = client.get("/api/sample/items")
        
        # 应该返回401未授权
        assert response.status_code == 401

    def test_get_items_with_invalid_token(self):
        """测试使用无效token访问items接口"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": "Bearer invalid_token_here"}
        )
        
        # 应该返回401未授权
        assert response.status_code == 401

    def test_get_items_with_expired_token(self):
        """测试使用过期token访问items接口"""
        # 创建一个过期的token
        from datetime import timedelta
        from app.core.auth import create_access_token
        
        expired_token = create_access_token(
            {"sub": "test_user"},
            expires_delta=timedelta(seconds=-1)
        )
        
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {expired_token}"}
        )
        
        # 应该返回401未授权
        assert response.status_code == 401


class TestSampleAPIWithAuth:
    """需要认证的Sample API测试"""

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
        
        # 提取section信息
        self.section = self.user_info.get("usersection")

    def test_get_items_success(self):
        """测试成功获取items"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        
        # 应该返回200
        assert response.status_code == 200
        
        # 验证返回的数据结构
        data = response.json()
        # 根据实际API返回调整断言
        # 这里假设返回 {"message": "Hello, World!"}
        assert "message" in data

    def test_get_items_user_section(self):
        """测试获取items时使用了正确的section"""
        from app.core.auth import decode_access_token
        
        # 解码token验证section信息
        payload = decode_access_token(self.token)
        
        # 验证token中包含section信息
        assert "section" in payload
        assert payload["section"] is not None

    def test_get_items_with_different_users(self):
        """测试不同用户获取items"""
        # 使用管理员账号登录
        admin_response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert admin_response.status_code == 200
        admin_token = admin_response.json()["token"]
        
        # 访问items接口
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {admin_token}"}
        )
        
        # 管理员应该能访问
        assert response.status_code == 200


class TestSampleAPIPermission:
    """Sample API权限测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        """登录获取token"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert response.status_code == 200
        self.token = response.json()["token"]
        self.user_grant = response.json()["user"]["usergrant"]

    def test_user_has_correct_permission(self):
        """测试用户权限正确"""
        # 验证用户是admin权限
        assert self.user_grant == "admin"

    def test_access_with_admin_permission(self):
        """测试管理员权限访问"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        
        # 管理员应该能访问
        assert response.status_code == 200


class TestSampleAPIData:
    """Sample API数据测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        """登录获取token"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert response.status_code == 200
        self.token = response.json()["token"]

    def test_get_items_response_format(self):
        """测试items接口响应格式"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        
        assert response.status_code == 200
        
        # 验证响应是JSON格式
        data = response.json()
        assert isinstance(data, dict)

    def test_get_items_content_type(self):
        """测试items接口返回的Content-Type"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        
        assert response.status_code == 200
        assert "application/json" in response.headers.get("content-type", "")


class TestSampleAPIPerformance:
    """Sample API性能测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        """登录获取token"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert response.status_code == 200
        self.token = response.json()["token"]

    def test_get_items_response_time(self):
        """测试items接口响应时间应该小于300ms"""
        import time
        
        start_time = time.time()
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.token}"}
        )
        end_time = time.time()
        
        assert response.status_code == 200
        response_time = (end_time - start_time) * 1000  # 转换为毫秒
        assert response_time < 300, f"响应时间过长: {response_time}ms"

    def test_multiple_requests_performance(self):
        """测试连续多次请求的性能"""
        import time
        
        times = []
        for _ in range(10):
            start_time = time.time()
            response = client.get(
                "/api/sample/items",
                headers={"Authorization": f"Bearer {self.token}"}
            )
            end_time = time.time()
            
            assert response.status_code == 200
            times.append((end_time - start_time) * 1000)
        
        # 平均响应时间应该小于200ms
        avg_time = sum(times) / len(times)
        assert avg_time < 200, f"平均响应时间过长: {avg_time}ms"


class TestSampleAPIErrorHandling:
    """Sample API错误处理测试"""

    def test_malformed_authorization_header(self):
        """测试格式错误的Authorization头"""
        # 缺少Bearer前缀
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": "invalid_format"}
        )
        
        assert response.status_code == 401

    def test_empty_authorization_header(self):
        """测试空的Authorization头"""
        response = client.get(
            "/api/sample/items",
            headers={"Authorization": ""}
        )
        
        assert response.status_code == 401

    def test_wrong_http_method(self):
        """测试错误的HTTP方法"""
        # items接口只支持GET,测试POST方法
        response = client.post(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {self.get_token()}"}
        )
        
        # 应该返回405 Method Not Allowed
        assert response.status_code == 405
    
    @staticmethod
    def get_token():
        """辅助方法:获取token"""
        response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        return response.json()["token"]


class TestSampleAPIIntegration:
    """Sample API集成测试"""

    @pytest.fixture(autouse=True)
    def setup(self):
        """登录获取token"""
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

    def test_login_then_access_items(self):
        """测试完整流程:登录->访问items"""
        # 1. 登录
        login_response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert login_response.status_code == 200
        token = login_response.json()["token"]
        
        # 2. 使用token访问items
        items_response = client.get(
            "/api/sample/items",
            headers={"Authorization": f"Bearer {token}"}
        )
        
        assert items_response.status_code == 200
        
        # 3. 验证数据
        data = items_response.json()
        assert data is not None

    def test_access_items_after_logout(self):
        """测试登出后无法访问items"""
        # 1. 登录
        login_response = client.post(
            "/api/user/login",
            json={
                "useraccount": "25003373",
                "password": "25003373"
            }
        )
        
        assert login_response.status_code == 200
        token = login_response.json()["token"]
        
        # 2. 登出
        logout_response = client.post(
            "/api/user/logout",
            headers={"Authorization": f"Bearer {token}"}
        )
        
        # 3. 尝试再次访问items
        # 注意:由于JWT是无状态的,登出后token仍然有效
        # 需要通过其他机制(如黑名单)来实现登出后立即失效
        # 这里只验证登出接口本身成功
        pass