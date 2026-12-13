"""Background ingest: resolve URL → transcript → chunk → embed → store."""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.models import Channel, Chunk, Episode, EpisodeStatus, TranscriptSource
from app.services.chunking import chunk_segments
from app.services.embed import embed_texts
from app.services.media import resolve_url
from app.services.transcript import get_transcript

logger = logging.getLogger(__name__)

# Ephemeral SSO credentials for in-flight ingest jobs (not persisted)
_episode_google_creds: dict[int, tuple[str | None, str | None]] = {}


async def create_ingest_job(
    session: AsyncSession,
    url: str,
    max_episodes: int,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> tuple[Channel, list[Episode]]:
    channel_name, channel_url, metas = await asyncio.to_thread(
        resolve_url,
        url,
        max_episodes,
        google_access_token,
        google_refresh_token,
    )
    platform = metas[0].platform if metas else "youtube"

    result = await session.execute(
        select(Channel).where(Channel.url.in_([url, channel_url]))
    )
    channel = result.scalar_one_or_none()
    if channel is None:
        channel = Channel(url=channel_url or url, name=channel_name, platform=platform)
        session.add(channel)
        await session.flush()
    else:
        channel.name = channel_name or channel.name
        channel.platform = platform or channel.platform

    episodes: list[Episode] = []
    for meta in metas:
        existing = await session.execute(
            select(Episode).where(Episode.video_id == meta.video_id)
        )
        ep = existing.scalar_one_or_none()
        if ep:
            if ep.status == EpisodeStatus.ready:
                episodes.append(ep)
                continue
            ep.title = meta.title
            ep.url = meta.url
            ep.published_at = meta.published_at
            ep.duration_s = meta.duration_s
            ep.status = EpisodeStatus.pending
            ep.error_message = None
            ep.channel_id = channel.id
            episodes.append(ep)
        else:
            ep = Episode(
                channel_id=channel.id,
                video_id=meta.video_id,
                title=meta.title,
                url=meta.url,
                published_at=meta.published_at,
                duration_s=meta.duration_s,
                status=EpisodeStatus.pending,
            )
            session.add(ep)
            episodes.append(ep)

    await session.commit()
    for ep in episodes:
        await session.refresh(ep)
        if ep.status != EpisodeStatus.ready and (google_access_token or google_refresh_token):
            _episode_google_creds[ep.id] = (google_access_token, google_refresh_token)
    await session.refresh(channel)
    return channel, episodes


async def process_episode(episode_id: int) -> None:
    async with SessionLocal() as session:
        ep = await session.get(Episode, episode_id)
        if not ep:
            return
        if ep.status == EpisodeStatus.ready:
            return

        ep.status = EpisodeStatus.processing
        ep.error_message = None
        await session.commit()

        access, refresh = _episode_google_creds.pop(episode_id, (None, None))

        try:
            segments, source = await asyncio.to_thread(
                get_transcript,
                ep.url,
                access,
                refresh,
            )
            chunks = chunk_segments(segments)
            if not chunks:
                raise RuntimeError("Transcript produced no chunks")

            vectors = await embed_texts([c.text for c in chunks])

            existing = await session.execute(
                select(Chunk).where(Chunk.episode_id == ep.id)
            )
            for old in existing.scalars().all():
                await session.delete(old)

            for chunk, vector in zip(chunks, vectors):
                session.add(
                    Chunk(
                        episode_id=ep.id,
                        start_s=chunk.start_s,
                        end_s=chunk.end_s,
                        text=chunk.text,
                        embedding=vector,
                    )
                )

            ep.transcript_source = TranscriptSource(source)
            ep.status = EpisodeStatus.ready
            await session.commit()
            logger.info("Episode %s ready (%d chunks, %s)", ep.video_id, len(chunks), source)
        except Exception as exc:
            logger.exception("Failed ingesting episode %s", episode_id)
            ep.status = EpisodeStatus.failed
            ep.error_message = str(exc)[:2000]
            await session.commit()


async def run_ingest_episodes(episode_ids: list[int]) -> None:
    for eid in episode_ids:
        await process_episode(eid)
