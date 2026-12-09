from sqlmodel.ext.asyncio.session import AsyncSession
from app.core.database import engine


async def get_db():
    """
    获取数据库会话
    """
    async with AsyncSession(engine) as session:
        try:
            yield session
        finally:
            await session.close()