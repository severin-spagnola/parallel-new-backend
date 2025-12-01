"""
Google Calendar service for fetching events (httpx-based)
"""
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
import httpx
import os
from sqlalchemy.orm import Session

from models import ExternalAccount, User as UserORM


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def refresh_access_token(refresh_token: str) -> Optional[str]:
    """Refresh an expired OAuth access token"""
    data = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    resp = httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=10)
    if resp.status_code != 200:
        return None
    payload = resp.json()
    return payload.get("access_token")


def _get_valid_token(user: UserORM, db: Session) -> Optional[str]:
    """
    Get a valid access token for Calendar, refreshing if necessary
    """
    account = db.query(ExternalAccount).filter(
        ExternalAccount.user_id == user.id,
        ExternalAccount.provider == "google_calendar"
    ).first()
    
    if not account:
        return None
    
    # Try to use existing token
    access_token = account.access_token
    
    # If we have a refresh token, try refreshing
    if account.refresh_token:
        new_token = refresh_access_token(account.refresh_token)
        if new_token:
            # Update token in database
            account.access_token = new_token
            db.commit()
            access_token = new_token
    
    return access_token


def fetch_events_raw(access_token: str) -> List[Dict]:
    """
    Fetch calendar events using raw access token
    (Original implementation - kept for compatibility)
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=2)
    
    params = {
        "timeMin": start.isoformat(),
        "timeMax": end.isoformat(),
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": 20,
    }
    
    url = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
    
    try:
        resp = httpx.get(url, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            return []
        
        data = resp.json()
        events = data.get("items", []) or []
        normalized = []
        
        today = datetime.now(timezone.utc).date()
        
        for ev in events:
            start_at = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date")
            end_at = ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date")
            
            # Determine if event is today
            is_today = False
            if start_at:
                try:
                    if 'T' in start_at:  # DateTime format
                        event_date = datetime.fromisoformat(start_at.replace('Z', '+00:00')).date()
                    else:  # Date only
                        event_date = datetime.fromisoformat(start_at).date()
                    is_today = event_date == today
                except:
                    pass
            
            normalized.append({
                "id": ev.get("id"),
                "summary": ev.get("summary", "No title"),
                "title": ev.get("summary", "No title"),  # Alias for compatibility
                "start": start_at,
                "start_time": start_at,  # Alias for compatibility
                "end": end_at,
                "end_time": end_at,  # Alias for compatibility
                "location": ev.get("location", ""),
                "is_all_day": bool(ev.get("start", {}).get("date")),
                "is_today": is_today,
                "attendees": len(ev.get("attendees", [])),
                "description": (ev.get("description") or "")[:100],  # First 100 chars
            })
        
        return normalized
        
    except Exception as e:
        print(f"Error fetching calendar events: {e}")
        return []


def fetch_events(access_token: str) -> List[Dict]:
    """
    Fetch calendar events using raw access token
    (Kept for backward compatibility)
    """
    return fetch_events_raw(access_token)


def fetch_upcoming_events(user: UserORM, db: Session, days_ahead: int = 2) -> List[Dict]:
    """
    Fetch upcoming calendar events for a user (with automatic token refresh)
    
    This is the main function to use - it handles token refresh automatically.
    
    Returns list of dicts with:
    - id: Event ID
    - summary/title: Event title
    - start/start_time: Start datetime
    - end/end_time: End datetime
    - location: Location
    - is_today: Whether event is today
    - attendees: Number of attendees
    """
    access_token = _get_valid_token(user, db)
    
    if not access_token:
        print("No valid Calendar access token")
        return []
    
    return fetch_events_raw(access_token)