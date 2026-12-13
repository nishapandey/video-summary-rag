from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import Channel, Episode, EpisodeStatus
from app.schemas import (
    AskRequest,
    AskResponse,
    ChannelOut,
    EpisodeOut,
    HealthResponse,
    IngestRequest,
    IngestResponse,
)
from app.services.ingest import create_ingest_job, run_ingest_episodes
from app.services.rag import ask as rag_ask

router = APIRouter(prefix="/api")


def _channel_out(channel: Channel, episode_count: int = 0, ready_count: int = 0) -> ChannelOut:
    return ChannelOut(
        id=channel.id,
        url=channel.url,
        name=channel.name,
        platform=channel.platform,
        created_at=channel.created_at,
        episode_count=episode_count,
        ready_count=ready_count,
    )


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        openai_configured=settings.llm_configured,
        google_oauth_configured=settings.google_oauth_configured,
    )


@router.post("/channels", response_model=IngestResponse)
async def ingest_channel(
    body: IngestRequest,
    background: BackgroundTasks,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> IngestResponse:
    settings = get_settings()
    max_eps = body.max_episodes or settings.max_episodes_default
    access = request.session.get("google_access_token")
    refresh = request.session.get("google_refresh_token")
    try:
        channel, episodes = await create_ingest_job(
            db,
            body.url.strip(),
            max_eps,
            google_access_token=access,
            google_refresh_token=refresh,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to resolve URL: {exc}") from exc

    to_process = [e.id for e in episodes if e.status != EpisodeStatus.ready]
    if to_process:
        background.add_task(run_ingest_episodes, to_process)

    counts = await db.execute(
        select(
            func.count(Episode.id),
            func.count(Episode.id).filter(Episode.status == EpisodeStatus.ready),
        ).where(Episode.channel_id == channel.id)
    )
    total, ready = counts.one()

    return IngestResponse(
        channel=_channel_out(channel, episode_count=int(total), ready_count=int(ready)),
        episodes=[EpisodeOut.model_validate(e) for e in episodes],
        message=f"Queued {len(to_process)} episode(s) for ingest",
    )


@router.get("/channels", response_model=list[ChannelOut])
async def list_channels(db: AsyncSession = Depends(get_db)) -> list[ChannelOut]:
    result = await db.execute(select(Channel).order_by(Channel.created_at.desc()))
    channels = result.scalars().all()
    out: list[ChannelOut] = []
    for ch in channels:
        counts = await db.execute(
            select(
                func.count(Episode.id),
                func.count(Episode.id).filter(Episode.status == EpisodeStatus.ready),
            ).where(Episode.channel_id == ch.id)
        )
        total, ready = counts.one()
        out.append(_channel_out(ch, episode_count=int(total), ready_count=int(ready)))
    return out


@router.get("/channels/{channel_id}/episodes", response_model=list[EpisodeOut])
async def list_episodes(
    channel_id: int,
    db: AsyncSession = Depends(get_db),
) -> list[EpisodeOut]:
    ch = await db.get(Channel, channel_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Channel not found")
    result = await db.execute(
        select(Episode)
        .where(Episode.channel_id == channel_id)
        .order_by(Episode.published_at.desc().nullslast(), Episode.id.desc())
    )
    return [EpisodeOut.model_validate(e) for e in result.scalars().all()]


@router.delete("/channels/{channel_id}")
async def delete_channel(channel_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    ch = await db.get(Channel, channel_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Channel not found")
    await db.delete(ch)
    await db.commit()
    return {"ok": True, "deleted": "channel", "id": channel_id}


@router.delete("/episodes/{episode_id}")
async def delete_episode(episode_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    ep = await db.get(Episode, episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    channel_id = ep.channel_id
    await db.delete(ep)
    await db.flush()

    # Drop channel if it has no remaining episodes
    remaining = await db.execute(
        select(func.count(Episode.id)).where(Episode.channel_id == channel_id)
    )
    if int(remaining.scalar_one()) == 0:
        ch = await db.get(Channel, channel_id)
        if ch:
            await db.delete(ch)

    await db.commit()
    return {"ok": True, "deleted": "episode", "id": episode_id, "channel_id": channel_id}


@router.post("/ask", response_model=AskResponse)
async def ask_question(
    body: AskRequest,
    db: AsyncSession = Depends(get_db),
) -> AskResponse:
    settings = get_settings()
    if not settings.llm_configured:
        raise HTTPException(
            status_code=503,
            detail="AGENT_API_KEY (or OPENAI_API_KEY) is not configured",
        )
    try:
        return await rag_ask(
            db,
            question=body.question.strip(),
            channel_id=body.channel_id,
            top_k=body.top_k,
            history=body.history,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
