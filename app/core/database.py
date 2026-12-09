"""
数据库连接管理模块
==================
本模块负责管理数据库连接和会话，主要功能包括：
- 创建异步数据库引擎（使用aioodbc驱动）
- 配置数据库连接池
- 提供数据库会话获取函数

技术栈：
- SQLAlchemy: Python ORM框架
- SQLModel: 基于Pydantic的SQLAlchemy扩展，提供类型安全
- aioodbc: 异步ODBC驱动，用于连接SQL Server数据库

使用示例：
    # 在API路由中获取数据库会话
    from app.dependencies.db import get_db
    
    @router.get("/users")
    async def get_users(db: AsyncSession = Depends(get_db)):
        result = await db.execute(select(User))
        users = result.scalars().all()
        return users
"""

from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings

# 从配置中读取数据库连接参数
DB_USER = settings.DB_USER
DB_PASSWORD = settings.DB_PASSWORD
DB_HOST = settings.DB_HOST
DB_PORT = settings.DB_PORT
DB_NAME = settings.DB_NAME

# 拼接连接串（使用aioodbc异步驱动）
# 连接字符串格式：mssql+aioodbc://用户名:密码@主机:端口/数据库?参数
# TrustServerCertificate=yes: 信任服务器证书，避免SSL证书验证问题
# 驱动必须用 ODBC Driver 17：旧版 "SQL Server" 驱动不支持 >4000 字符的
# Unicode 参数绑定（SQL_WLONGVARCHAR），大 JSON 入库直接报 HY104
DB_URL = (
    f"mssql+aioodbc://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
    "?driver=ODBC+Driver+17+for+SQL+Server"
    "&TrustServerCertificate=yes"
)

# 创建异步引擎
# engine是SQLAlchemy的核心对象，负责管理数据库连接池和执行SQL语句
engine = create_async_engine(
    DB_URL,
    echo=settings.ENV == "dev",  # 开发环境下打印SQL语句，便于调试
    future=True,  # 使用SQLAlchemy 2.0风格
    pool_size=settings.DB_POOL_MAX_IDLE,  # 连接池保持的连接数
    max_overflow=settings.DB_POOL_MAX_OPEN - settings.DB_POOL_MAX_IDLE,  # 连接池允许的最大额外连接数
)

#获取会话
async def get_session():
    """
    获取数据库会话（生成器函数）
    
    创建异步数据库会话，用于执行数据库操作。
    使用上下文管理器确保会话在使用后自动关闭。
    
    返回：
        AsyncSession: 异步数据库会话对象
        
    使用示例：
        async with AsyncSession(engine) as session:
            result = await session.execute(select(User))
            users = result.scalars().all()
    
    注意：
        这是一个生成器函数，通常配合FastAPI的Depends使用：
        @router.get("/users")
        async def get_users(session: AsyncSession = Depends(get_session)):
            ...
    """
    async with AsyncSession(engine) as session:
        yield session