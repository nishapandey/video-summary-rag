"""Retrieve relevant chunks and generate a grounded multi-turn answer."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Episode
from app.schemas import AskResponse, ChatMessage, SourceChunk
from app.services.embed import embed_query, get_openai


def _format_ts(seconds: float) -> str:
    s = int(max(0, seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def _search_query(question: str, history: list[ChatMessage]) -> str:
    """Blend recent turns so follow-ups like 'what about that?' still retrieve well."""
    if not history:
        return question
    recent = history[-6:]
    lines = [f"{m.role}: {m.content[:500]}" for m in recent]
    lines.append(f"user: {question}")
    return "\n".join(lines)


async def ask(
    session: AsyncSession,
    question: str,
    channel_id: int | None = None,
    top_k: int | None = None,
    history: list[ChatMessage] | None = None,
) -> AskResponse:
    settings = get_settings()
    k = top_k or settings.rag_top_k
    history = history or []

    query_vec = await embed_query(_search_query(question, history))
    vec_literal = "[" + ",".join(str(float(x)) for x in query_vec) + "]"

    if channel_id is not None:
        sql = text(
            """
            SELECT c.id, c.episode_id, c.start_s, c.end_s, c.text,
                   1 - (c.embedding <=> CAST(:emb AS vector)) AS score
            FROM chunks c
            JOIN episodes e ON e.id = c.episode_id
            WHERE e.channel_id = :channel_id AND e.status = 'ready'
            ORDER BY c.embedding <=> CAST(:emb AS vector)
            LIMIT :k
            """
        )
        params = {"emb": vec_literal, "channel_id": channel_id, "k": k}
    else:
        sql = text(
            """
            SELECT c.id, c.episode_id, c.start_s, c.end_s, c.text,
                   1 - (c.embedding <=> CAST(:emb AS vector)) AS score
            FROM chunks c
            JOIN episodes e ON e.id = c.episode_id
            WHERE e.status = 'ready'
            ORDER BY c.embedding <=> CAST(:emb AS vector)
            LIMIT :k
            """
        )
        params = {"emb": vec_literal, "k": k}

    rows = (await session.execute(sql, params)).mappings().all()
    if not rows:
        return AskResponse(
            answer="No indexed episodes yet. Ingest a channel or video first, then ask again.",
            sources=[],
        )

    episode_ids = {int(r["episode_id"]) for r in rows}
    ep_result = await session.execute(
        select(Episode).where(Episode.id.in_(episode_ids)).options(selectinload(Episode.channel))
    )
    episodes = {e.id: e for e in ep_result.scalars().all()}

    sources: list[SourceChunk] = []
    context_blocks: list[str] = []
    for i, r in enumerate(rows, start=1):
        ep = episodes.get(int(r["episode_id"]))
        if not ep:
            continue
        start_s = float(r["start_s"])
        src = SourceChunk(
            episode_id=ep.id,
            episode_title=ep.title,
            url=f"{ep.url}&t={int(start_s)}s" if "t=" not in ep.url else ep.url,
            start_s=start_s,
            end_s=float(r["end_s"]),
            text=str(r["text"]),
            score=float(r["score"]),
        )
        if "watch?v=" in ep.url:
            base = ep.url.split("&")[0]
            src.url = f"{base}&t={int(start_s)}s"
        sources.append(src)
        context_blocks.append(
            f"[{i}] {ep.title} @ {_format_ts(start_s)}\n{r['text']}"
        )

    context = "\n\n".join(context_blocks)
    system = (
        "You are Groundcast, a helpful chat assistant for YouTube/podcast transcripts. "
        "Answer using only the provided transcript excerpts and the conversation so far. "
        "Cite sources inline like [1], [2] referring to the excerpt numbers. "
        "If the context is insufficient, say you don't have enough information from the ingested episodes. "
        "Be concise and conversational. Mention episode titles and timestamps when helpful. "
        "For follow-up questions, use prior turns for pronouns and references, but still ground claims in the excerpts."
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    for turn in history[-12:]:
        messages.append({"role": turn.role, "content": turn.content})
    messages.append(
        {
            "role": "user",
            "content": f"Transcript excerpts:\n{context}\n\nQuestion: {question}",
        }
    )

    client = get_openai()
    completion = await client.chat.completions.create(
        model=settings.llm_chat_model,
        messages=messages,
        temperature=0.2,
        max_tokens=settings.chat_max_tokens,
    )
    message = completion.choices[0].message
    answer = (message.content or "").strip()
    # Reasoning models may spend the budget on thinking; fall back if needed
    if not answer:
        answer = (getattr(message, "reasoning_content", None) or "").strip()
    if not answer:
        answer = "The model returned an empty answer. Try asking again."

    return AskResponse(answer=answer, sources=sources)
