"""Merge timed transcript segments into overlapping text chunks."""

from __future__ import annotations

from dataclasses import dataclass

from app.config import get_settings
from app.services.transcript import Segment


@dataclass
class TextChunk:
    start_s: float
    end_s: float
    text: str


def chunk_segments(segments: list[Segment]) -> list[TextChunk]:
    settings = get_settings()
    max_chars = settings.chunk_max_chars
    overlap = settings.chunk_overlap_chars

    if not segments:
        return []

    chunks: list[TextChunk] = []
    buf_texts: list[str] = []
    buf_start = segments[0].start
    buf_end = segments[0].end
    buf_len = 0

    def flush() -> None:
        nonlocal buf_texts, buf_start, buf_end, buf_len
        if not buf_texts:
            return
        text = " ".join(buf_texts).strip()
        if text:
            chunks.append(TextChunk(start_s=buf_start, end_s=buf_end, text=text))
        # Overlap: keep trailing characters worth of segments
        if overlap > 0 and buf_texts:
            keep: list[str] = []
            keep_len = 0
            for t in reversed(buf_texts):
                if keep_len + len(t) + 1 > overlap and keep:
                    break
                keep.insert(0, t)
                keep_len += len(t) + 1
            # Approximate start from last kept portion — use previous buf_end window
            buf_texts = keep
            buf_len = keep_len
            # Keep end; start drifts forward loosely
            buf_start = max(buf_start, buf_end - 60)
        else:
            buf_texts = []
            buf_len = 0

    for seg in segments:
        piece = seg.text.strip()
        if not piece:
            continue
        add_len = len(piece) + (1 if buf_texts else 0)
        if buf_texts and buf_len + add_len > max_chars:
            flush()
            if not buf_texts:
                buf_start = seg.start
        if not buf_texts:
            buf_start = seg.start
        buf_texts.append(piece)
        buf_end = seg.end
        buf_len += add_len

    flush()
    # Final flush may leave overlap buffer — emit if not already last chunk
    if buf_texts:
        text = " ".join(buf_texts).strip()
        if text and (not chunks or chunks[-1].text != text):
            chunks.append(TextChunk(start_s=buf_start, end_s=buf_end, text=text))

    return chunks
