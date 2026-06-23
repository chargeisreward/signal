"""
S3 Service — 数据库连接管理模块

提供异步 SQLAlchemy 会话工厂和引擎管理。
所有数据库操作通过 async session 进行，支持连接池和健康检查。
"""

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from typing import AsyncGenerator

from src.config import settings


class Base(DeclarativeBase):
    """SQLAlchemy 声明式基类，所有 ORM 模型继承此类。"""
    pass


def createEngine():
    """
    创建异步数据库引擎。

    使用 asyncpg 驱动，配置连接池参数：
    - pool_size: 连接池大小
    - max_overflow: 最大溢出连接
    - pool_pre_ping: 连接前健康检查
    - pool_recycle: 连接回收周期（秒）

    Returns:
        AsyncEngine: 异步引擎实例
    """
    databaseUrl = (
        f"postgresql+asyncpg://{settings.postgresUser}:{settings.postgresPassword}"
        f"@{settings.postgresHost}:{settings.postgresPort}/{settings.postgresDb}"
    )
    engine = create_async_engine(
        databaseUrl,
        echo=settings.debug,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=3600,
    )
    return engine


def createSessionFactory(engine) -> async_sessionmaker[AsyncSession]:
    """
    创建异步会话工厂。

    Args:
        engine: 异步引擎实例

    Returns:
        async_sessionmaker: 会话工厂，用于创建 AsyncSession
    """
    return async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


# 全局引擎和会话工厂（懒加载）
engine = createEngine()
asyncSessionFactory = createSessionFactory(engine)


async def getDb() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI 依赖注入：获取数据库会话。

    使用方式：
        @app.get("/")
        async def index(db: AsyncSession = Depends(getDb)):
            ...

    Yields:
        AsyncSession: 异步数据库会话，请求结束后自动关闭
    """
    async with asyncSessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def checkDbHealth() -> bool:
    """
    检查数据库连接健康状态。

    执行简单 SELECT 1 验证连接可用性。

    Returns:
        bool: True 表示连接正常，False 表示连接失败
    """
    try:
        async with engine.connect() as conn:
            await conn.execute("SELECT 1")
        return True
    except Exception:
        return False
