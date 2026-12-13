"""Google SSO auth routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import get_settings
from app.schemas import AuthMeResponse
from app.services.google_auth import (
    build_authorize_url,
    exchange_code,
    fetch_userinfo,
    new_oauth_state,
)

router = APIRouter(prefix="/api/auth")


@router.get("/google")
async def google_login(request: Request):
    settings = get_settings()
    if not settings.google_oauth_configured:
        raise HTTPException(
            status_code=503,
            detail="Google SSO is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
        )
    state = new_oauth_state()
    request.session["oauth_state"] = state
    return RedirectResponse(build_authorize_url(state))


@router.get("/google/callback")
async def google_callback(request: Request, code: str | None = None, state: str | None = None):
    settings = get_settings()
    if not code:
        raise HTTPException(status_code=400, detail="Missing OAuth code")
    expected = request.session.get("oauth_state")
    if not expected or state != expected:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")

    try:
        tokens = await exchange_code(code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OAuth token exchange failed: {exc}") from exc

    access = tokens.get("access_token")
    if not access:
        raise HTTPException(status_code=400, detail="No access token from Google")

    try:
        info = await fetch_userinfo(access)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to fetch Google profile: {exc}") from exc

    request.session.pop("oauth_state", None)
    request.session["google_access_token"] = access
    if tokens.get("refresh_token"):
        request.session["google_refresh_token"] = tokens["refresh_token"]
    request.session["google_email"] = info.get("email")
    request.session["google_name"] = info.get("name") or info.get("email")
    request.session["google_picture"] = info.get("picture")

    return RedirectResponse(f"{settings.frontend_url.rstrip('/')}/?sso=ok")


@router.get("/me", response_model=AuthMeResponse)
async def auth_me(request: Request) -> AuthMeResponse:
    email = request.session.get("google_email")
    return AuthMeResponse(
        signed_in=bool(email and request.session.get("google_access_token")),
        email=email,
        name=request.session.get("google_name"),
        picture=request.session.get("google_picture"),
        google_oauth_configured=get_settings().google_oauth_configured,
    )


@router.post("/logout")
async def auth_logout(request: Request):
    for key in list(request.session.keys()):
        if key.startswith("google_") or key == "oauth_state":
            request.session.pop(key, None)
    return {"ok": True}
