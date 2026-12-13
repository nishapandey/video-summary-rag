"""Back-compat re-exports — media resolution lives in app.services.media."""

from app.services.media import EpisodeMeta, resolve_url

__all__ = ["EpisodeMeta", "resolve_url"]
