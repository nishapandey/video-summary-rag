from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


settings = get_settings()

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session


async def init_db() -> None:
    from pgvector.sqlalchemy import Vector  # noqa: F401
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.execute(
            __import__("sqlalchemy").text("CREATE EXTENSION IF NOT EXISTS vector")
        )
        await conn.run_sync(Base.metadata.create_all)
        # HNSW index for cosine similarity (idempotent)
        await conn.execute(
            __import__("sqlalchemy").text(
                """
                CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
                ON chunks
                USING hnsw (embedding vector_cosine_ops)
                """
            )
        )
