# 测试说明

## 测试文件结构

```
tests/
├── __init__.py
├── test_auth.py              # 认证功能单元测试
├── test_api_login.py         # 登录API接口测试
├── test_api_sample.py        # Sample API接口测试
├── pytest.ini                # pytest配置文件
└── README.md                 # 本文件
```

## 运行测试

### 1. 安装测试依赖

```powershell
pip install pytest pytest-asyncio pytest-cov
```

### 2. 运行所有测试

```powershell
# 在项目根目录运行
pytest

# 或使用详细输出
pytest -v

# 运行特定测试文件
pytest tests/test_api_login.py

# 运行特定测试类
pytest tests/test_api_login.py::TestLoginAPI

# 运行特定测试方法
pytest tests/test_api_login.py::TestLoginAPI::test_login_success
```

### 3. 查看测试覆盖率

```powershell
# 运行测试并生成覆盖率报告
pytest --cov=app --cov-report=html

# 然后在浏览器中打开 htmlcov/index.html 查看详细报告
```

### 4. 并行测试(可选)

```powershell
# 安装 pytest-xdist
pip install pytest-xdist

# 并行运行测试
pytest -n auto
```

## 测试说明

### test_api_login.py - 登录API测试

**测试内容:**
- ✅ 登录成功场景
- ✅ 用户不存在场景
- ✅ 密码错误场景
- ✅ 缺少必填字段
- ✅ 空字段验证
- ✅ Token验证
- ✅ 访问受保护路由
- ✅ 登出功能
- ✅ 性能测试

**运行命令:**
```powershell
pytest tests/test_api_login.py -v
```

### test_api_sample.py - Sample API测试

**测试内容:**
- ✅ 认证测试(无token、无效token、过期token)
- ✅ 成功获取items
- ✅ Section信息验证
- ✅ 权限测试
- ✅ 数据格式验证
- ✅ 性能测试
- ✅ 错误处理
- ✅ 集成测试

**运行命令:**
```powershell
pytest tests/test_api_sample.py -v
```

## 测试数据

测试使用真实数据库中的用户:
- **用户ID:** 25003373
- **密码:** 25003373
- **权限:** admin

⚠️ **注意:** 测试会真实调用数据库,请确保:
1. 数据库连接正常
2. 测试用户存在
3. 测试环境与生产环境隔离

## 常见问题

### 1. 测试失败: ModuleNotFoundError

**原因:** 缺少依赖包

**解决:**
```powershell
pip install loguru pytest pytest-asyncio pytest-cov
```

### 2. 测试失败: 数据库连接错误

**原因:** 数据库未启动或配置错误

**解决:**
- 检查数据库是否运行
- 检查 `.env` 文件中的数据库配置
- 确认网络连接正常

### 3. 测试失败: 用户不存在

**原因:** 测试用户不存在于数据库

**解决:**
- 在数据库中创建测试用户
- 或修改测试代码中的用户ID和密码

### 4. 异步测试警告

**原因:** pytest-asyncio 版本问题

**解决:**
```powershell
pip install pytest-asyncio>=0.21.0
```

## 持续集成

可以将测试集成到CI/CD流程中:

```yaml
# .github/workflows/test.yml
name: Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: windows-latest
    
    steps:
    - uses: actions/checkout@v3
    
    - name: Set up Python
      uses: actions/setup-python@v4
      with:
        python-version: '3.13'
    
    - name: Install dependencies
      run: |
        python -m pip install --upgrade pip
        pip install -r requirements.txt
        pip install pytest pytest-asyncio pytest-cov
    
    - name: Run tests
      run: |
        pytest --cov=app --cov-report=xml
    
    - name: Upload coverage
      uses: codecov/codecov-action@v3
```

## 最佳实践

1. **测试隔离:** 每个测试应该独立,不依赖其他测试
2. **使用Fixtures:** 使用pytest fixture管理测试数据和状态
3. **清晰的断言:** 断言信息应该清晰易懂
4. **合理的覆盖率:** 不需要100%覆盖,关注核心业务逻辑
5. **定期运行:** 代码提交前运行测试,确保没有破坏现有功能

## 扩展阅读

- [pytest文档](https://docs.pytest.org/)
- [FastAPI测试文档](https://fastapi.tiangolo.com/tutorial/testing/)
- [pytest-asyncio文档](https://pytest-asyncio.readthedocs.io/)