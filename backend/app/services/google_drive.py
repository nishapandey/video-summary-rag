"""Authenticated Google Drive downloads via the user's SSO token."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def _refresh_sync(refresh_token: str) -> str:
    settings = get_settings()
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        return resp.json()["access_token"]


def get_drive_file_meta_sync(file_id: str, access_token: str) -> dict[str, Any]:
    with httpx.Client(timeout=30.0) as client:
        resp = client.get(
            f"{DRIVE_FILES_URL}/{file_id}",
            params={"fields": "id,name,mimeType,size,videoMediaMetadata"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code == 401:
            raise PermissionError("Google access token expired or invalid")
        if resp.status_code == 403:
            raise PermissionError(
                "Google Drive denied access. Sign in with an account that can open this file."
            )
        if resp.status_code == 404:
            raise FileNotFoundError("Google Drive file not found")
        resp.raise_for_status()
        return resp.json()


def download_drive_file_sync(
    file_id: str,
    dest: Path,
    access_token: str,
    refresh_token: str | None = None,
) -> Path:
    """Download a Drive file with the user's OAuth token (SSO)."""
    token = access_token
    try:
        meta = get_drive_file_meta_sync(file_id, token)
    except PermissionError:
        if not refresh_token:
            raise
        token = _refresh_sync(refresh_token)
        meta = get_drive_file_meta_sync(file_id, token)

    mime = (meta.get("mimeType") or "").lower()
    name = meta.get("name") or file_id

    export_map = {
        "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
    }

    def _download(url: str, params: dict | None = None) -> httpx.Response:
        nonlocal token
        with httpx.Client(timeout=180.0, follow_redirects=True) as client:
            resp = client.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 401 and refresh_token:
                token = _refresh_sync(refresh_token)
                resp = client.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
            return resp

    if mime in export_map:
        export_mime, ext = export_map[mime]
        out = dest.with_suffix(ext) if not dest.suffix else dest
        resp = _download(
            f"{DRIVE_FILES_URL}/{file_id}/export",
            params={"mimeType": export_mime},
        )
    else:
        suffix = Path(name).suffix or ""
        out = dest if dest.suffix else dest.with_suffix(suffix)
        resp = _download(f"{DRIVE_FILES_URL}/{file_id}", params={"alt": "media"})

    if resp.status_code == 403:
        raise PermissionError(
            "Google Drive denied download. Sign in with Google (SSO) using an account "
            "that can open this file."
        )
    resp.raise_for_status()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(resp.content)
    if out.stat().st_size < 64:
        raise RuntimeError("Drive download was empty")
    logger.info("Downloaded Drive file %s → %s (%d bytes)", file_id, out.name, out.stat().st_size)
    return out
