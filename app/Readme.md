# SMT智慧数据看板后端——FastAPI重构

## 一、项目结构

```
app/
├── core/                       # 核心全局组件
│   ├── __init__.py
│   ├── config.py               # 全局配置（如设置类）
│   ├── middleware.py           # 自定义中间件（日志、请求ID等）
│   ├── exceptions.py           # 全局异常处理器 + 自定义业务异常
│   ├── responses.py            # 统一响应模型（ApiResponse, success/fail函数）
│   └── dependencies.py         # 全局依赖（如数据库会话、认证依赖）
├── routers/                    # 路由模块（按业务拆分）
├── models/                     # 数据库模型
├── schemas/                    # Pydantic 模型
├── services/                   # 业务逻辑层
├── utils/                      # 工具函数
└── main.py                     # 应用入口（注册全局组件）
```

