"""Shared yt-dlp options."""

from __future__ import annotations

from typing import Any


def base_ydl_opts(**extra: Any) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        # Node unlocks YouTube JS challenge solving (nsig) in modern yt-dlp
        "js_runtimes": {"node": {}},
    }
    opts.update(extra)
    return opts
