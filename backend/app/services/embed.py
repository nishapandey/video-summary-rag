"""Embeddings (local fastembed) + OpenAI-compatible chat client."""

from __future__ import annotations

from openai import AsyncOpenAI

from app.config import get_settings

_client: AsyncOpenAI | None = None
_embedder = None


def get_openai() -> AsyncOpenAI:
    """Chat/completions client pointed at AGENT_* (or OpenAI fallback)."""
    global _client
    if _client is None:
        settings = get_settings()
        if not settings.llm_api_key:
            raise RuntimeError("AGENT_API_KEY (or OPENAI_API_KEY) is not set")
        kwargs: dict = {"api_key": settings.llm_api_key}
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
        _client = AsyncOpenAI(**kwargs)
    return _client


def _get_embedder():
    global _embedder
    if _embedder is None:
        from fastembed import TextEmbedding

        settings = get_settings()
        _embedder = TextEmbedding(model_name=settings.embedding_model)
    return _embedder


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed with local fastembed (agent gateway has no /embeddings)."""
    if not texts:
        return []
    import asyncio

    embedder = _get_embedder()

    def _run() -> list[list[float]]:
        return [list(map(float, vec)) for vec in embedder.embed(texts)]

    return await asyncio.to_thread(_run)


async def embed_query(text: str) -> list[float]:
    vectors = await embed_texts([text])
    return vectors[0]
