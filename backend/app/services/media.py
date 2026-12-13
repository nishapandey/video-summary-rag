"""Resolve YouTube + Google Drive URLs into ingestable episode metadata."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp

from app.services.ytdlp_common import base_ydl_opts

logger = logging.getLogger(__name__)

_WATCH_ID = re.compile(
    r"(?:youtube\.com/watch\?.*?v=|youtu\.be/|youtube\.com/shorts/)([A-Za-z0-9_-]{6,})"
)
_DRIVE_ID = re.compile(
    r"(?:drive\.google\.com/(?:file/d/|open\?id=|uc\?.*?id=)|docs\.google\.com/.*?/d/)([A-Za-z0-9_-]{10,})"
)


@dataclass
class EpisodeMeta:
    video_id: str
    title: str
    url: str
    channel_name: str
    channel_url: str
    published_at: datetime | None
    duration_s: float | None
    platform: str = "youtube"


def _parse_upload_date(raw: str | None) -> datetime | None:
    if not raw or len(raw) < 8:
        return None
    try:
        return datetime.strptime(raw[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def youtube_id(url: str) -> str | None:
    m = _WATCH_ID.search(url)
    return m.group(1) if m else None


def drive_file_id(url: str) -> str | None:
    m = _DRIVE_ID.search(url)
    if m:
        return m.group(1)
    parsed = urlparse(url)
    if "drive.google.com" not in parsed.netloc and "docs.google.com" not in parsed.netloc:
        return None
    qs = parse_qs(parsed.query)
    if "id" in qs and qs["id"]:
        return qs["id"][0]
    return None


def is_drive_url(url: str) -> bool:
    return drive_file_id(url) is not None


def drive_view_url(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def _drive_is_public(file_id: str) -> bool:
    view = drive_view_url(file_id)
    try:
        with httpx.Client(follow_redirects=False, timeout=20.0) as client:
            resp = client.head(view, headers={"User-Agent": "Mozilla/5.0"})
            location = resp.headers.get("location", "")
            if resp.status_code in (401, 403) or "ServiceLogin" in location or "accounts.google.com" in location:
                return False
            dl = client.get(
                f"https://drive.google.com/uc?export=download&id={file_id}",
                headers={"User-Agent": "Mozilla/5.0"},
                follow_redirects=True,
            )
            ctype = (dl.headers.get("content-type") or "").lower()
            body_prefix = dl.text[:500].lower() if ctype.startswith("text/html") else ""
            if "accounts.google.com" in str(dl.url) or "servicelogin" in body_prefix or "sign in" in body_prefix:
                return False
            return True
    except Exception as exc:
        logger.warning("Drive public-check failed for %s: %s", file_id, exc)
        return False


def _private_drive_error() -> ValueError:
    return ValueError(
        "This Google Drive file is not publicly accessible (Google asked for sign-in). "
        "Sign in with Google (SSO) in Groundcast, or in Drive set Share → General access → "
        "Anyone with the link → Viewer, then try again."
    )


def _resolve_drive(
    url: str,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> tuple[str, str, list[EpisodeMeta]]:
    file_id = drive_file_id(url)
    if not file_id:
        raise ValueError(f"Not a Google Drive file URL: {url}")

    view = drive_view_url(file_id)
    title = file_id
    duration_s: float | None = None
    public = _drive_is_public(file_id)

    if not public:
        if not google_access_token:
            raise _private_drive_error()
        # Authenticated metadata via Drive API
        from app.services.google_drive import get_drive_file_meta_sync

        try:
            meta_json = get_drive_file_meta_sync(file_id, google_access_token)
            title = str(meta_json.get("name") or title)
            vmeta = meta_json.get("videoMediaMetadata") or {}
            if vmeta.get("durationMillis") is not None:
                duration_s = float(vmeta["durationMillis"]) / 1000.0
        except PermissionError as exc:
            # Try refresh once
            if google_refresh_token:
                from app.services.google_drive import _refresh_sync

                token = _refresh_sync(google_refresh_token)
                meta_json = get_drive_file_meta_sync(file_id, token)
                title = str(meta_json.get("name") or title)
                vmeta = meta_json.get("videoMediaMetadata") or {}
                if vmeta.get("durationMillis") is not None:
                    duration_s = float(vmeta["durationMillis"]) / 1000.0
            else:
                raise ValueError(str(exc)) from exc
    else:
        try:
            with yt_dlp.YoutubeDL(base_ydl_opts(skip_download=True, ignoreerrors=True)) as ydl:
                info = ydl.extract_info(view, download=False)
            if info:
                title = str(info.get("title") or title)
                if info.get("duration") is not None:
                    duration_s = float(info["duration"])
        except Exception as exc:
            logger.info("yt-dlp Drive metadata unavailable for %s: %s", file_id, exc)

    meta = EpisodeMeta(
        video_id=f"gdrive:{file_id}",
        title=title,
        url=view,
        channel_name="Google Drive",
        channel_url=view,
        published_at=None,
        duration_s=duration_s,
        platform="gdrive",
    )
    return "Google Drive", view, [meta]


def _entry_to_meta(entry: dict[str, Any], fallback_channel: str = "") -> EpisodeMeta | None:
    video_id = entry.get("id") or entry.get("url")
    if not video_id:
        return None
    if isinstance(video_id, str) and video_id.startswith("http"):
        parsed = youtube_id(video_id) or drive_file_id(video_id)
        video_id = parsed or video_id

    url = entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={video_id}"
    if url and not str(url).startswith("http"):
        url = f"https://www.youtube.com/watch?v={video_id}"

    title = entry.get("title") or video_id
    channel_name = (
        entry.get("channel")
        or entry.get("uploader")
        or entry.get("playlist_uploader")
        or fallback_channel
        or "Unknown"
    )
    channel_url = (
        entry.get("channel_url")
        or entry.get("uploader_url")
        or entry.get("playlist_uploader_url")
        or ""
    )
    duration = entry.get("duration")
    published = _parse_upload_date(entry.get("upload_date"))
    extractor = str(entry.get("extractor") or entry.get("ie_key") or "").lower()
    platform = "gdrive" if "drive" in extractor else "youtube"

    return EpisodeMeta(
        video_id=str(video_id),
        title=str(title),
        url=str(url),
        channel_name=str(channel_name),
        channel_url=str(channel_url),
        published_at=published,
        duration_s=float(duration) if duration is not None else None,
        platform=platform,
    )


def _resolve_ytdlp(url: str, max_episodes: int) -> tuple[str, str, list[EpisodeMeta]]:
    info: dict[str, Any] | None = None
    last_error: Exception | None = None

    try:
        with yt_dlp.YoutubeDL(
            base_ydl_opts(
                extract_flat="in_playlist",
                skip_download=True,
                playlistend=max_episodes,
                ignoreerrors=True,
            )
        ) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        last_error = exc
        logger.warning("yt-dlp resolve failed for %s: %s", url, exc)

    if not info:
        vid = youtube_id(url)
        if vid:
            logger.warning(
                "Using bare video-id fallback for %s (yt-dlp metadata unavailable: %s)",
                url,
                last_error,
            )
            meta = EpisodeMeta(
                video_id=vid,
                title=vid,
                url=f"https://www.youtube.com/watch?v={vid}",
                channel_name="YouTube",
                channel_url=f"https://www.youtube.com/watch?v={vid}",
                published_at=None,
                duration_s=None,
                platform="youtube",
            )
            return meta.channel_name, meta.channel_url, [meta]
        detail = f" ({last_error})" if last_error else ""
        raise ValueError(f"Could not resolve URL: {url}{detail}")

    if info.get("_type") not in ("playlist", "multi_video") and info.get("id"):
        meta = _entry_to_meta(info)
        if not meta:
            raise ValueError(f"Could not parse video: {url}")
        channel_url = meta.channel_url or url
        return meta.channel_name, channel_url, [meta]

    entries = info.get("entries") or []
    channel_name = (
        info.get("channel")
        or info.get("uploader")
        or info.get("title")
        or "Unknown channel"
    )
    channel_url = (
        info.get("channel_url")
        or info.get("uploader_url")
        or info.get("webpage_url")
        or url
    )

    episodes: list[EpisodeMeta] = []
    for entry in entries:
        if not entry:
            continue
        meta = _entry_to_meta(entry, fallback_channel=str(channel_name))
        if meta:
            episodes.append(meta)
        if len(episodes) >= max_episodes:
            break

    if not episodes:
        raise ValueError(f"No videos found for URL: {url}")

    return str(channel_name), str(channel_url), episodes


def resolve_url(
    url: str,
    max_episodes: int = 10,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> tuple[str, str, list[EpisodeMeta]]:
    """
    Resolve a channel, YouTube video, or Google Drive file URL.

    Returns (channel_name, channel_url, episodes).
    """
    url = url.strip()
    if is_drive_url(url):
        return _resolve_drive(
            url,
            google_access_token=google_access_token,
            google_refresh_token=google_refresh_token,
        )
    return _resolve_ytdlp(url, max_episodes)
