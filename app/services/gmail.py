"""
Gmail service for fetching emails via Google API (httpx-based)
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
    Get a valid access token for Gmail, refreshing if necessary
    """
    account = db.query(ExternalAccount).filter(
        ExternalAccount.user_id == user.id,
        ExternalAccount.provider == "google_gmail"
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


def fetch_unread_emails_raw(access_token: str) -> List[Dict]:
    """
    Fetch unread emails using raw access token
    (Original implementation - kept for compatibility)
    """
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {"q": "is:unread", "maxResults": 20}
    base = "https://www.googleapis.com/gmail/v1/users/me/messages"
    
    try:
        resp = httpx.get(base, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            return []
        
        messages = resp.json().get("messages", []) or []
        results = []
        
        for msg in messages[:20]:
            mid = msg.get("id")
            if not mid:
                continue
            
            detail = httpx.get(f"{base}/{mid}", headers=headers, timeout=10)
            if detail.status_code != 200:
                continue
            
            body = detail.json()
            snippet = body.get("snippet") or ""
            payload = body.get("payload") or {}
            headers_list = payload.get("headers") or []
            header_map = {h.get("name"): h.get("value") for h in headers_list if h.get("name")}
            
            results.append({
                "id": mid,
                "thread_id": body.get("threadId"),
                "from": header_map.get("From", "Unknown"),
                "subject": header_map.get("Subject", "No subject"),
                "snippet": snippet,
                "received_at": body.get("internalDate"),
                "date": header_map.get("Date", ""),
            })
        
        return results
        
    except Exception as e:
        print(f"Error fetching emails: {e}")
        return []


def fetch_unread_emails(user: UserORM, db: Session, max_results: int = 20) -> List[Dict]:
    """
    Fetch unread emails for a user (with automatic token refresh)
    
    This is the main function to use - it handles token refresh automatically.
    
    Returns list of dicts with:
    - id: Gmail message ID
    - from: Sender
    - subject: Email subject  
    - snippet: Preview text
    - date: When received
    """
    access_token = _get_valid_token(user, db)
    
    if not access_token:
        print("No valid Gmail access token")
        return []
    
    return fetch_unread_emails_raw(access_token)