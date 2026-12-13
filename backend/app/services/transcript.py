"""Fetch captions via yt-dlp, or fall back to faster-whisper on audio."""

from __future__ import annotations

import json
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp

from app.config import get_settings
from app.services.media import drive_file_id, is_drive_url
from app.services.ytdlp_common import base_ydl_opts

logger = logging.getLogger(__name__)

_whisper_model = None


@dataclass
class Segment:
    start: float
    end: float
    text: str


def _parse_vtt(content: str) -> list[Segment]:
    segments: list[Segment] = []
    # Match timestamp lines: 00:00:01.000 --> 00:00:04.000
    pattern = re.compile(
        r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*"
        r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})"
    )
    blocks = re.split(r"\n\n+", content.strip())
    for block in blocks:
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        ts_line = None
        text_lines: list[str] = []
        for ln in lines:
            if "-->" in ln:
                ts_line = ln
            elif not ln.isdigit() and not ln.startswith("WEBVTT") and not ln.startswith("NOTE"):
                # Strip VTT tags
                cleaned = re.sub(r"<[^>]+>", "", ln).strip()
                if cleaned:
                    text_lines.append(cleaned)
        if not ts_line or not text_lines:
            continue
        m = pattern.search(ts_line)
        if not m:
            continue
        start = (
            int(m.group(1)) * 3600
            + int(m.group(2)) * 60
            + int(m.group(3))
            + int(m.group(4)) / 1000
        )
        end = (
            int(m.group(5)) * 3600
            + int(m.group(6)) * 60
            + int(m.group(7))
            + int(m.group(8)) / 1000
        )
        text = " ".join(text_lines)
        # Deduplicate overlapping auto-caption repeats
        if segments and segments[-1].text == text:
            segments[-1].end = end
            continue
        segments.append(Segment(start=start, end=end, text=text))
    return segments


def _parse_json3(content: str) -> list[Segment]:
    data = json.loads(content)
    segments: list[Segment] = []
    for event in data.get("events") or []:
        segs = event.get("segs")
        if not segs:
            continue
        text = "".join(s.get("utf8", "") for s in segs).replace("\n", " ").strip()
        if not text or text == "\n":
            continue
        start_ms = event.get("tStartMs", 0)
        dur_ms = event.get("dDurationMs", 0)
        start = start_ms / 1000.0
        end = (start_ms + dur_ms) / 1000.0
        if segments and segments[-1].text == text:
            segments[-1].end = end
            continue
        segments.append(Segment(start=start, end=end, text=text))
    return segments


def _find_caption_file(directory: Path) -> Path | None:
    preferred = list(directory.glob("*.en.vtt")) + list(directory.glob("*.en.json3"))
    if preferred:
        return preferred[0]
    any_caps = list(directory.glob("*.vtt")) + list(directory.glob("*.json3"))
    return any_caps[0] if any_caps else None


def fetch_captions(video_url: str) -> list[Segment] | None:
    """Try to download English captions. Returns None if unavailable."""
    with tempfile.TemporaryDirectory(prefix="caps_") as tmp:
        outtmpl = str(Path(tmp) / "%(id)s.%(ext)s")
        ydl_opts = base_ydl_opts(
            skip_download=True,
            writesubtitles=True,
            writeautomaticsub=True,
            subtitleslangs=["en", "en-US", "en-GB"],
            subtitlesformat="vtt/json3/best",
            outtmpl=outtmpl,
            ignore_no_formats_error=True,
        )
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([video_url])
        except Exception as exc:
            logger.warning("Caption download failed for %s: %s", video_url, exc)
            return None

        cap_file = _find_caption_file(Path(tmp))
        if not cap_file:
            return None

        content = cap_file.read_text(encoding="utf-8", errors="ignore")
        if cap_file.suffix == ".json3":
            segments = _parse_json3(content)
        else:
            segments = _parse_vtt(content)

        return segments or None


def _get_whisper():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel

        settings = get_settings()
        logger.info("Loading Whisper model: %s", settings.whisper_model)
        _whisper_model = WhisperModel(settings.whisper_model, device="cpu", compute_type="int8")
    return _whisper_model


def _download_drive_media(
    file_id: str,
    dest_dir: Path,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> Path:
    """Download a Drive file via SSO token, falling back to public gdown."""
    out = dest_dir / "drive_media"

    if google_access_token:
        from app.services.google_drive import download_drive_file_sync

        return download_drive_file_sync(
            file_id,
            out,
            access_token=google_access_token,
            refresh_token=google_refresh_token,
        )

    import gdown

    path = gdown.download(id=file_id, output=str(out), quiet=False, fuzzy=True)
    if not path:
        raise RuntimeError(
            "Failed to download Google Drive file. Sign in with Google (SSO), "
            "or share it as 'Anyone with the link'."
        )
    media = Path(path)
    if not media.exists() or media.stat().st_size < 64:
        raise RuntimeError(
            "Google Drive download was empty. Sign in with Google (SSO) or make the file public."
        )
    head = media.read_bytes()[:200].lower()
    if b"<html" in head or b"<!doctype" in head:
        raise RuntimeError(
            "Google Drive returned an HTML page instead of media. "
            "Sign in with Google (SSO), or share as 'Anyone with the link' (Viewer)."
        )
    return media


def _to_wav(src: Path, dest_dir: Path) -> Path:
    """Extract/convert any media file to wav via ffmpeg (yt-dlp postprocessor)."""
    outtmpl = str(dest_dir / "audio.%(ext)s")
    ydl_opts = base_ydl_opts(
        format="bestaudio/best",
        outtmpl=outtmpl,
        postprocessors=[
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
                "preferredquality": "192",
            }
        ],
    )
    # Local path download via yt-dlp/ffmpeg pipeline
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([str(src)])
    wavs = list(dest_dir.glob("audio.*"))
    if not wavs:
        # Fallback: ask ffmpeg directly
        wav = dest_dir / "audio.wav"
        import subprocess

        subprocess.run(
            ["ffmpeg", "-y", "-i", str(src), "-ac", "1", "-ar", "16000", str(wav)],
            check=True,
            capture_output=True,
        )
        return wav
    return wavs[0]


def transcribe_with_whisper(
    video_url: str,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> list[Segment]:
    """Download audio (YouTube or Drive) and transcribe with faster-whisper."""
    with tempfile.TemporaryDirectory(prefix="audio_") as tmp:
        tmp_path = Path(tmp)
        if is_drive_url(video_url):
            file_id = drive_file_id(video_url)
            if not file_id:
                raise RuntimeError(f"Could not parse Drive id from {video_url}")
            media = _download_drive_media(
                file_id,
                tmp_path,
                google_access_token=google_access_token,
                google_refresh_token=google_refresh_token,
            )
            audio_path = _to_wav(media, tmp_path)
        else:
            outtmpl = str(tmp_path / "audio.%(ext)s")
            ydl_opts = base_ydl_opts(
                format="bestaudio/best",
                outtmpl=outtmpl,
                postprocessors=[
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "wav",
                        "preferredquality": "192",
                    }
                ],
            )
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([video_url])
            audio_files = list(tmp_path.glob("audio.*"))
            if not audio_files:
                raise RuntimeError(f"No audio downloaded for {video_url}")
            audio_path = audio_files[0]

        model = _get_whisper()
        segments_iter, _info = model.transcribe(str(audio_path), language="en", vad_filter=True)
        return [
            Segment(start=float(s.start), end=float(s.end), text=s.text.strip())
            for s in segments_iter
            if s.text and s.text.strip()
        ]


def get_transcript(
    video_url: str,
    google_access_token: str | None = None,
    google_refresh_token: str | None = None,
) -> tuple[list[Segment], str]:
    """
    Prefer captions; fall back to Whisper.

    Returns (segments, source) where source is 'captions' or 'whisper'.
    """
    if not is_drive_url(video_url):
        segments = fetch_captions(video_url)
        if segments:
            logger.info("Using captions for %s (%d segments)", video_url, len(segments))
            return segments, "captions"

    logger.info("No captions for %s — running Whisper", video_url)
    segments = transcribe_with_whisper(
        video_url,
        google_access_token=google_access_token,
        google_refresh_token=google_refresh_token,
    )
    return segments, "whisper"
