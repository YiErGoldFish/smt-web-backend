"""
数据库连接测试
"""
import asyncio
from sqlalchemy import text
from app.core.database import engine


async def test_connection():
    """
    测试数据库连接是否正常
    """
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            row = result.scalar()
            if row == 1:
                print("数据库连接成功！")
            else:
                print("数据库连接异常：查询结果不符合预期")
    except Exception as e:
        print(f"数据库连接失败：{e}")
    finally:
        await engine.dispose()


async def test_query_user_table():
    """
    测试查询用户表（ICT_ADDUSER）
    """
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT TOP 5 USERID, USERNAME FROM ICT_ADDUSER"))
            rows = result.fetchall()
            if rows:
                print(f"查询成功，共 {len(rows)} 条记录：")
                for row in rows:
                    print(f"  工号: {row[0]}, 用户名: {row[1]}")
            else:
                print("用户表为空")
    except Exception as e:
        print(f"查询用户表失败：{e}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print("=" * 40)
    print("1. 测试数据库连接...")
    asyncio.run(test_connection())

    print("\n2. 测试查询用户表...")
    asyncio.run(test_query_user_table())
    print("=" * 40)
