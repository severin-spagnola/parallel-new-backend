from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
import secrets
import os

from database import SessionLocal
from models import ExternalAccount as ExternalAccountORM
from main import get_current_user  # reuse existing auth helpers
from main import (
    _build_google_auth_url,
    _exchange_google_code,
    upsert_external_account,
    ALLOWED_INTEGRATION_PROVIDERS,
    GOOGLE_GMAIL_SCOPE,
    GOOGLE_CALENDAR_SCOPE,
    BACKEND_URL,
)

router = APIRouter(prefix="/integrations", tags=["integrations"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@router.get("/status")
def integrations_status(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    accounts = (
        db.query(ExternalAccountORM)
        .filter(ExternalAccountORM.user_id == current_user.id)
        .all()
    )
    status_map = {
        "gmail": {"connected": False, "last_updated_at": None},
        "calendar": {"connected": False, "last_updated_at": None},
    }
    provider_to_key = {
        "google_gmail": "gmail",
        "google_calendar": "calendar",
    }
    for acct in accounts:
        key = provider_to_key.get(acct.provider)
        if not key:
            continue
        status_map[key] = {
            "connected": bool(acct.access_token),
            "last_updated_at": acct.updated_at.isoformat() if acct.updated_at else None,
        }
    return status_map


@router.get("/google/gmail/start")
def start_google_gmail_oauth(request: Request, current_user=Depends(get_current_user)):
    state = secrets.token_urlsafe(16)
    request.session["oauth_state_google_gmail"] = state
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/gmail/callback"
    url = _build_google_auth_url(redirect_uri, GOOGLE_GMAIL_SCOPE, state)
    return RedirectResponse(url=url)


@router.get("/google/calendar/start")
def start_google_calendar_oauth(request: Request, current_user=Depends(get_current_user)):
    state = secrets.token_urlsafe(16)
    request.session["oauth_state_google_calendar"] = state
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/calendar/callback"
    url = _build_google_auth_url(redirect_uri, GOOGLE_CALENDAR_SCOPE, state)
    return RedirectResponse(url=url)


@router.get("/google/gmail/callback", name="google_gmail_callback")
def google_gmail_callback(request: Request, db: Session = Depends(get_db)):
    current_user = get_current_user(request, db)
    state = request.query_params.get("state")
    expected = request.session.get("oauth_state_google_gmail")
    if not state or state != expected:
        raise HTTPException(status_code=400, detail="Invalid state")
    code = request.query_params.get("code")
    if not code:
        raise HTTPException(status_code=400, detail="Missing code")
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/gmail/callback"
    token_data = _exchange_google_code(code, redirect_uri)
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in") or 0
    scopes_raw = token_data.get("scope") or ""
    scopes = scopes_raw.split() if isinstance(scopes_raw, str) else scopes_raw

    from datetime import datetime, timedelta, timezone

    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    upsert_external_account(
        db=db,
        user_id=current_user.id,
        provider="google_gmail",
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        scopes=scopes or [],
    )
    frontend_url = os.getenv("FRONTEND_APP_URL", "/")
    return RedirectResponse(url=f"{frontend_url}/settings?connected=gmail")


@router.get("/google/calendar/callback", name="google_calendar_callback")
def google_calendar_callback(request: Request, db: Session = Depends(get_db)):
    current_user = get_current_user(request, db)
    state = request.query_params.get("state")
    expected = request.session.get("oauth_state_google_calendar")
    if not state or state != expected:
        raise HTTPException(status_code=400, detail="Invalid state")
    code = request.query_params.get("code")
    if not code:
        raise HTTPException(status_code=400, detail="Missing code")
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/calendar/callback"
    token_data = _exchange_google_code(code, redirect_uri)
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in") or 0
    scopes_raw = token_data.get("scope") or ""
    scopes = scopes_raw.split() if isinstance(scopes_raw, str) else scopes_raw

    from datetime import datetime, timedelta, timezone

    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    upsert_external_account(
        db=db,
        user_id=current_user.id,
        provider="google_calendar",
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        scopes=scopes or [],
    )
    frontend_url = os.getenv("FRONTEND_APP_URL", "/")
    return RedirectResponse(url=f"{frontend_url}/settings?connected=calendar")


@router.delete("/{provider}")
def disconnect_integration(
    provider: str,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if provider not in ALLOWED_INTEGRATION_PROVIDERS:
        raise HTTPException(status_code=400, detail="Unsupported provider")
    (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == current_user.id,
            ExternalAccountORM.provider == provider,
        )
        .delete()
    )
    db.commit()
    return {"success": True}
