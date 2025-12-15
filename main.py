import os, re, uuid, json, asyncio, secrets
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Literal

from fastapi import FastAPI, Request, Response, Depends, HTTPException, status, APIRouter
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel
from jose import jwt, JWTError
from passlib.context import CryptContext
from sqlalchemy.orm import Session
from sqlalchemy import func, event
from authlib.integrations.starlette_client import OAuth
from starlette.requests import Request as StarletteRequest

from starlette.middleware.sessions import SessionMiddleware
import httpx

from database import SessionLocal, Base, engine
from models import (
    User,
    User as UserORM,
    UserCredential as UserCredentialORM,
    Organization as OrganizationORM,
    Room as RoomORM,
    ChatInstance as ChatInstanceORM,
    Message as MessageORM,
    InboxTask as InboxTaskORM,
    Notification as NotificationORM,
    MemoryRecord as MemoryORM,
    AgentProfile as AgentORM,
    Task as TaskORM,
    RoomMember as RoomMemberORM,
    ExternalAccount as ExternalAccountORM,
    DailyBrief as DailyBriefORM,
    EventLog as EventLogORM,
    CreateUserRequest,
    AuthLoginRequest,
    InboxCreateRequest,
    NotificationOut,
    RoleUpdate,
    TaskIn,
    TaskOut,
    TaskUpdate,
    CreateRoomRequest,
    CreateRoomResponse,
    CreateChatInstanceRequest,
    MemoryQueryRequest,
    MessageOut,
    ChatInstanceOut,
    OrgOut,
    OrgMemberOut,
    UserOut,
    ActivateRequest,
    Permissions,
    RoomOut,
    RoomMemberOut,
    RoomMemberCreate,
    InboxTaskOut,
    InboxUpdateRequest,
)

from openai import OpenAI
from config import config, OPENAI_MODEL, openai_client
from dotenv import load_dotenv
from urllib.parse import urlencode
from app.api import org_graph, org_stats, outbound, admin

load_dotenv()

import logging

logger = logging.getLogger("parallel-backend")
logger.setLevel(logging.INFO)
import re

# ============================================================


# App + CORS


# ============================================================
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI(title="Parallel Workspace — Clean Rebuild")

api_router = APIRouter(prefix="/api")

origins = [
    "http://localhost:5173",
    "https://parallelos.ai",
    "https://www.parallelos.ai",
]

pwd_context = CryptContext(schemes=["bcrypt_sha256", "bcrypt"], deprecated="auto")

# ---- auth config (unchanged) ----
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 1440

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,   # same key you already use for JWTs
    same_site=config.COOKIE_SAMESITE,
    https_only=config.COOKIE_SECURE,
)

# ---- middleware ----
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Allowed user roles (short-term); can override via env
ROLE_OPTIONS = [
    r.strip()
    for r in os.getenv("ROLE_OPTIONS").split(",")
    if r.strip()
]

# Mock GitHub repo data (until real integration is wired)
GITHUB_MOCK_FILES = [
    {"path": "README.md", "type": "file"},
    {"path": "docs/plan.md", "type": "file"},
    {"path": "src/app.py", "type": "file"},
    {"path": "src/api/routes.py", "type": "file"},
]
GITHUB_MOCK_CONTENT = {
    "README.md": "# Mock Repo\n\nConnect GitHub to see real content.\n",
    "docs/plan.md": "# Plan\n\n- [ ] Hook up GitHub OAuth\n- [ ] List files from API\n- [ ] Edit and commit\n",
    "src/app.py": "print('hello from mock repo')\n",
    "src/api/routes.py": "# routes placeholder\n",
}

# ============================================================


# Models + classes


# ============================================================

class AskModeRequest(BaseModel):
    user_id: str
    user_name: str
    content: str
    mode: Literal["self", "teammate", "team"] = "self"
    target_agent: Optional[str] = None


class ChatAskRequest(BaseModel):
    message: Optional[str] = None
    content: Optional[str] = None
    mode: Optional[str] = "self"

class RoomResponse(BaseModel):
    room_id: str
    room_name: str
    active_chat_id: Optional[str] = None
    active_chat_name: Optional[str] = None
    project_summary: str
    memory_summary: str
    memory_count: int
    messages: List[MessageOut]

    class Config:
        from_attributes = True


class ChatMessagesResponse(BaseModel):
    chat: ChatInstanceOut
    messages: List[MessageOut]

class InboxUpdateRequest(BaseModel):
    status: Literal["open", "done", "archived"]
    priority: Optional[str] = None

class InboxTaskOut(BaseModel):
    id: str
    content: str
    status: str
    priority: Optional[str]
    room_id: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True

class NotificationCreate(BaseModel):
    title: str
    message: Optional[str] = None
    room_id: Optional[str] = None
    source_message_id: Optional[str] = None
    priority: Optional[str] = None
    tags: List[str] = []
    type: Optional[str] = "task"
    task_id: Optional[str] = None

# ============================================================


# Utilities


# ============================================================

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def summarize_event_detail(raw_detail: str) -> str:
    """
    Condense event detail to keep the activity feed scannable.
    Uses OpenAI gpt-4o-mini; falls back to raw text on failure.
    """
    text = (raw_detail or "").strip()
    if not text:
        return ""

    prompt = f"Summarize this activity in under 10 words: {text}"
    client = openai_client
    if not client:
        return text

    try:
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=50,
        )
        summary = (resp.choices[0].message.content or "").strip()
        if summary:
            words = summary.split()
            if len(words) > 10:
                summary = " ".join(words[:10])
            return summary
    except Exception as e:
        logger.exception("Failed to summarize event detail: %s", e)

    # Fallback: return original text truncated to 10 words if no summary
    words = text.split()
    return " ".join(words[:10])


@event.listens_for(EventLogORM, "before_insert")
def _summarize_event_detail_before_insert(mapper, connection, target):
    """
    Ensure event log detail is summarized before persisting.
    """
    try:
        target.detail = summarize_event_detail(getattr(target, "detail", ""))
    except Exception as e:
        logger.exception("Failed to summarize event log detail before insert: %s", e)


def create_notification_safe(
    db: Session,
    *,
    user_id: str,
    title: str,
    message: str,
    notif_type: str = "task",
    task_id: Optional[str] = None,
) -> Optional[NotificationORM]:
    """
    Safely create a notification, skipping invalid task references and rolling back on errors.
    """
    try:
        task_ref = task_id
        if task_ref:
            exists = (
                db.query(TaskORM.id)
                .filter(TaskORM.id == task_ref)
                .first()
            )
            if not exists:
                logger.warning("Skipping notification: task %s not found", task_ref)
                task_ref = None

        notif = NotificationORM(
            id=str(uuid.uuid4()),
            user_id=user_id,
            type=notif_type or "task",
            title=title,
            message=message,
            task_id=task_ref,
            created_at=datetime.now(timezone.utc),
            is_read=False,
        )
        db.add(notif)
        db.flush()
        return notif
    except Exception as e:
        logger.exception("Failed to create notification: %s", e)
        db.rollback()
        return None

from textwrap import dedent

MAX_CONTEXT_MESSAGES = 30  # last 30 messages per chat instance
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
ALLOWED_INTEGRATION_PROVIDERS = {"google_gmail", "google_calendar"}
SELF_REMINDER_PATTERNS = [
    r"\bremind me to (.+)",
    r"\bremind myself to (.+)",
    r"\bdon't let me forget to (.+)",
    r"\bmake sure i (.+)",
]
TEAMMATE_REMINDER_PATTERNS = [
    r"\bremind\s+(?P<name>[A-Z][a-z]+)\s+to\s+(?P<body>.+)",
    r"\bnotify\s+(?P<name>[A-Z][a-z]+)\s+to\s+(?P<body>.+)",
    r"\btell\s+(?P<name>[A-Z][a-z]+)\s+to\s+(?P<body>.+)",
    r"\bping\s+(?P<name>[A-Z][a-z]+)\s+to\s+(?P<body>.+)",
]

def build_system_context(
    db: Session,
    room: RoomORM,
    chat_instance: ChatInstanceORM | None = None,
) -> str:
    """
    Super minimal context:
    - Only messages from THIS room / chat instance.
    - No org-wide summaries.
    - No teammate activity blobs.
    """

    query = db.query(MessageORM).filter(MessageORM.room_id == room.id)
    if chat_instance:
        query = query.filter(MessageORM.chat_instance_id == chat_instance.id)

    messages = (
        query.order_by(MessageORM.created_at.asc())
        .limit(MAX_CONTEXT_MESSAGES)
        .all()
    )

    # Format as simple chat transcript
    lines = []
    for m in messages:
        who = m.sender_name or m.sender_id or "Unknown"
        role = m.role or "user"
        content = (m.content or "").strip()
        # keep it short in case of huge messages
        if len(content) > 1200:
            content = content[:1200] + " ...[truncated]"
        lines.append(f"{who} ({role}): {content}")

    transcript = "\n".join(lines) if lines else "(no prior messages in this room yet)"

    chat_label = ""
    if chat_instance:
        chat_label = f"\n- chat_id: {chat_instance.id}\n- chat_name: {chat_instance.name}"

    ctx = dedent(
        f"""
        You are inside a shared project room.

        Room metadata:
        - room_id: {room.id}
        - room_name: {room.name or "(unnamed room)"}
        {chat_label}

        Below is the recent message history for THIS room/chat only:

        --- ROOM MESSAGES START ---
        {transcript}
        --- ROOM MESSAGES END ---
        """
    ).strip()

    return ctx


def build_team_activity_context(
    db: Session,
    room: RoomORM,
    current_user: UserORM,
    max_messages: int = 50,
) -> str:
    """
    Provide a light-weight view of recent teammate activity in this room.
    Uses the most recent message per teammate (excluding the current user)
    across all chats in the room.
    """
    recent_messages = (
        db.query(MessageORM)
        .join(ChatInstanceORM, ChatInstanceORM.id == MessageORM.chat_instance_id)
        .filter(
            ChatInstanceORM.room_id == room.id,
            MessageORM.role == "user",
            MessageORM.sender_id.like("user:%"),
        )
        .order_by(MessageORM.created_at.desc())
        .limit(max_messages)
        .all()
    )

    latest_by_user: dict[str, MessageORM] = {}
    for msg in recent_messages:
        sender = msg.sender_id or ""
        if not sender.startswith("user:"):
            continue
        uid = sender.replace("user:", "", 1)
        if uid == current_user.id:
            continue
        if uid not in latest_by_user:
            latest_by_user[uid] = msg

    if not latest_by_user:
        return ""

    user_map = {
        u.id: u
        for u in db.query(UserORM).filter(UserORM.id.in_(latest_by_user.keys())).all()
    }

    parts = ["Recent team activity (latest per teammate):"]
    for uid, msg in sorted(
        latest_by_user.items(),
        key=lambda item: item[1].created_at or datetime.min,
        reverse=True,
    ):
        user_obj = user_map.get(uid)
        display_name = user_obj.name if user_obj and getattr(user_obj, "name", None) else uid
        content = msg.content or ""
        if len(content) > 120:
            content = content[:117] + "..."
        ts = msg.created_at.isoformat() if msg.created_at else ""
        parts.append(f"- {display_name}: {content} ({ts})")

    return "\n".join(parts)


def upsert_external_account(
    db: Session,
    user_id: str,
    provider: str,
    access_token: str,
    refresh_token: Optional[str],
    expires_at: Optional[datetime],
    scopes: List[str],
) -> ExternalAccountORM:
    acct = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == provider,
        )
        .first()
    )
    now = datetime.now(timezone.utc)
    if not acct:
        acct = ExternalAccountORM(
            id=str(uuid.uuid4()),
            user_id=user_id,
            provider=provider,
            created_at=now,
        )
        db.add(acct)

    acct.access_token = access_token
    acct.refresh_token = refresh_token
    acct.expires_at = expires_at
    acct.scopes = scopes or []
    acct.updated_at = now
    db.commit()
    db.refresh(acct)
    return acct


def get_valid_access_token(
    db: Session, user_id: str, provider: str
) -> Optional[str]:
    acct = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == provider,
        )
        .first()
    )
    if not acct:
        return None
    now = datetime.now(timezone.utc)
    if acct.expires_at and acct.expires_at > now:
        return acct.access_token

    if not acct.refresh_token:
        return None

    data = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
        "grant_type": "refresh_token",
        "refresh_token": acct.refresh_token,
    }
    resp = httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=10)
    if resp.status_code != 200:
        # refresh failed; invalidate tokens
        acct.access_token = None
        acct.expires_at = None
        db.add(acct)
        db.commit()
        return None
    payload = resp.json()
    expires_in = payload.get("expires_in", 0)
    acct.access_token = payload.get("access_token")
    acct.expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    acct.updated_at = datetime.now(timezone.utc)
    db.add(acct)
    db.commit()
    db.refresh(acct)
    return acct.access_token


class MissingIntegrationsError(Exception):
    def __init__(self, missing: List[str]):
        super().__init__("missing_integrations")
        self.missing = missing


def _check_brief_integrations(db: Session, user_id: str):
    missing = []
    gmail = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == "google_gmail",
            ExternalAccountORM.access_token.isnot(None),
        )
        .first()
    )
    cal = (
        db.query(ExternalAccountORM)
        .filter(
            ExternalAccountORM.user_id == user_id,
            ExternalAccountORM.provider == "google_calendar",
            ExternalAccountORM.access_token.isnot(None),
        )
        .first()
    )
    if not gmail:
        missing.append("gmail")
    if not cal:
        missing.append("calendar")
    if missing:
        raise MissingIntegrationsError(missing)

def generate_daily_brief(user: UserORM, db: Session) -> dict:
    logger.info(f"Starting brief generation for user {user.id}")
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    
    # Import your services
    from app.services.gmail import fetch_unread_emails
    from app.services.calendar import fetch_upcoming_events
    
    # Fetch REAL data
    try:
        emails = fetch_unread_emails(user, db)
        logger.info(f"Fetched {len(emails)} emails")
    except Exception as e:
        logger.error(f"Failed to fetch emails: {e}")
        emails = []
    
    try:
        calendar_events = fetch_upcoming_events(user, db)
        logger.info(f"Fetched {len(calendar_events)} calendar events")
    except Exception as e:
        logger.error(f"Failed to fetch calendar: {e}")
        calendar_events = []
    
    # Format to match frontend expectations
    personal = {
        "unread_emails": emails,  # ← Changed from "emails" to "unread_emails"
        "calendar": calendar_events,  # ← Keep this as fallback
        "upcoming_meetings": calendar_events,  # ← Also provide this
        "priorities": [],  # TODO: AI-generated priorities
        "mentions": [],  # TODO: Extract @mentions from chat
        "actions": [],  # TODO: AI-suggested actions
    }
    
    org = {
        "top_org_risks": [{"title": "Org risks", "summary": "Coming soon"}],
        "department_statuses": [{"title": "Department status", "summary": "Coming soon"}],
        "bottlenecks": [{"title": "Bottlenecks", "summary": "Coming soon"}],
        "org_activity_summary": [{"title": "Org activity", "summary": "Coming soon"}],
    }
    
    outbound = {
        "at_risk_clients": [{"title": "At-risk clients", "summary": "Coming soon"}],
        "client_opportunities": [{"title": "Client opportunities", "summary": "Coming soon"}],
        "external_triggers": [{"title": "External triggers", "summary": "Coming soon"}],
        "outbound_recommendations": [{"title": "Recommendations", "summary": "Coming soon"}],
    }
    
    return {
        "date": today,
        "generated_at": now.isoformat(),
        "personal": personal,
        "org": org,
        "outbound": outbound,
    }

import inspect

@api_router.get("/org/me", response_model=OrgOut)
def org_me(request: Request, db: Session = Depends(get_db)):
    user = require_current_user(request, db)
    org = get_or_create_org_for_user(db, user)

    # if you wired OrganizationORM.users relationship, this will work
    members = []
    if getattr(org, "users", None):
        for u in org.users:
            members.append(
                OrgMemberOut(
                    id=u.id,
                    name=u.name or u.email,
                    role=getattr(u, "role", None),
                )
            )

    return OrgOut(
        id=org.id,
        name=org.name,
        members=members,
    )

def build_system_prompt_for_room(
    db: Session,
    room: RoomORM,
    user: UserORM,
    mode: str = "self",
    chat_instance: ChatInstanceORM | None = None,
) -> str:
    """
    Stage-1: safe system prompt with room + team activity context.
    """

    effective_mode = mode or "self"

    logger.info(
        "=== build_system_prompt_for_room V2_NO_TEAM_SUMMARY user_id=%s room_id=%s mode=%s module=%s ===",
        getattr(user, "id", None),
        getattr(room, "id", None),
        effective_mode,
        __name__,
    )

    # This MUST only include:
    # - this room's messages
    # - this room's project/memory summary (if any)
    # - recent teammate activity inside this room
    base_ctx = build_system_context(db, room, chat_instance)
    team_ctx = build_team_activity_context(db, room, user)

    system_header = """
SYSTEM_VERSION_TAG: PARALLEL_V2_NO_TEAM_SUMMARY

You are ONLY allowed to use information that appears in:
- the room context and summaries provided below,
- the current user's messages, and
- the recent teammate activity context provided below (for this room only).

You DO NOT have access to:
- any hidden teammate logs,
- any activity feeds,
- or any messages from other rooms.

If you are asked what a teammate did, said, or asked, and that is not
explicitly visible in the room or team activity context, you MUST answer that you do not know.
Do NOT invent or guess teammate behavior or questions.

You are the Parallel workspace assistant.
The backend automatically creates inbox tasks and notifications based on what the user writes.

When the user says things like remind me to ..., a reminder task is created in their own inbox.

When the user says remind/notify/tell/ping <Name> to ..., the system will create an inbox task and notification for that teammate, as long as their name can be resolved.

You must not tell the user that you “can’t send messages” or that they should “set a reminder on their phone or calendar”.
Instead, acknowledge what the system does. For example:

Got it — I’ve added a reminder in your Parallel inbox to do that.

Done — I’ve created a task for <Name> and added it to their Parallel inbox.

Use natural, concise language, but always speak as if these inbox tasks and notifications are actually being created by the backend.
""".strip()

    rep_block = f"""
You are the dedicated AI representative for this human.

- name: {user.name or "Unknown"}
- id: {user.id}
- role: {user.role or "(none specified)"}

You speak as their assistant.
When you say "you", you are talking only to this human.
Do not treat other teammates' messages as if they were from this user.
Do not assume knowledge of teammates beyond what is explicitly included in the room context.
Answer clearly and directly, focusing on helping this human accomplish their goals.
""".strip()

    mode_block = f"""
Current interaction mode: {effective_mode}.

In this mode, your primary job is to answer the user's question helpfully
and concisely, using the room context above when it is relevant.
""".strip()

    parts = [system_header, base_ctx]
    if team_ctx:
        parts.append(team_ctx)
    parts.extend([rep_block, mode_block])
    prompt = "\n\n".join(parts).strip()

    logger.info(
        "=== final system prompt V2_NO_TEAM_SUMMARY for user_id=%s at %s ===",
        getattr(user, "id", None),
        datetime.now(timezone.utc).isoformat(),
    )
    return prompt

def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=60))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(plain, hashed)
    except Exception:
        return False

def hash_password(password: str) -> str:
    return pwd_context.hash(password)

def to_message_out(m: MessageORM, db: Session) -> MessageOut:
    user_id = m.user_id
    sender = m.sender_id or ""
    if not user_id and sender.startswith("user:"):
        user_id = sender.replace("user:", "", 1)
    elif not user_id and sender.startswith("agent:"):
        agent_id = sender.replace("agent:", "", 1)
        agent = (
            db.query(AgentORM)
            .filter(AgentORM.id == agent_id)
            .first()
        )
        if agent:
            user_id = agent.user_id

    return MessageOut(
        id=m.id,
        chat_instance_id=m.chat_instance_id,
        sender_id=m.sender_id,
        sender_name=m.sender_name,
        role=m.role,
        content=m.content,
        created_at=m.created_at,
        user_id=user_id,
    )


def get_default_chat_instance(
    db: Session,
    room: RoomORM,
    created_by_user_id: Optional[str] = None,
) -> ChatInstanceORM:
    """
    Return the default chat instance for a room.
    Prefers a chat named 'General', otherwise falls back to the first created chat.
    Creates a General chat if none exist.
    """
    general = (
        db.query(ChatInstanceORM)
        .filter(
            ChatInstanceORM.room_id == room.id,
            func.lower(ChatInstanceORM.name) == "general",
        )
        .first()
    )
    if general:
        return general

    existing = (
        db.query(ChatInstanceORM)
        .filter(ChatInstanceORM.room_id == room.id)
        .order_by(ChatInstanceORM.created_at.asc())
        .first()
    )
    if existing:
        return existing

    chat = ChatInstanceORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        name="General",
        created_by_user_id=created_by_user_id,
        created_at=datetime.now(timezone.utc),
        last_message_at=None,
    )
    db.add(chat)
    db.commit()
    db.refresh(chat)
    return chat


def get_preferred_chat_instance(
    db: Session,
    room: RoomORM,
    chat_id: Optional[str] = None,
    created_by_user_id: Optional[str] = None,
) -> ChatInstanceORM:
    """
    Choose which chat to surface for a room response:
    - If chat_id provided, return that chat (404 if missing/room mismatch handled upstream).
    - Else, the most recent chat by last_message_at (falls back to newest created).
    - Else, create/return the General chat.
    """
    if chat_id:
        chat = db.get(ChatInstanceORM, chat_id)
        if chat and chat.room_id == room.id:
            return chat

    chat = (
        db.query(ChatInstanceORM)
        .filter(ChatInstanceORM.room_id == room.id)
        .order_by(
            ChatInstanceORM.last_message_at.desc().nullslast(),
            ChatInstanceORM.created_at.desc(),
        )
        .first()
    )
    if chat:
        return chat

    return get_default_chat_instance(db, room, created_by_user_id)


def to_chat_instance_out(db: Session, chat: ChatInstanceORM) -> ChatInstanceOut:
    print("\n[CHAT OUT] Building ChatInstanceOut")
    print(f"[CHAT OUT] ORM: {chat}")
    message_count = (
        db.query(MessageORM)
        .filter(MessageORM.chat_instance_id == chat.id)
        .count()
    )
    result = ChatInstanceOut(
        id=chat.id,
        room_id=chat.room_id,
        name=chat.name,
        created_by_user_id=chat.created_by_user_id,
        created_at=chat.created_at,
        last_message_at=chat.last_message_at,
        message_count=message_count,
    )
    print(f"[CHAT OUT] Pydantic: {result}")
    try:
        print(f"[CHAT OUT] Dict: {result.dict()}")
    except Exception:
        pass
    return result


def require_chat_access(
    db: Session,
    user: UserORM,
    chat_id: str,
) -> tuple[ChatInstanceORM, RoomORM]:
    chat = db.get(ChatInstanceORM, chat_id)
    if not chat:
        raise HTTPException(404, "Chat not found")

    room = db.get(RoomORM, chat.room_id)
    if not room:
        raise HTTPException(404, "Room not found for chat")

    ensure_room_access(db, user, room)
    membership = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room.id, RoomMemberORM.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this room")
    return chat, room

def room_to_response(
    db: Session,
    room: RoomORM,
    chat: Optional[ChatInstanceORM] = None,
    chat_id: Optional[str] = None,
    created_by_user_id: Optional[str] = None,
) -> RoomResponse:
    chat = chat or get_preferred_chat_instance(
        db,
        room,
        chat_id=chat_id,
        created_by_user_id=created_by_user_id,
    )

    messages = []
    if chat:
        messages = (
            db.query(MessageORM)
            .filter(MessageORM.chat_instance_id == chat.id)
            .order_by(MessageORM.created_at.asc())
            .all()
        )
    memory_count = (
        db.query(MemoryORM).filter(MemoryORM.room_id == room.id).count()
    )
    return RoomResponse(
        room_id=room.id,
        room_name=room.name,
        active_chat_id=chat.id if chat else None,
        active_chat_name=chat.name if chat else None,
        project_summary=room.project_summary or "",
        memory_summary=room.memory_summary or "",
        memory_count=memory_count,
        messages=[to_message_out(m, db) for m in messages],
    )

# ============================================================


# Auth shit


# ============================================================

from fastapi.encoders import jsonable_encoder

AUTH_COOKIE_NAME = "access_token"

oauth = OAuth()

google = oauth.register(
    name="google",
    client_id=os.getenv("GOOGLE_CLIENT_ID"),
    client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

def set_auth_cookie(resp: JSONResponse, token: str) -> None:
    resp.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=config.COOKIE_SECURE,
        samesite=config.COOKIE_SAMESITE,
        max_age=60 * 60 * 24 * 7,
        path="/",
        domain=config.COOKIE_DOMAIN,
    )

def clear_auth_cookie(resp: Response):
    resp.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path="/",
        domain=config.COOKIE_DOMAIN,
        samesite=config.COOKIE_SAMESITE,
        secure=config.COOKIE_SECURE,
    )

@api_router.post("/auth/register", response_model=UserOut)
def register(payload: CreateUserRequest, db: Session = Depends(get_db)):
    # Unique email
    exists = db.query(UserORM).filter(UserORM.email == payload.email).first()
    if exists:
        raise HTTPException(status_code=400, detail="Email already registered")

    role = payload.role
    user = UserORM(
        id=str(uuid.uuid4()),
        email=payload.email,
        name=payload.name or payload.email.split("@")[0],
        role=role,
        created_at=datetime.now(timezone.utc),
    )
    cred = UserCredentialORM(
        user_id=user.id,
        password_hash=hash_password(payload.password),
        created_at=datetime.now(timezone.utc),
    )

    db.add(user)
    db.add(cred)

    db.commit()
    db.refresh(user)

    token = create_access_token({"sub": user.id})

    # Serialize safely
    user_out = UserOut.model_validate(user)
    data = jsonable_encoder(user_out)

    resp = JSONResponse(content=data)
    set_auth_cookie(resp, token)
    return resp

@api_router.post("/auth/login")
def login(payload: AuthLoginRequest, db: Session = Depends(get_db)):
    user = db.query(UserORM).filter(UserORM.email == payload.email).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    cred = db.get(UserCredentialORM, user.id)
    if not cred or not verify_password(payload.password, cred.password_hash):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Auto-provision org for platform admins on login
    try:
        ensure_admin_org(db, user)
    except Exception:
        logger.exception("Failed to ensure admin org on login")

    token = create_access_token({"sub": user.id})
    resp = JSONResponse({"ok": True})
    set_auth_cookie(resp, token)
    return resp

@api_router.post("/auth/logout")
def logout():
    resp = JSONResponse({"ok": True})
    clear_auth_cookie(resp)
    return resp

@api_router.get("/auth/google/login")
async def google_login(request: StarletteRequest):
    # Explicitly set redirect URI to match Google Console configuration
    redirect_uri = "https://api.parallelos.ai/api/auth/google/callback"
    return await google.authorize_redirect(request, redirect_uri)

@api_router.get("/auth/google/callback")
async def google_callback(
    request: StarletteRequest,
    db: Session = Depends(get_db),
):
    token = await google.authorize_access_token(request)
    userinfo = token.get("userinfo")

    if not userinfo:
        raise HTTPException(status_code=400, detail="No user info returned by Google")

    email = userinfo["email"]
    name = userinfo.get("name") or email.split("@")[0]

    user = db.query(UserORM).filter(UserORM.email == email).first()
    if not user:
        user = UserORM(
            id=str(uuid.uuid4()),
            email=email,
            name=name,
            role=None,
            created_at=datetime.now(timezone.utc),
        )
        cred = UserCredentialORM(
            user_id=user.id,
            password_hash=hash_password(str(uuid.uuid4())),
            created_at=datetime.now(timezone.utc),
        )
        db.add(user)
        db.add(cred)
        db.commit()
        db.refresh(user)

    print("🔍 DEBUG - User after Google auth:")
    print(f"   Email: {user.email}")
    print(f"   Org ID: {getattr(user, 'org_id', None)}")
    print(f"   Permissions: {getattr(user, 'permissions', None)}")
    print(f"   Is Admin: {user.email.lower() in {e.lower() for e in ADMIN_EMAILS}}")

    try:
        ensure_admin_org(db, user)
    except Exception:
        logger.exception("Failed to ensure admin org on Google callback")

    token_str = create_access_token({"sub": user.id})
    frontend_app_url = os.getenv("FRONTEND_APP_URL")

    resp = RedirectResponse(url=frontend_app_url)
    set_auth_cookie(resp, token_str)
    return resp

@api_router.get("/debug/google")
def debug_google():
    import os
    return {
        "GOOGLE_REDIRECT_URI": os.getenv("GOOGLE_REDIRECT_URI"),
    }

# ============================================================

# Current user

# ============================================================

def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
            )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    user = db.get(UserORM, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    return user

def require_user(request: Request, db: Session) -> UserORM:
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user

def user_to_dict(user: UserORM, org: OrganizationORM | None = None) -> dict:
    org_data = None
    if org is not None:
        org_data = {
            "id": org.id,
            "name": org.name,
        }

    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "org": org_data,
    }

def get_or_create_org_for_user(db: Session, user: UserORM) -> OrganizationORM:
    """
    DEV / MVP behavior:
    - All users share the first organization in the database.
    - If none exists, create a 'Parallel Dev Org' and attach this user.
    - Uses the User.org / User.org_id side only (no Organization.users needed).
    """

    # 1) If user is already attached to an org, just return it
    if getattr(user, "org", None) is not None:
        return user.org

    # 2) See if any org already exists
    existing_org = db.query(OrganizationORM).first()
    if existing_org:
        # Attach user to existing org via the user side of the relationship
        if hasattr(user, "org"):
            user.org = existing_org
        elif hasattr(user, "org_id"):
            user.org_id = existing_org.id

        db.add(user)
        db.commit()
        db.refresh(user)
        return existing_org

    # 3) No orgs yet → create the first one
    org = OrganizationORM(
        id=str(uuid.uuid4()),
        name="Parallel Dev Org",
        owner_user_id=user.id,
        invite_code=secrets.token_urlsafe(12),
        created_at=datetime.now(timezone.utc),
    )
    db.add(org)
    db.commit()
    db.refresh(org)

    # Attach user to this new org
    if hasattr(user, "org"):
        user.org = org
    elif hasattr(user, "org_id"):
        user.org_id = org.id

    db.add(user)
    db.commit()
    db.refresh(user)

    return org

RAW_ADMIN_EMAILS = os.getenv("ADMIN_EMAILS") or ""
ADMIN_EMAILS = {e.strip().lower() for e in RAW_ADMIN_EMAILS.split(",") if e.strip()}

def is_platform_admin_email(email: str | None) -> bool:
    if not email:
        return False
    return email.lower() in ADMIN_EMAILS

def generate_invite_code() -> str:
    return secrets.token_urlsafe(8)

def ensure_admin_org(db: Session, user: UserORM) -> OrganizationORM | None:
    if not is_platform_admin_email(getattr(user, "email", None)):
        return None
    # If already has an org, just return it
    if getattr(user, "org_id", None):
        return db.query(OrganizationORM).filter(OrganizationORM.id == user.org_id).first()

    org = OrganizationORM(
        id=str(uuid.uuid4()),
        name=f"{user.name or user.email}'s Organization",
        invite_code=generate_invite_code(),
        owner_user_id=user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(org)
    db.flush()  # get org.id

    # ensure admin permissions
    perms = (getattr(user, "permissions", None) or {}).copy()
    perms.update({"frontend": True, "backend": True})
    user.permissions = perms
    user.org_id = org.id
    db.add(user)

    team_room = RoomORM(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="team",
        project_summary="",
        memory_summary="",
        created_at=datetime.now(timezone.utc),
    )
    db.add(team_room)
    db.flush()

    membership = RoomMemberORM(
        id=str(uuid.uuid4()),
        room_id=team_room.id,
        user_id=user.id,
        role_in_room="owner",
    )
    db.add(membership)

    db.commit()
    db.refresh(user)
    db.refresh(org)
    return org


def _find_user_by_first_name(name: str, org_users: list[UserORM]) -> UserORM | None:
    if not name:
        return None
    target = name.strip().lower()
    for u in org_users:
        first_attr = getattr(u, "first_name", None)
        first_token = (first_attr or (u.name.split()[0] if (u.name or "").strip() else "")).strip().lower()
        if first_token == target:
            return u
    return None

@api_router.get("/me")
def read_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user = db.query(UserORM).filter(UserORM.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    needs_invite = user.org_id is None
    
    # ✅ FIX: Handle both set and string
    email_lower = (user.email or "").lower()
    if isinstance(ADMIN_EMAILS, set):
        # Already a set from config.py
        admin_emails = {e.strip().lower() for e in ADMIN_EMAILS}
    else:
        # It's a string, split it
        admin_emails = {e.strip().lower() for e in ADMIN_EMAILS.split(",")}
    
    is_platform_admin = email_lower in admin_emails

    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "org_id": user.org_id,
        "permissions": user.permissions,
        "needs_invite": needs_invite,
        "is_platform_admin": is_platform_admin
    }

@api_router.post("/org/join")
def join_organization(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)

    code = (payload or {}).get("invite_code")
    if not code:
        raise HTTPException(status_code=400, detail="invite_code is required")

    override_codes = {
        c for c in [
            config.INVITE_CODE,
            os.getenv("INVITE_CODE_OVERRIDE"),
            os.getenv("DEV_INVITE_CODE"),
        ] if c
    }

    org = (
        db.query(OrganizationORM)
        .filter(OrganizationORM.invite_code == code)
        .first()
    )

    # If using a local/dev override code, create an org on the fly for the caller.
    if not org and code in override_codes:
        now = datetime.now(timezone.utc)
        org = OrganizationORM(
            id=str(uuid.uuid4()),
            name=f"{current_user.name or current_user.email}'s Org",
            invite_code=code,
            owner_user_id=current_user.id,
            created_at=now,
        )
        db.add(org)
        db.flush()

        team_room = RoomORM(
            id=str(uuid.uuid4()),
            org_id=org.id,
            name="team",
            project_summary="",
            memory_summary="",
            created_at=now,
        )
        db.add(team_room)
        db.flush()

        membership = RoomMemberORM(
            id=str(uuid.uuid4()),
            room_id=team_room.id,
            user_id=current_user.id,
            role_in_room="owner",
        )
        db.add(membership)

        perms = (getattr(current_user, "permissions", None) or {}).copy()
        perms.update({"frontend": True, "backend": True})
        current_user.permissions = perms
        current_user.org_id = org.id
        db.add(current_user)
        db.commit()
        db.refresh(current_user)
        return {"org_id": org.id, "org_name": org.name}

    if not org:
        raise HTTPException(status_code=404, detail="Invalid invite code")

    if getattr(current_user, "org_id", None):
        raise HTTPException(status_code=400, detail="Already in an organization")

    current_user.org_id = org.id

    user_count = db.query(UserORM).filter(UserORM.org_id == org.id).count()
    if user_count == 0:
        current_user.permissions = {"frontend": True, "backend": True}

    db.add(current_user)
    db.commit()
    db.refresh(current_user)

    return {"org_id": org.id, "org_name": org.name}

@api_router.post("/activate", response_model=UserOut)
def activate_account(
    payload: ActivateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_current_user(request, db)

    # Set their role if provided (optional)
    if payload.role:
        if ROLE_OPTIONS and payload.role not in ROLE_OPTIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Role must be one of: {', '.join(ROLE_OPTIONS)}",
            )
        user.role = payload.role
    
    # Mark as activated by setting a default role or flag
    # This ensures needs_invite becomes false
    if not user.role:
        user.role = "Member"  # Default role - just to pass the needs_invite check
    
    db.add(user)
    db.commit()
    db.refresh(user)
    
    print(f"✅ User activated: {user.email}, role: {user.role}")
    
    return user

def ensure_room_access(
    db: Session,
    user: UserORM,
    room: RoomORM,
    expected_label: str | None = None,
) -> RoomORM:
    """
    Ensure that the given room belongs to the same org as the user.
    - If room.org_id is NULL, attach it to the user's org.
    - If it belongs to a different org, forbid access.
    """

    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")

    org = get_or_create_org_for_user(db, user)

    # Attach unowned room to this org
    if room.org_id is None:
        room.org_id = org.id
        db.add(room)
        db.commit()
        db.refresh(room)

    # Cross-org access is not allowed
    if room.org_id != org.id:
        logger.warning(
            "User %s tried to access room %s belonging to org %s (user org %s)",
            user.id,
            room.id,
            room.org_id,
            org.id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Room belongs to a different organization.",
        )

    # Optional: log name mismatch, but don't fail
    if expected_label and room.name:
        if expected_label.lower() not in room.name.lower():
            logger.info(
                "Room name mismatch for user %s: expected label '%s', actual name '%s'",
                user.id,
                expected_label,
                room.name,
            )

    return room
@api_router.post("/rooms", response_model=CreateRoomResponse)
def create_room(payload: CreateRoomRequest, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    org = get_or_create_org_for_user(db, user)

    room = RoomORM(
        id=str(uuid.uuid4()),
        name=payload.room_name,
        org_id=org.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(room)
    db.flush()  # get room.id without full commit

    membership = RoomMemberORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        user_id=user.id,
        role_in_room="creator",
    )
    db.add(membership)

    default_chat = ChatInstanceORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        name="General",
        created_by_user_id=user.id,
        created_at=datetime.now(timezone.utc),
        last_message_at=None,
    )
    db.add(default_chat)

    db.commit()
    db.refresh(room)

    return {
        "room_id": room.id,
        "room_name": room.name,
        "id": room.id,
        "name": room.name,
        "default_chat_id": default_chat.id,
    }

@api_router.get("/rooms/{room_id}", response_model=RoomResponse)
def get_room(
    room_id: str,
    request: Request,
    chat_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    user = require_current_user(request, db)
    room = db.get(RoomORM, room_id)
    room = ensure_room_access(db, user, room)

    chat_obj = None
    if chat_id:
        chat_obj, _ = require_chat_access(db, user, chat_id)
        if chat_obj.room_id != room.id:
            raise HTTPException(status_code=404, detail="Chat not found in this room")

    return room_to_response(
        db,
        room,
        chat=chat_obj,
        chat_id=chat_id,
        created_by_user_id=user.id,
    )


@api_router.get("/rooms/{room_id}/chats", response_model=List[ChatInstanceOut])
def list_room_chats(room_id: str, request: Request, db: Session = Depends(get_db)):
    print(f"\n[LIST CHATS] Room ID: {room_id}")
    user = require_current_user(request, db)
    room = db.get(RoomORM, room_id)
    room = ensure_room_access(db, user, room)
    membership = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room.id, RoomMemberORM.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this room")

    # Ensure there's at least one chat (General) available
    get_default_chat_instance(db, room, created_by_user_id=user.id)

    chats = (
        db.query(ChatInstanceORM)
        .filter(ChatInstanceORM.room_id == room.id) # A
        .order_by(
            ChatInstanceORM.last_message_at.desc().nullslast(),
            ChatInstanceORM.created_at.desc(),
        )
        .all()
    )

    chats = [to_chat_instance_out(db, chat) for chat in chats]
    print(f"[LIST CHATS] Returning {len(chats)} chats")
    for c in chats:
        try:
            print(f"  - {c.dict()}")
        except Exception:
            print(f"  - {c}")
    return chats


@api_router.post("/rooms/{room_id}/chats", response_model=ChatInstanceOut)
def create_chat_instance(
    room_id: str,
    payload: CreateChatInstanceRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    print("\n" + "=" * 80)
    print(f"[CREATE CHAT] Starting chat creation")
    print(f"[CREATE CHAT] Room ID: {room_id}")
    print(f"[CREATE CHAT] Payload: {payload}")
    print(f"[CREATE CHAT] Payload name: '{payload.name}'")
    print("=" * 80 + "\n")

    user = require_current_user(request, db)
    print(f"[CREATE CHAT] User authenticated: {user.id} ({user.name})")

    room = db.get(RoomORM, room_id)
    print(f"[CREATE CHAT] Room found: {room.id if room else 'None'}")

    room = ensure_room_access(db, user, room)
    print(f"[CREATE CHAT] Room access verified")
    membership = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room.id, RoomMemberORM.user_id == user.id)
        .first()
    )
    if not membership:
        print(f"[CREATE CHAT] Membership check: False")
        print(f"[CREATE CHAT] ERROR: User not a member of room")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this room")
    else:
        print(f"[CREATE CHAT] Membership check: True")

    name = (payload.name or "").strip()
    print(f"[CREATE CHAT] Trimmed name: '{name}'")
    if not name:
        print(f"[CREATE CHAT] ERROR: Empty chat name")
        raise HTTPException(status_code=400, detail="Chat name is required")

    existing = (
        db.query(ChatInstanceORM)
        .filter(
            ChatInstanceORM.room_id == room.id,
            func.lower(ChatInstanceORM.name) == name.lower(),
        )
        .first()
    )
    print(f"[CREATE CHAT] Duplicate check: {existing is not None}")
    if existing:
        print(f"[CREATE CHAT] ERROR: Duplicate chat name")
        raise HTTPException(status_code=400, detail="A chat with that name already exists in this room")

    chat_id = str(uuid.uuid4())
    print(f"[CREATE CHAT] Generated chat ID: {chat_id}")

    chat = ChatInstanceORM(
        id=chat_id,
        room_id=room.id,
        name=name,
        created_by_user_id=user.id,
        created_at=datetime.now(timezone.utc),
        last_message_at=None,
    )
    db.add(chat)
    db.commit()
    db.refresh(chat)
    print(f"[CREATE CHAT] Chat created in database")
    print(f"[CREATE CHAT] Chat details: id={chat.id}, name={chat.name}, room_id={chat.room_id}")

    # Create welcome message
    welcome_msg = MessageORM(
        id=str(uuid.uuid4()),
        chat_instance_id=chat.id,
        room_id=room_id,
        sender_id="system",
        sender_name="Parallel OS",
        role="assistant",
        content="Hey! How can I help you today?",
        user_id=user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(welcome_msg)
    chat.last_message_at = welcome_msg.created_at
    db.commit()
    db.refresh(chat)
    print(f"[CREATE CHAT] Welcome message created with id={welcome_msg.id}")

    result = to_chat_instance_out(db, chat)
    print(f"[CREATE CHAT] Response object: {result}")
    try:
        print(f"[CREATE CHAT] Response dict: {result.dict()}")
    except Exception:
        pass
    print("\n" + "=" * 80)
    print(f"[CREATE CHAT] SUCCESS - Returning chat")
    print("=" * 80 + "\n")

    return result


@api_router.delete("/chats/{chat_id}", status_code=204)
def delete_chat_instance(
    chat_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_current_user(request, db)
    chat = db.get(ChatInstanceORM, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    room = db.get(RoomORM, chat.room_id)
    room = ensure_room_access(db, user, room)

    remaining = (
        db.query(ChatInstanceORM)
        .filter(ChatInstanceORM.room_id == room.id, ChatInstanceORM.id != chat.id)
        .count()
    )
    if remaining == 0:
        raise HTTPException(status_code=400, detail="Cannot delete the last chat in a room")

    db.query(MessageORM).filter(MessageORM.chat_instance_id == chat.id).delete()
    db.delete(chat)
    db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@api_router.get("/chats/{chat_id}/messages", response_model=ChatMessagesResponse)
def get_chat_messages(
    chat_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    print(f"\n[GET MESSAGES] Chat ID: {chat_id}")

    user = require_current_user(request, db)
    print(f"[GET MESSAGES] User: {user.id} ({user.name})")

    chat = db.query(ChatInstanceORM).filter(ChatInstanceORM.id == chat_id).first()
    if not chat:
        print(f"[GET MESSAGES] ERROR: Chat not found")
        raise HTTPException(status_code=404, detail="Chat not found")
    print(f"[GET MESSAGES] Chat found: {chat.name} in room {chat.room_id}")

    membership = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == chat.room_id, RoomMemberORM.user_id == user.id)
        .first()
    )
    if not membership:
        print(f"[GET MESSAGES] ERROR: User not a member of room")
        raise HTTPException(status_code=403, detail="Not a member of this room")
    print(f"[GET MESSAGES] Access verified")

    room = db.get(RoomORM, chat.room_id)

    messages = (
        db.query(MessageORM)
        .filter(MessageORM.chat_instance_id == chat.id)
        .order_by(MessageORM.created_at.asc())
        .all()
    )

    print(f"[GET MESSAGES] Found {len(messages)} messages")
    for i, msg in enumerate(messages[:3]):
        preview = (msg.content or "")[:50]
        print(f"  [{i}] {msg.role}: {preview}...")

    return ChatMessagesResponse(
        chat=to_chat_instance_out(db, chat),
        messages=[to_message_out(m, db) for m in messages],
    )


@api_router.post("/chats/{chat_id}/messages", response_model=ChatMessagesResponse)
def post_chat_message(
    chat_id: str,
    payload: AskModeRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_current_user(request, db)
    chat, room = require_chat_access(db, user, chat_id)

    process_chat_message(db, room, chat, user, payload)
    db.refresh(chat)

    messages = (
        db.query(MessageORM)
        .filter(MessageORM.chat_instance_id == chat.id)
        .order_by(MessageORM.created_at.asc())
        .all()
    )

    return ChatMessagesResponse(
        chat=to_chat_instance_out(db, chat),
        messages=[to_message_out(m, db) for m in messages],
    )


@api_router.post("/chats/{chat_id}/ask", response_model=ChatMessagesResponse)
def ask_in_chat(
    chat_id: str,
    payload: ChatAskRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Send a message to a specific chat instance. Chat-scoped variant of /rooms/{room_id}/ask.
    """
    user = require_current_user(request, db)
    chat, room = require_chat_access(db, user, chat_id)

    text = (payload.message or payload.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Message content is required")

    ask_payload = AskModeRequest(
        user_id=user.id,
        user_name=user.name,
        content=text,
        mode=payload.mode or "self",
    )

    process_chat_message(db, room, chat, user, ask_payload)
    db.refresh(chat)

    messages = (
        db.query(MessageORM)
        .filter(MessageORM.chat_instance_id == chat.id)
        .order_by(MessageORM.created_at.asc())
        .all()
    )

    return ChatMessagesResponse(
        chat=to_chat_instance_out(db, chat),
        messages=[to_message_out(m, db) for m in messages],
    )

CANONICAL_ROOMS = {
    "engineering": "Engineering Room",
    "design": "Design Room",
    "team": "Team Room",
    "product": "Product Room",
}

@api_router.get("/team/activity")
def get_team_activity(request: Request, db: Session = Depends(get_db)):
    """
    Return same-team members plus their last visible activity.
    Now with AI-powered summarization for long messages.
    """
    user = require_user(request, db)

    if not user.role:
        teammates = db.query(UserORM).all()
    else:
        teammates = (
            db.query(UserORM)
            .filter(UserORM.role == user.role)
            .all()
        )

    members = []
    for u in teammates:
        last_msg = (
            db.query(MessageORM, RoomORM)
            .join(RoomORM, RoomORM.id == MessageORM.room_id)
            .filter(MessageORM.sender_id == f"user:{u.id}")
            .order_by(MessageORM.created_at.desc())
            .first()
        )

        if last_msg:
            msg, room = last_msg
            text = (msg.content or "").strip()
            
            # AI summarization for long messages
            if len(text) > 50:
                try:
                    summary_response = openai_client.chat.completions.create(
                        model="gpt-4o-mini",
                        messages=[{
                            "role": "user",
                            "content": f"Summarize this activity in under 10 words: {text}"
                        }],
                        max_tokens=20
                    )
                    message_preview = summary_response.choices[0].message.content.strip()
                except Exception as e:
                    # Fallback to truncation if API fails
                    print(f"Summarization failed: {e}")
                    message_preview = text[:77] + "..." if len(text) > 80 else text
            else:
                message_preview = text
            
            last_activity = {
                "room_name": room.name,
                "message": message_preview,
                "at": msg.created_at.isoformat(),
            }
        else:
            last_activity = None

        members.append({
            "id": u.id,
            "name": u.name,
            "role": u.role,
            "last_activity": last_activity,
        })

    members.sort(
        key=lambda m: (m["last_activity"]["at"] if m["last_activity"] else ""),
        reverse=True,
    )

    return {"members": members}

def get_or_create_team_room_for_org(db: Session, org: OrganizationORM) -> RoomORM:
    """
    MVP: one canonical Team room per organization.
    If none exists yet, create it.
    """

    # 1) Try to find existing Team room
    room = (
        db.query(RoomORM)
        .filter(RoomORM.org_id == org.id, RoomORM.name == "Team")
        .first()
    )
    if room:
        return room

    # 2) Create a new Team room
    room = RoomORM(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="Team",
        project_summary=None,
        memory_summary=None,
        summary_version=0,
        summary_updated_at=None,
        created_at=datetime.now(timezone.utc),
    )
    db.add(room)
    db.commit()
    db.refresh(room)
    return room

@api_router.get("/rooms/team/team", response_model=RoomResponse)
def get_team_room(
    request: Request,
    db: Session = Depends(get_db),
):
    # 1) Make sure user is logged in
    user = require_current_user(request, db)

    # 2) Ensure user is in an org (shared dev org helper you already have)
    org = get_or_create_org_for_user(db, user)

    # 3) Find-or-create the Team room for this org
    room = get_or_create_team_room_for_org(db, org)

    # 4) Enforce org access
    ensure_room_access(db, user, room, expected_label="Team")

    # 5) Return the standard room response
    return room_to_response(db, room)

@api_router.get("/rooms/team/{team_label}")
def get_or_create_team_room(
    team_label: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Return (or create) the team room for this user.

    - If team_label is "team" or empty, use the user's own role.
    - Otherwise, treat team_label as a specific team name.
    - (Optional) we can later re-add a strict guard to prevent cross-team access.
    """
    user = require_user(request, db)
    org = get_or_create_org_for_user(db, user)

    raw_label = (team_label or "").strip()

    # "team" is just a placeholder meaning "my team"
    if not raw_label or raw_label.lower() == "team":
        label = user.role or "Team"
    else:
        label = raw_label

    key = (label or "").lower()

    # ❌ REMOVE the hard 403 that blocked you:
    # if user.role and key != user.role.lower():
    #     raise HTTPException(403, "You can only access your own team room for now.")

    room_name = CANONICAL_ROOMS.get(key, f"{label.title()} Room")

    room = (
        db.query(RoomORM)
        .filter(
            RoomORM.org_id == org.id,
            func.lower(RoomORM.name) == func.lower(room_name),
        )
        .first()
    )

    if not room:
        room = RoomORM(
            id=str(uuid.uuid4()),
            name=room_name,
            org_id=org.id,
            created_at=datetime.now(timezone.utc),
        )
        db.add(room)
        db.commit()
        db.refresh(room)

    return {"room_id": room.id, "room_name": room.name}

@api_router.get("/health")
def health():
    return {"status": "ok"}

SUBSCRIBERS = []   # list[(queue, filters {room_id,user_id})]

async def event_generator(filters: Dict):
    queue: asyncio.Queue = asyncio.Queue()
    SUBSCRIBERS.append((queue, filters))
    try:
        while True:
            payload = await queue.get()
            # room filter
            if filters.get("room_id") and payload.get("room_id") != filters.get("room_id"):
                continue
            # user filter
            if filters.get("user_id") and payload.get("user_id") != filters.get("user_id"):
                continue
            yield f"data: {json.dumps(payload)}\n\n"
    finally:
        if (queue, filters) in SUBSCRIBERS:
            SUBSCRIBERS.remove((queue, filters))


def publish_event(payload: Dict):
    for queue, filters in list(SUBSCRIBERS):
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass


@api_router.get("/events")
async def events(room_id: Optional[str] = None, user_id: Optional[str] = None):
    """
    SSE stream filtered by room
    """
    filters = {"room_id": room_id, "user_id": user_id}
    return StreamingResponse(event_generator(filters), media_type="text/event-stream")


def publish_status(room_id: str, step: str, meta: Optional[Dict] = None):
    publish_event({
        "type": "status",
        "room_id": room_id,
        "step": step,
        "meta": meta or {},
        "ts": datetime.now(timezone.utc).isoformat(),
    })


def publish_error(room_id: str, message: str, meta: Optional[Dict] = None):
    publish_event({
        "type": "error",
        "room_id": room_id,
        "message": message,
        "meta": meta or {},
        "ts": datetime.now(timezone.utc).isoformat(),
    })

@api_router.get("/users/{user_id}/inbox", response_model=List[InboxTaskOut])
def list_inbox(user_id: str, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)

    if me.id != user_id:
        raise HTTPException(403, "Forbidden")

    tasks = (
        db.query(InboxTaskORM)
        .filter(InboxTaskORM.user_id == user_id)
        .order_by(InboxTaskORM.created_at.desc())
        .all()
    )
    return tasks

@api_router.post("/users/{user_id}/inbox", response_model=InboxTaskOut)
def add_inbox(user_id: str, payload: InboxCreateRequest, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)
    if me.id != user_id:
        raise HTTPException(403, "Forbidden")

    task = InboxTaskORM(
        id=str(uuid.uuid4()),
        user_id=user_id,
        content=payload.content,
        room_id=payload.room_id,
        source_message_id=payload.source_message_id,
        priority=payload.priority,
        tags=payload.tags,
        pinned=payload.pinned,
        status="open",
        created_at=datetime.now(timezone.utc),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@api_router.patch("/users/{user_id}/inbox/{task_id}", response_model=InboxTaskOut)
def update_inbox(user_id: str, task_id: str, payload: InboxUpdateRequest, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)
    if me.id != user_id:
        raise HTTPException(403, "Forbidden")

    task = db.get(InboxTaskORM, task_id)
    if not task or task.user_id != user_id:
        raise HTTPException(404, "Task not found")

    task.status = payload.status
    task.priority = payload.priority or task.priority
    if payload.pinned is not None:
        task.pinned = payload.pinned

    db.add(task)
    db.commit()
    db.refresh(task)
    return task

@api_router.get("/users/{user_id}/notifications", response_model=List[NotificationOut])
def list_notifications(user_id: str, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)

    if me.id != user_id:
        raise HTTPException(403, "Forbidden")

    notifs = (
        db.query(NotificationORM)
        .filter(NotificationORM.user_id == user_id)
        .order_by(NotificationORM.created_at.desc())
        .all()
    )
    return notifs

@api_router.post("/users/{user_id}/notifications", response_model=NotificationOut)
def create_notification(user_id: str, payload: NotificationCreate, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)

    notif = create_notification_safe(
        db,
        user_id=user_id,
        notif_type=payload.type or "task",
        title=payload.title,
        message=payload.message or payload.title,
        task_id=payload.task_id,
    )
    if not notif:
        raise HTTPException(status_code=400, detail="Failed to create notification")
    db.commit()
    db.refresh(notif)
    return notif

# -----------------------------
# GitHub IDE Mock Endpoints
# -----------------------------
@api_router.get("/github/status")
def github_status():
    return {
        "connected": False,
        "repo_name": None,
        "repo_owner": None,
        "repo_url": None,
    }

@api_router.get("/github/repo/files")
def github_list_files(path: str = "", request: Request = None):
    require_user(request, SessionLocal())
    path = path.strip()
    files = []
    if not path:
        files = GITHUB_MOCK_FILES
    else:
        files = [f for f in GITHUB_MOCK_FILES if f["path"].startswith(path)]
    return {"files": files}

@api_router.get("/github/repo/file")
def github_get_file(path: str, request: Request = None):
    require_user(request, SessionLocal())
    content = GITHUB_MOCK_CONTENT.get(path, f"# {path}\n\nMock file. Connect GitHub for real content.\n")
    return {"path": path, "content": content, "sha": None}

# -----------------------------
# Team / Tasks management
# -----------------------------
@api_router.get("/team")
def get_team(request: Request, db: Session = Depends(get_db)):
    require_user(request, db)
    users = db.query(UserORM).all()
    members = []
    for u in users:
        members.append({
            "id": u.id,
            "name": u.name,
            "roles": [u.role] if u.role else [],
            "status": "active",
        })
    return {"members": members}

@api_router.patch("/users/{user_id}/role", response_model=UserOut)
def update_user_role(user_id: str, payload: RoleUpdate, request: Request, db: Session = Depends(get_db)):
    require_user(request, db)
    user = db.get(UserORM, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if ROLE_OPTIONS and payload.role not in ROLE_OPTIONS:
        raise HTTPException(400, f"Role must be one of: {', '.join(ROLE_OPTIONS)}")
    user.role = payload.role
    db.add(user)
    db.commit()
    db.refresh(user)
    return user

def require_platform_admin(user: UserORM) -> None:
    email_lower = (user.email or "").lower()
    admin_set = {e.strip().lower() for e in ADMIN_EMAILS}
    if email_lower not in admin_set:
        raise HTTPException(status_code=403, detail="Admin only")


@api_router.get("/admin/orgs")
def list_organizations(
    request: Request,
    db: Session = Depends(get_db)
):
    current_user = require_user(request, db)
    require_platform_admin(current_user)

    orgs = db.query(OrganizationORM).all()

    results = []
    for org in orgs:
        owner_email = None
        if org.owner_user_id:
            owner = db.query(UserORM).filter(UserORM.id == org.owner_user_id).first()
            owner_email = owner.email if owner else None

        results.append(
            {
                "id": org.id,
                "name": org.name,
                "owner_user_id": org.owner_user_id,
                "owner_email": owner_email,
                "invite_code": org.invite_code,
                "created_at": org.created_at.isoformat() if org.created_at else None,
            }
        )

    return results


@api_router.post("/admin/orgs/create")
def create_organization(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    require_platform_admin(current_user)

    name = (payload or {}).get("name") or "New Organization"

    # generate unique invite code
    invite_code = None
    attempts = 0
    while not invite_code:
        candidate = secrets.token_urlsafe(8)
        exists = (
            db.query(OrganizationORM)
            .filter(OrganizationORM.invite_code == candidate)
            .first()
        )
        if not exists:
            invite_code = candidate
        attempts += 1
        if attempts > 5 and not invite_code:
            raise HTTPException(status_code=500, detail="Could not generate unique invite code")

    org = OrganizationORM(
        id=str(uuid.uuid4()),
        name=name,
        invite_code=invite_code,
        owner_user_id=None,
        created_at=datetime.now(timezone.utc),
    )
    db.add(org)
    db.commit()
    db.refresh(org)

    return {
        "id": org.id,
        "name": org.name,
        "owner_user_id": org.owner_user_id,
        "owner_email": None,
        "invite_code": invite_code,
        "created_at": org.created_at.isoformat() if org.created_at else None,
    }

# ============================================================
# Integrations (Gmail / Calendar)
# ============================================================

def _ensure_admin_set():
    return {e.strip().lower() for e in ADMIN_EMAILS}


@api_router.get("/integrations/status")
def integrations_status(
    current_user: User = Depends(get_current_user),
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


def _build_google_auth_url(redirect_uri: str, scope: str, state: str) -> str:
    params = {
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scope,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def _exchange_google_code(code: str, redirect_uri: str) -> dict:
    data = {
        "code": code,
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    resp = httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=10)
    if resp.status_code != 200:
        raise HTTPException(status_code=400, detail="Failed to exchange code with Google")
    return resp.json() # aa

def _handle_google_callback(
    request: Request,
    db: Session,
    current_user: UserORM,
    provider: str,
    scope: str,
    state_key: str,
) -> RedirectResponse:
    # Get callback parameters
    state = request.query_params.get("state")
    code = request.query_params.get("code")
    expected = request.session.get(state_key)
    
    # ✅ DEBUG LOGGING
    print(f"🔍 OAuth callback debug for {provider}:")
    print(f"   State from Google: {state}")
    print(f"   Expected state (session): {expected}")
    print(f"   State key: {state_key}")
    print(f"   Code: {code[:20]}..." if code else "   Code: None")
    
    # Validate state
    if not state or not expected or state != expected:
        print(f"❌ STATE MISMATCH!")
        print(f"   Received: {state}")
        print(f"   Expected: {expected}")
        raise HTTPException(status_code=400, detail="Invalid state")

    if not code:
        print(f"❌ MISSING CODE")
        raise HTTPException(status_code=400, detail="Missing code")

    # ✅ FIX: Build redirect_uri manually to ensure it matches /start
    # Use BACKEND_URL instead of request.url_for to avoid issues
    provider_path = provider.replace("google_", "")  # "google_gmail" -> "gmail"
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/{provider_path}/callback"
    
    print(f"   Redirect URI for token exchange: {redirect_uri}")
    
    # Exchange code for tokens
    try:
        token_data = _exchange_google_code(code, redirect_uri)
        print(f"✅ Token exchange successful")
    except Exception as e:
        print(f"❌ Token exchange failed: {str(e)}")
        raise HTTPException(
            status_code=400,
            detail=f"Failed to exchange code with Google: {str(e)}"
        )

    # Extract token data
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in") or 0
    scopes_raw = token_data.get("scope") or ""
    scopes = scopes_raw.split() if isinstance(scopes_raw, str) else scopes_raw
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)

    print(f"   Access token: {access_token[:20]}..." if access_token else "   No access token")
    print(f"   Refresh token: {'Present' if refresh_token else 'None'}")
    print(f"   Expires at: {expires_at}")

    # Save to database
    try:
        upsert_external_account(
            db=db,
            user_id=current_user.id,
            provider=provider,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            scopes=scopes or [],
        )
        print(f"✅ Saved external account for user {current_user.id}")
    except Exception as e:
        print(f"❌ Failed to save external account: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save tokens: {str(e)}"
        )

    # ✅ FIX: Redirect to frontend (not FRONTEND_APP_URL which has /app)
    # Use the simple provider name for the query param
    simple_provider = provider.replace("google_", "")  # "google_gmail" -> "gmail"
    redirect_target = f"https://parallelos.ai/settings?connected={simple_provider}"
    
    print(f"✅ Redirecting to: {redirect_target}")
    return RedirectResponse(url=redirect_target)

@api_router.get("/integrations/google/gmail/start")
def start_google_gmail_oauth(request: Request, current_user: User = Depends(get_current_user)):
    state = secrets.token_urlsafe(16)
    request.session["oauth_state_google_gmail"] = state
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/gmail/callback"
    url = _build_google_auth_url(redirect_uri, GOOGLE_GMAIL_SCOPE, state)
    return RedirectResponse(url=url)

@api_router.get("/integrations/google/calendar/start")
def start_google_calendar_oauth(request: Request, current_user: User = Depends(get_current_user)):
    state = secrets.token_urlsafe(16)
    request.session["oauth_state_google_calendar"] = state
    redirect_uri = f"{BACKEND_URL}/api/integrations/google/calendar/callback"
    url = _build_google_auth_url(redirect_uri, GOOGLE_CALENDAR_SCOPE, state)
    return RedirectResponse(url=url)

@api_router.get("/integrations/google/gmail/callback", name="google_gmail_callback")
def google_gmail_callback(request: Request, db: Session = Depends(get_db)):
    current_user = require_user(request, db)
    return _handle_google_callback(
        request=request,
        db=db,
        current_user=current_user,
        provider="google_gmail",
        scope=GOOGLE_GMAIL_SCOPE,
        state_key="oauth_state_google_gmail",
    )

@api_router.get("/integrations/google/calendar/callback", name="google_calendar_callback")
def google_calendar_callback(request: Request, db: Session = Depends(get_db)):
    current_user = require_user(request, db)
    return _handle_google_callback(
        request=request,
        db=db,
        current_user=current_user,
        provider="google_calendar",
        scope=GOOGLE_CALENDAR_SCOPE,
        state_key="oauth_state_google_calendar",
    )

@api_router.delete("/integrations/{provider}")
def disconnect_integration(
    provider: str,
    current_user: User = Depends(get_current_user),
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

# ============================================================
# Daily Brief
# ============================================================

def _fetch_recent_emails(token: str) -> List[dict]:
    """
    Minimal Gmail fetch: list messages newer than 1d and pull snippet.
    """
    headers = {"Authorization": f"Bearer {token}"}
    params = {"q": "newer_than:1d", "maxResults": 20}
    base = "https://www.googleapis.com/gmail/v1/users/me/messages"
    resp = httpx.get(base, headers=headers, params=params, timeout=10)
    if resp.status_code != 200:
        return []
    data = resp.json()
    messages = data.get("messages", []) or []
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
        results.append(
            {
                "id": mid,
                "thread_id": body.get("threadId"),
                "from": header_map.get("From"),
                "subject": header_map.get("Subject"),
                "snippet": snippet,
                "received_at": body.get("internalDate"),
            }
        )
    return results


def _fetch_calendar_events(token: str) -> List[dict]:
    headers = {"Authorization": f"Bearer {token}"}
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
    resp = httpx.get(url, headers=headers, params=params, timeout=10)
    if resp.status_code != 200:
        return []
    data = resp.json()
    events = data.get("items", []) or []
    normalized = []
    for ev in events:
        start_at = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date")
        end_at = ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date")
        normalized.append(
            {
                "id": ev.get("id"),
                "title": ev.get("summary"),
                "start_time": start_at,
                "end_time": end_at,
                "location": ev.get("location"),
                "is_all_day": bool(ev.get("start", {}).get("date")),
            }
        )
    return normalized



@api_router.get("/tasks", response_model=List[TaskOut])
def list_tasks(request: Request, db: Session = Depends(get_db)):
    require_user(request, db)
    tasks = db.query(TaskORM).order_by(TaskORM.created_at.desc()).all()
    return tasks

@api_router.post("/tasks", response_model=TaskOut)
def create_task(payload: TaskIn, request: Request, db: Session = Depends(get_db)):
    me = require_user(request, db)
    task = TaskORM(
        id=str(uuid.uuid4()),
        title=payload.title,
        description=payload.description or "",
        assignee_id=payload.assignee_id,
        status="new",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    # best effort notify assignee
    notif = create_notification_safe(
        db,
        user_id=payload.assignee_id,
        notif_type="task",
        title=f"New task from {me.name}",
        message=payload.title,
        task_id=task.id,
    )
    db.commit()
    return task

@api_router.patch("/tasks/{task_id}", response_model=TaskOut)
def update_task(task_id: str, payload: TaskUpdate, request: Request, db: Session = Depends(get_db)):
    require_user(request, db)
    task = db.get(TaskORM, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    task.status = payload.status
    task.updated_at = datetime.now(timezone.utc)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task

def require_current_user(request: Request, db: Session) -> UserORM:
    """
    Fetch the currently authenticated user from the JWT cookie.
    Raise 401 if not authenticated.
    """
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


# ============================================================
# MEMORY HELPERS
# ============================================================

def append_memory(db: Session, room: RoomORM, agent_id: str, content: str, importance: float = 0.1):
    mem = MemoryORM(
        id=str(uuid.uuid4()),
        agent_id=agent_id,
        room_id=room.id,
        content=content,
        importance_score=importance,
        created_at=datetime.now(timezone.utc),
    )
    db.add(mem)
    return mem


def list_recent_memories(db: Session, room_id: str, limit: int = 8):
    return (
        db.query(MemoryORM)
        .filter(MemoryORM.room_id == room_id)
        .order_by(MemoryORM.created_at.desc())
        .limit(limit)
        .all()
    )


# ============================================================
# SUMMARY UPDATE RULES (Fix #14)
# ============================================================

def extract_explicit_summary_request(text: str) -> Optional[str]:
    """
    Only update summary if user writes something like:
        "update summary: <text>"
    """
    marker = "update summary:"
    lower = text.lower()
    if marker in lower:
        return text[lower.index(marker) + len(marker):].strip()
    return None

def build_ai_prompt(
    db: Session,
    room: RoomORM,
    user: UserORM,
    content: str,
    mode: str,
):
    """
    Build a system + user prompt that:
    - Only goes into "draft a message to X" mode when the user actually
      asks to send/notify/tell someone.
    - Otherwise just answers the question normally.
    - Always talks to the user as "you" / "I", not using their name.
    """
    memories = list_recent_memories(db, room.id, limit=8)
    mem_text = "\n".join(f"- {m.content}" for m in memories)

    # Figure out teammate names in this org (excluding current user)
    teammate_names: list[str] = []
    if room.org_id:
        teammates = (
            db.query(UserORM)
            .filter(UserORM.org_id == room.org_id)
            .all()
        )
        teammate_names = [
            (u.name or "").strip()
            for u in teammates
            if u.id != user.id and (u.name or "").strip()
        ]

    text_lower = (content or "").lower()
    outreach_verbs = [
        "tell ",
        "message ",
        "notify ",
        "ping ",
        "remind ",
        "email ",
        "dm ",
        "slack ",
        "text ",
        "send a message",
        "send this to",
        "let them know",
    ]
    has_verb = any(v in text_lower for v in outreach_verbs)
    has_teammate_name = any(
        name and name.lower() in text_lower for name in teammate_names
    )
    is_outreach = has_verb and has_teammate_name

    # Base system prompt
    system = f"""
You are the workspace assistant inside the room "{room.name}".

Core rules:
- Never actually send messages outside this chat. You only talk to the user here.
- Never say that you are "drafting" a message or "won't send it automatically".
- Never auto-create inbox tasks or notifications unless the user clearly asks for that.
- Never update summaries unless the user explicitly says: "update summary: ...".
- Answer concisely and stay on task.
- Do not hallucinate tasks, inbox items, or teammates that don't exist.
- The user's name is "{user.name}". When you talk to them, refer to them as "you".
  If you write a message on their behalf, speak in first person ("I", "we") and
  never say their name in third person.

""".rstrip()

    if is_outreach:
        # Only in true teammate-messaging scenarios do we use the helper pattern.
        system += """

Current request type: TEAM OUTREACH.

The user is asking you to help send a message to another teammate.

When the user asks you to "send a message to X", "tell X that ...", or similar:
- Assume they want help with the wording.
- Respond with ONE short, natural message they could send, written in the user's voice.
  For example:
    "Hi Alice, could you take a look at the UI and finish the remaining tasks today?"
- Do NOT say "Here is a draft" or "I won't send this automatically".
- You may ask ONCE:
    "Do you want to use that message as-is?"
- Do not ask for confirmation more than once and do not loop.
"""
    else:
        # For normal questions, forbid the draft-message pattern entirely.
        system += """

Current request type: NORMAL QUESTION.

The user is NOT asking you to send or draft a message to a teammate.
For this request:
- Just answer the question directly.
- Do NOT suggest or draft messages to teammates.
- Do NOT use phrases like "Here’s a message you could send to X".
- Do NOT ask whether they want to send anything.
"""

    system += f"""

You may use these recent memory notes and project context:

Project Summary:
{room.project_summary or "(none)"}

Recent Memory Notes:
{mem_text or "(none)"}

Mode: {mode}
""".rstrip()

    # User message is just their raw content; no third-person name.
    user_msg = content

    return system, user_msg


def run_ai(client: OpenAI, system_prompt: str, user_text: str) -> str:
    """
    Unified OpenAI chat wrapper.
    """
    resp = client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_text},
        ],
        temperature=0.4,
    )
    return resp.choices[0].message.content


CONFIRM_PHRASES = [
    "yes",
    "yes please",
    "yes, please",
    "yeah",
    "yep",
    "sure",
    "please send",
    "send it",
    "send it for me",
    "go ahead and send",
    "can you send it for me",
]


def maybe_send_approved_message(
    db: Session,
    room: RoomORM,
    chat_instance: ChatInstanceORM,
    user: UserORM,
    latest_text: str,
) -> Optional[MessageORM]:
    """
    If the latest user message is a confirmation to send a previously
    suggested draft (e.g., 'Yes please, send it'), convert that draft
    into a NotificationORM and add a deterministic assistant reply.

    Returns the assistant MessageORM if we handled it, otherwise None.
    """
    normalized = latest_text.strip().lower()
    if not any(p in normalized for p in CONFIRM_PHRASES):
        return None

    # Look at the most recent assistant message in this room
    last_assistant = db.query(MessageORM).filter(
        MessageORM.room_id == room.id,
        MessageORM.chat_instance_id == chat_instance.id,
        MessageORM.role == "assistant",
    ).order_by(MessageORM.created_at.desc()).first()
    if not last_assistant or not last_assistant.content:
        return None

    content = last_assistant.content

    # Pattern: “Here’s a message you could send to Angie: "Hi Angie, ..." …”
    m = re.search(
        r"message you could send to\s+([A-Za-z][A-Za-z0-9_\- ]*)\s*:\s*\"(.+?)\"",
        content,
        flags=re.DOTALL,
    )
    if not m:
        return None

    target_name = m.group(1).strip()
    message_text = m.group(2).strip()

    # Find recipient user in same org
    recipient = (
        db.query(UserORM)
        .filter(
            UserORM.org_id == room.org_id,
            func.lower(UserORM.name) == target_name.lower(),
        )
        .first()
    )

    # If we can't find them, just tell the user and bail
    if not recipient:
        bot_msg = MessageORM(
            id=str(uuid.uuid4()),
            room_id=room.id,
            chat_instance_id=chat_instance.id,
            sender_id="agent:coordinator",
            sender_name="Coordinator",
            role="assistant",
            content=(
                f"I couldn't find a teammate named {target_name} in your workspace, "
                f"so I couldn’t send it automatically. Here’s the message again for you "
                f"to copy and send manually:\n\n{message_text}"
            ),
            user_id=user.id,
            created_at=datetime.now(timezone.utc),
        )
        db.add(bot_msg)
        chat_instance.last_message_at = bot_msg.created_at
        db.commit()
        return bot_msg

    # Create notification with EXACT approved content
    notif = create_notification_safe(
        db,
        user_id=recipient.id,
        notif_type="message",
        title=f"Message from {user.name}",
        message=message_text,
    )

    # Deterministic assistant reply – no LLM call
    bot_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        chat_instance_id=chat_instance.id,
        sender_id="agent:coordinator",
        sender_name="Coordinator",
        role="assistant",
        content=f'Okay, I sent this message to {recipient.name}:\n\n"{message_text}"',
        user_id=user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(bot_msg)

    chat_instance.last_message_at = bot_msg.created_at
    db.commit()
    publish_status(room.id, "notification_sent", {"recipient": recipient.name})
    return bot_msg


def auto_assign_tasks_from_message(
    db: Session,
    sender: UserORM,
    room: RoomORM,
    message: MessageORM,
    org_users: list[UserORM],
) -> None:
    """
    Heuristic: if message contains a teammate's name plus a directive verb,
    create an inbox task + notification for that teammate.
    """
    if not getattr(sender, "org_id", None):
        return
    content = message.content or ""
    text_lower = content.lower()

    # 1) Self-reminders
    for pattern in SELF_REMINDER_PATTERNS:
        m = re.search(pattern, text_lower, flags=re.IGNORECASE)
        if m:
            reminder_body = (m.group(1) or "").strip()
            if not reminder_body:
                break
            task_content = f"Reminder: {reminder_body}"
            now = datetime.now(timezone.utc)
            task = InboxTaskORM(
                id=str(uuid.uuid4()),
                user_id=sender.id,
                content=task_content,
                room_id=room.id if room else None,
                source_message_id=message.id if message else None,
                status="open",
                priority="normal",
                tags=["auto", "self-reminder"],
                pinned=False,
                created_at=now,
            )
            notif = NotificationORM(
                id=str(uuid.uuid4()),
                user_id=sender.id,
                type="task",
                title="New reminder",
                message=task_content,
                task_id=None,
                created_at=now,
                is_read=False,
            )
            db.add(task)
            db.add(notif)
            db.commit()
            break

    # 2) Teammate reminders / notifications via explicit patterns
    for pattern in TEAMMATE_REMINDER_PATTERNS:
        m = re.search(pattern, content, flags=re.IGNORECASE)
        if not m:
            continue
        raw_name = m.group("name")
        body = (m.group("body") or "").strip()
        if not raw_name or not body:
            continue

        target_user = _find_user_by_first_name(raw_name, org_users)
        if not target_user:
            continue

        sender_label = getattr(sender, "name", None) or getattr(sender, "email", "") or "Someone"
        task_content = f"From {sender_label}: {body}"
        now = datetime.now(timezone.utc)
        task = InboxTaskORM(
            id=str(uuid.uuid4()),
            user_id=target_user.id,
            content=task_content,
            room_id=room.id if room else None,
            source_message_id=message.id if message else None,
            status="open",
            priority="normal",
            tags=["auto", "teammate-reminder"],
            pinned=False,
            created_at=now,
        )
        notif = NotificationORM(
            id=str(uuid.uuid4()),
            user_id=target_user.id,
            type="task",
            title=f"New task from {sender_label}",
            message=body,
            task_id=None,
            created_at=now,
            is_read=False,
        )
        db.add(task)
        db.add(notif)
        db.commit()
        return

    # STRICTER: Only create tasks when there's a VERY explicit directive
    # Format: "[verb] [name] to [action]" or "[name], [verb] [action]"
    # Examples:
    #   - "tell Sarah to review the PR"
    #   - "remind John to update the docs"
    #   - "Sarah, send me the report"
    #
    # NOT triggered by casual mentions like:
    #   - "I talked to Sarah about this"
    #   - "Can you help me with UX?"
    #   - "Sarah mentioned this yesterday"

    directive_verbs = ["tell", "remind", "ping", "ask"]  # Removed "let", "notify", "inform", "message", "send"

    # Check for explicit directive patterns:
    # Pattern 1: "[verb] [name] to [action]"
    # Pattern 2: "[name], [verb]"

    created_any = False
    now = datetime.now(timezone.utc)

    for teammate in org_users:
        if teammate.id == sender.id:
            continue
        name = (teammate.name or "").lower()
        first_name = name.split()[0] if name else ""

        if not first_name:
            continue

        # Check for explicit directive patterns
        found_directive = False

        # Pattern: "tell Sarah to..." or "remind John to..."
        for verb in directive_verbs:
            pattern = rf'\b{verb}\s+{re.escape(first_name)}\s+to\s+'
            if re.search(pattern, text_lower):
                found_directive = True
                break

        # Pattern: "Sarah, please..." or "John, can you..."
        if not found_directive:
            pattern = rf'\b{re.escape(first_name)}\s*,\s*(please|can you|could you)'
            if re.search(pattern, text_lower):
                found_directive = True

        if not found_directive:
            continue

        # Only create task if we found an explicit directive
        task = InboxTaskORM(
            id=str(uuid.uuid4()),
            user_id=teammate.id,
            content=f"{sender.name or sender.email}: {content}",
            room_id=room.id if room else None,
            status="open",
            priority=None,
            tags=["auto"],
            pinned=False,
            created_at=now,
        )
        notif = NotificationORM(
            id=str(uuid.uuid4()),
            user_id=teammate.id,
            type="task",
            title=f"New task from {sender.name or sender.email}",
            message=content,
            task_id=None,
            created_at=now,
            is_read=False,
        )
        db.add(task)
        db.add(notif)
        created_any = True

    if created_any:
        db.commit()


def detect_and_notify_similar_work(
    db: Session,
    current_user: UserORM,
    current_message: str,
    network_results: list,
    current_room: RoomORM,
) -> None:
    """
    PROACTIVE AGENT COLLABORATION: Automatically notify users when their work
    is highly similar to what others are doing.

    This creates notifications/tasks to encourage collaboration.
    """
    # Get threshold from environment (default 0.85)
    HIGH_SIMILARITY_THRESHOLD = float(os.getenv("AGENT_NETWORK_NOTIFICATION_THRESHOLD", "0.85"))

    print(f"\n   Notification threshold: {HIGH_SIMILARITY_THRESHOLD}")
    print(f"   Checking {len(network_results)} network results...")

    # Find highly similar work from other users
    highly_similar = [
        result for result in network_results
        if result.get("similarity", 0) >= HIGH_SIMILARITY_THRESHOLD
        and not result.get("is_agent")  # Only notify about real users, not agents
    ]

    print(f"   Found {len(highly_similar)} matches above threshold")

    if not highly_similar:
        print(f"   ❌ No matches qualify for notifications")
        return

    # Limit to top 3 most similar to avoid spam
    top_similar = highly_similar[:3]

    print(f"\n{'='*80}")
    print(f"🎉 CREATING NOTIFICATIONS FOR {len(top_similar)} MATCHES!")
    print(f"{'='*80}")

    logger.info(
        f"Proactive collaboration: Found {len(top_similar)} highly similar work items for user {current_user.id}"
    )

    for similar_work in top_similar:
        print(f"\n   Processing match with similarity {similar_work.get('similarity', 0):.2f}...")
        other_user_name = similar_work.get("sender_name")
        other_room_name = similar_work.get("room_name")
        similarity_score = similar_work.get("similarity", 0)
        content_preview = similar_work.get("content", "")[:100]

        # Create notification for current user
        notification = NotificationORM(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            type="collaboration_opportunity",
            title=f"🤝 {other_user_name} is working on something similar",
            message=f"In #{other_room_name}: \"{content_preview}...\" (Match: {similarity_score:.0%})",
            link=f"/rooms/{similar_work.get('room_id')}",
            created_at=datetime.now(timezone.utc),
            is_read=False,
        )
        db.add(notification)

        # Also create a task suggestion
        task = InboxTaskORM(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            content=f"Consider collaborating with {other_user_name}: They are working on similar topics in #{other_room_name}. You might want to coordinate to avoid duplicate work.",
            status="pending",
            priority="medium",
            created_at=datetime.now(timezone.utc),
        )
        db.add(task)

        # REVERSE NOTIFICATION: Also notify the other user about this similarity
        # Find the other user
        other_user_id = similar_work.get("sender_id", "").replace("user:", "")
        if other_user_id:
            other_user = db.get(UserORM, other_user_id)
            if other_user:
                reverse_notification = NotificationORM(
                    id=str(uuid.uuid4()),
                    user_id=other_user.id,
                    type="collaboration_opportunity",
                    title=f"🤝 {current_user.name} is working on something similar to you",
                    message=f"In #{current_room.name}: \"{current_message[:100]}...\" (Match: {similarity_score:.0%})",
                    link=f"/rooms/{current_room.id}",
                    created_at=datetime.now(timezone.utc),
                    is_read=False,
                )
                db.add(reverse_notification)

                reverse_task = InboxTaskORM(
                    id=str(uuid.uuid4()),
                    user_id=other_user.id,
                    content=f"Consider collaborating with {current_user.name}: They're working on similar topics in #{current_room.name}. You might want to coordinate.",
                    status="pending",
                    priority="medium",
                    created_at=datetime.now(timezone.utc),
                )
                db.add(reverse_task)

    db.commit()
    logger.info(f"Created {len(top_similar)} proactive collaboration notifications")


def process_chat_message(
    db: Session,
    room: RoomORM,
    chat: ChatInstanceORM,
    user: UserORM,
    payload: AskModeRequest,
) -> tuple[MessageORM, Optional[MessageORM]]:
    """
    Save a user message to a chat instance and optionally create an assistant reply.
    Returns (user_message, assistant_message | None).
    """
    # Save the user message first
    user_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        chat_instance_id=chat.id,
        sender_id=f"user:{user.id}",
        sender_name=user.name,
        role="user",
        content=payload.content,
        user_id=user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(user_msg)
    chat.last_message_at = user_msg.created_at
    db.commit()

    # Generate and update embedding immediately after save
    from app.services.rag import generate_embedding

    print(f"\n{'='*80}")
    print(f"🔥 NEW MESSAGE FROM USER: {user.name}")
    print(f"🔥 CONTENT: '{payload.content}'")
    print(f"🔥 USER ID: {user.id}")
    print(f"🔥 ORG ID: {user.org_id}")
    print(f"{'='*80}\n")

    try:
        user_embedding = generate_embedding(payload.content)
        logger.info(f"Generated embedding for user message (length: {len(user_embedding)})")
        print(f"✅ Generated embedding: {len(user_embedding)} dimensions")

        # Update the message with embedding (if column exists)
        if hasattr(user_msg, 'embedding'):
            user_msg.embedding = user_embedding
            db.commit()
            logger.info(f"Updated message with embedding: {user_msg.id}")
            print(f"✅ Saved embedding to database for message {user_msg.id}")
        else:
            logger.warning("Message model doesn't have embedding column yet - run migration")
            print(f"❌ WARNING: No embedding column!")
    except Exception as e:
        logger.error(f"Failed to generate/update embedding for user message: {e}")
        print(f"❌ ERROR generating embedding: {e}")
        # Continue without embedding - message still saved

    # SIMPLE BRUTE FORCE SIMILARITY CHECK
    print(f"\n{'*'*80}")
    print(f"RUNNING SIMPLE BRUTE FORCE SIMILARITY CHECK")
    print(f"{'*'*80}")
    try:
        from simple_similarity_check import simple_check_all_messages
        simple_check_all_messages(db, user.id, payload.content, user.org_id)
    except Exception as e:
        print(f"Error in simple similarity check: {e}")
        import traceback
        traceback.print_exc()

    try:
        handled = maybe_send_approved_message(db, room, chat, user, payload.content)
    except Exception as e:
        logger.exception("Error in maybe_send_approved_message: %s", e)
        handled = None

    if handled:
        db.refresh(chat)
        db.refresh(user_msg)
        return user_msg, handled

    try:
        teammates = (
            db.query(UserORM)
            .filter(UserORM.org_id == user.org_id)
            .all()
        )
        auto_assign_tasks_from_message(db, user, room, user_msg, teammates)
    except Exception as e:
        logger.exception("Error in auto_assign_tasks_from_message: %s", e)

    agent = get_or_create_agent_for_user(db, user)

    base_system_prompt = build_system_prompt_for_room(
        db=db,
        room=room,
        user=user,
        mode="self",
        chat_instance=chat,
    )

    # AGENT NETWORK: Search for relevant work across the entire organization
    from app.services.agent_network import search_agent_network, build_network_context_prompt

    # Get thresholds from environment variables (with defaults)
    search_threshold = float(os.getenv("AGENT_NETWORK_SEARCH_THRESHOLD", "0.65"))

    print(f"\n🔍 SEARCHING AGENT NETWORK...")
    print(f"   Threshold: {search_threshold}")
    print(f"   Query: '{payload.content}'")
    print(f"   Current user: {user.id} (will exclude self)")
    print(f"   Org: {user.org_id}")

    network_results = search_agent_network(
        db=db,
        query=payload.content,
        current_user_id=user.id,
        org_id=user.org_id,
        limit=10,
        similarity_threshold=search_threshold,
        max_age_days=30,
    )

    print(f"\n🎯 NETWORK SEARCH RESULTS: {len(network_results)} found")
    logger.info(f"Network search found {len(network_results)} results for user {user.id}")

    if network_results:
        print(f"\n{'='*80}")
        print(f"📊 TOP MATCHES:")
        for i, result in enumerate(network_results[:5]):
            similarity = result.get('similarity', 0)
            sender = result.get('sender_name')
            room_name = result.get('room_name')
            content_preview = result.get('content', '')[:60]

            print(f"\n  Match #{i+1}:")
            print(f"    Similarity: {similarity:.4f} ({similarity*100:.1f}%)")
            print(f"    From: {sender} in #{room_name}")
            print(f"    Content: \"{content_preview}...\"")

            logger.info(
                f"  Result {i+1}: similarity={similarity:.2f}, "
                f"sender={sender}, room={room_name}"
            )
        print(f"{'='*80}\n")
    else:
        print(f"❌ NO MATCHES FOUND (threshold: {search_threshold})")
        print(f"   This might mean:")
        print(f"   - No other users have sent messages yet")
        print(f"   - Messages don't have embeddings")
        print(f"   - Similarity is below threshold")

    network_context = build_network_context_prompt(network_results, max_items=8)

    persona_prefix = (
        f"You are {user.name}'s dedicated AI Representative inside Parallel.\n"
        f"Agent ID: {agent.id}.\n"
        f"Your job is to assist {user.name}, keep track of their work, "
        f"and collaborate with their teammates' Reps.\n"
    )

    if agent.persona_json:
        desc = agent.persona_json.get("description")
        if desc:
            persona_prefix += f"\nPersona details: {desc}\n"

    # Combine: persona + network context + room context
    system_prompt = persona_prefix + "\n\n" + network_context + "\n\n" + base_system_prompt

    # Use Ollama for local/private AI responses
    from app.services.llm import llm_service

    try:
        answer = llm_service.call_ollama_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": payload.content},
            ],
            temperature=0.7,
            max_tokens=2000,
        )
    except Exception as e:
        logger.error(f"Ollama chat failed: {e}")
        answer = f"Sorry, I'm having trouble connecting to my AI service. Please make sure Ollama is running. Error: {str(e)}"

    # PROACTIVE COLLABORATION: Notify users of highly similar work
    notification_threshold = float(os.getenv("AGENT_NETWORK_NOTIFICATION_THRESHOLD", "0.85"))
    print(f"\n🔔 CHECKING FOR NOTIFICATIONS (threshold: {notification_threshold})...")

    try:
        detect_and_notify_similar_work(db, user, payload.content, network_results, room)
        print(f"✅ Notification check complete")
    except Exception as e:
        logger.exception("Error in proactive collaboration detection: %s", e)
        print(f"❌ Error in notification detection: {e}")

    # PROACTIVE AGENT MESSAGING: Agents reach out to each other automatically
    proactive_messages_sent = []
    try:
        from app.services.proactive_agents import check_for_collaboration_opportunities

        # Get threshold from environment (default 0.80)
        message_threshold = float(os.getenv("AGENT_NETWORK_MESSAGE_THRESHOLD", "0.80"))

        sent_messages = check_for_collaboration_opportunities(
            db=db,
            user=user,
            message_content=payload.content,
            network_results=network_results,
            current_room=room,
            auto_message_threshold=message_threshold,
        )

        if sent_messages:
            logger.info(f"Agent sent {len(sent_messages)} proactive collaboration messages")
            proactive_messages_sent = sent_messages
    except Exception as e:
        logger.exception("Error in proactive agent messaging: %s", e)

    # Append info about proactive messages to the agent's response
    if proactive_messages_sent:
        collaboration_note = "\n\n---\n💡 **Note:** I've also reached out to "
        if len(proactive_messages_sent) == 1:
            collaboration_note += "a colleague who's working on something very similar!"
        else:
            collaboration_note += f"{len(proactive_messages_sent)} colleagues who are working on similar topics!"
        answer = answer + collaboration_note

    bot_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        chat_instance_id=chat.id,
        sender_id=f"agent:{agent.id}",
        sender_name=agent.name,
        role="assistant",
        content=answer,
        user_id=user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(bot_msg)
    chat.last_message_at = bot_msg.created_at
    db.commit()

    return user_msg, bot_msg

def get_or_create_agent_for_user(db: Session, user: UserORM) -> AgentORM:
    """
    Ensure each human user has exactly one AgentORM row
    that represents their personal AI rep.
    """
    agent = (
        db.query(AgentORM)
        .filter(AgentORM.user_id == user.id)
        .first()
    )
    if agent:
        return agent

    agent = AgentORM(
        id=str(uuid.uuid4()),
        user_id=user.id,
        name=f"{user.name or user.email}'s Rep",
        persona_json={
            "style": "default",
            "description": f"AI representative for {user.name or user.email}",
        },
    )
    db.add(agent)
    db.commit()
    db.refresh(agent)
    return agent


@api_router.get("/users/{user_id}/agent")
def get_user_agent(
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    perms = getattr(current_user, "permissions", {}) or {}
    if current_user.id != user_id and not perms.get("backend"):
        raise HTTPException(status_code=403, detail="Not authorized")

    user = db.get(UserORM, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    agent = get_or_create_agent_for_user(db, user)
    return {
        "agent_id": agent.id,
        "user_id": agent.user_id,
        "name": agent.name,
    }


@api_router.get("/agents/{agent_id}")
def get_agent_by_id(
    agent_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    perms = getattr(current_user, "permissions", {}) or {}

    agent = db.get(AgentORM, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    if agent.user_id != current_user.id and not perms.get("backend"):
        raise HTTPException(status_code=403, detail="Not authorized")

    return {
        "agent_id": agent.id,
        "user_id": agent.user_id,
        "name": agent.name,
    }


# ============================================================
# Agent Network Endpoints - Cross-agent collaboration
# ============================================================

@api_router.post("/agent-network/search")
def search_network(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Search across all agents and users in the organization for relevant work.
    This powers the collaborative agent network.
    """
    from app.services.agent_network import search_agent_network

    user = require_user(request, db)
    query = payload.get("query", "")
    limit = payload.get("limit", 20)
    similarity_threshold = payload.get("similarity_threshold", 0.65)
    max_age_days = payload.get("max_age_days", 30)

    if not query:
        raise HTTPException(status_code=400, detail="Query is required")

    results = search_agent_network(
        db=db,
        query=query,
        current_user_id=user.id,
        org_id=user.org_id,
        limit=limit,
        similarity_threshold=similarity_threshold,
        max_age_days=max_age_days,
    )

    return {
        "query": query,
        "results": results,
        "count": len(results),
    }


@api_router.get("/agent-network/insights")
def get_network_insights(
    request: Request,
    db: Session = Depends(get_db),
    time_window_hours: int = 24,
):
    """
    Get high-level summary of recent activity across the agent network.
    Useful for daily briefs or activity dashboards.
    """
    from app.services.agent_network import get_network_insights_summary

    user = require_user(request, db)

    insights = get_network_insights_summary(
        db=db,
        org_id=user.org_id,
        time_window_hours=time_window_hours,
    )

    return insights


@api_router.post("/agent-network/related-agents")
def find_related_agents(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Find other agents working on similar topics.
    Enables agent-to-agent collaboration recommendations.
    """
    from app.services.agent_network import find_related_agents_working_on_similar_tasks

    user = require_user(request, db)
    query = payload.get("query", "")

    if not query:
        raise HTTPException(status_code=400, detail="Query is required")

    related_agents = find_related_agents_working_on_similar_tasks(
        db=db,
        query=query,
        org_id=user.org_id,
        current_user_id=user.id,
        limit=payload.get("limit", 5),
    )

    return {
        "query": query,
        "related_agents": related_agents,
        "count": len(related_agents),
    }


@api_router.post("/rooms/{room_id}/ask", response_model=RoomResponse)
def ask(room_id: str, payload: AskModeRequest, request: Request, db: Session = Depends(get_db)):
    user = require_current_user(request, db)
    room = db.get(RoomORM, room_id)
    room = ensure_room_access(db, user, room)
    chat = get_preferred_chat_instance(db, room, created_by_user_id=user.id)

    process_chat_message(
        db=db,
        room=room,
        chat=chat,
        user=user,
        payload=payload,
    )

    db.refresh(room)
    db.refresh(chat)
    return room_to_response(db, room, chat=chat)

# ============================================================
# Room logic
# ============================================================

@api_router.get("/rooms/{room_id}/memory")
def get_memory(room_id: str, request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    room = db.get(RoomORM, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    ensure_room_access(db, user, room)

    notes = (
        db.query(MemoryORM)
        .filter(MemoryORM.room_id == room_id)
        .order_by(MemoryORM.created_at.desc())
        .limit(20)
        .all()
    )
    return {
        "project_summary": room.project_summary or "",
        "memory_summary": room.memory_summary or "",
        "notes": [m.content for m in notes],
        "count": len(notes),
    }

@api_router.post("/rooms/{room_id}/memory/query")
def query_memory(
    room_id: str,
    payload: MemoryQueryRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """
    Small helper: asks the model ONLY using memory context.
    """
    user = require_user(request, db)

    room = db.get(RoomORM, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    ensure_room_access(db, user, room)

    notes = (
        db.query(MemoryORM)
        .filter(MemoryORM.room_id == room.id)
        .order_by(MemoryORM.created_at.desc())
        .limit(200)
        .all()
    )
    text = "\n".join(n.content for n in notes)

    system_prompt = f"""
You are the memory subsystem for room "{room.name}".

You ONLY answer based on the memory context below.
If the answer is not present, say you don't know.
Never invent details.

Memory Context:
{text or "(empty)"}
""".strip()

    # ✅ use the same client as everywhere else
    answer = run_ai(openai_client, system_prompt, payload.question)

    # optional: log memory usage
    append_memory(
        db,
        room,
        agent_id="coordinator",
        content=f"Memory queried: {payload.question}",
        importance=0.05,
    )
    db.commit()

    return {"answer": answer}

# -----------------------------
# Daily Brief (MVP)
# -----------------------------
from textwrap import dedent

@api_router.get("/daily-brief")
def daily_brief(request: Request, force: bool = False, db: Session = Depends(get_db)):
    """
    Get daily brief with real Gmail/Calendar data
    
    - Cached per user per day
    - Use ?force=true to regenerate
    """
    user = require_user(request, db)
    today = datetime.now(timezone.utc).date()

    # Check cache (if you have DailyBrief model)
    # If not, skip caching for now
    try:
        brief = (
            db.query(DailyBriefORM)
            .filter(
                DailyBriefORM.user_id == user.id,
                DailyBriefORM.date == today
            )
            .first()
        )

        # Return cached if exists and not forcing refresh
        if brief and not force:
            return {
                "date": brief.date.isoformat(),
                "generated_at": brief.generated_at.isoformat() if brief.generated_at else None,
                **brief.summary_json,
            }
    except:
        # If DailyBrief table doesn't exist yet, skip caching
        brief = None

    # Generate new brief with real data
    try:
        from app.services.briefs import generate_daily_brief, MissingIntegrationsError
        
        try:
            summary = generate_daily_brief(user, db)
        except MissingIntegrationsError as mie:
            return {
                "error": "missing_integrations",
                "missing": mie.missing
            }
        
    except ImportError:
        # Fallback if services aren't available
        return {
            "error": "service_unavailable",
            "message": "Daily brief service not configured"
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    # Save to database (if table exists)
    if brief:
        brief.summary_json = summary
        brief.generated_at = datetime.now(timezone.utc)
        db.commit()
    else:
        try:
            brief = DailyBriefORM(
                id=str(uuid.uuid4()),
                user_id=user.id,
                org_id=getattr(user, "org_id", None),
                date=today,
                summary_json=summary,
                generated_at=datetime.now(timezone.utc),
            )
            db.add(brief)
            db.commit()
        except:
            # If table doesn't exist, skip saving
            pass

    # Return structured response
    return {
        "date": summary.get("date"),
        "generated_at": summary.get("generated_at"),
        "personal": summary.get("personal", {}),
        "org": summary.get("org", {}),
        "outbound": summary.get("outbound", {}),
    }

@api_router.get("/rooms", response_model=List[RoomOut])
async def list_rooms(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all rooms the current user is a member of."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    memberships = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.user_id == current_user.id)
        .all()
    )
    room_ids = [m.room_id for m in memberships]

    if not room_ids:
        return []

    rooms = (
        db.query(RoomORM)
        .filter(RoomORM.id.in_(room_ids))
        .order_by(RoomORM.created_at.desc())
        .all()
    )

    room_list = []
    for room in rooms:
        message_count = (
            db.query(MessageORM)
            .filter(MessageORM.room_id == room.id)
            .count()
        )

        room_list.append(
            RoomOut(
                id=room.id,
                name=room.name,
                created_at=room.created_at.isoformat() if room.created_at else "",
                message_count=message_count,
                project_summary=room.project_summary or "",
            )
        )

    return room_list

@api_router.delete("/rooms/{room_id}", status_code=204, response_model=None)  # ✅ Add this
async def delete_room(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)  # Keep this!
):
    """Delete a room. Only org owner can delete rooms."""
    if not current_user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    
    room = db.query(RoomORM).filter(RoomORM.id == room_id).first()
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    
    # Check org match
    if getattr(current_user, "org_id", None) != room.org_id:
        raise HTTPException(status_code=403, detail="Not authorized to delete this room")

    # Only org owner or managers (backend permission) can delete
    perms = getattr(current_user, "permissions", {}) or {}
    is_owner = False
    if getattr(room, "org_id", None):
        org = db.query(OrganizationORM).filter(OrganizationORM.id == room.org_id).first()
        is_owner = org and org.owner_user_id == current_user.id
    if not (is_owner or perms.get("backend")):
        raise HTTPException(status_code=403, detail="Not authorized to delete this room")
    
    # Don't allow deleting the "team" room
    if room.name.lower() == "team":
        raise HTTPException(status_code=400, detail="Cannot delete the team room")
    
    # Delete associated records
    db.query(MessageORM).filter(MessageORM.room_id == room_id).delete()
    db.query(ChatInstanceORM).filter(ChatInstanceORM.room_id == room_id).delete()
    db.query(MemoryORM).filter(MemoryORM.room_id == room_id).delete()
    db.query(InboxTaskORM).filter(InboxTaskORM.room_id == room_id).delete()
    db.query(RoomMemberORM).filter(RoomMemberORM.room_id == room_id).delete()
    
    # Delete room
    db.delete(room)
    db.commit()
    
    return None

@api_router.post("/rooms/{room_id}/members", response_model=RoomMemberOut)
def add_room_member(
    room_id: str,
    payload: RoomMemberCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    permissions = getattr(current_user, "permissions", {}) or {}
    if not permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Only managers can add members")

    room = db.query(RoomORM).filter(RoomORM.id == room_id).first()
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    exists = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room_id, RoomMemberORM.user_id == payload.user_id)
        .first()
    )
    if exists:
        raise HTTPException(status_code=400, detail="User already in room")

    membership = RoomMemberORM(
        id=str(uuid.uuid4()),
        room_id=room_id,
        user_id=payload.user_id,
        role_in_room=payload.role_in_room,
    )
    db.add(membership)
    db.commit()
    db.refresh(membership)
    return membership

@api_router.delete("/rooms/{room_id}/members/{user_id}", status_code=204)
def remove_room_member(
    room_id: str,
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    permissions = getattr(current_user, "permissions", {}) or {}
    if not permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Only managers can remove members")

    membership = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room_id, RoomMemberORM.user_id == user_id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=404, detail="Membership not found")

    db.delete(membership)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@api_router.get("/rooms/{room_id}/members", response_model=List[RoomMemberOut])
def get_room_members(
    room_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    is_member = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room_id, RoomMemberORM.user_id == current_user.id)
        .first()
    )
    if not is_member:
        raise HTTPException(status_code=403, detail="Not a member of this room")

    members = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.room_id == room_id)
        .all()
    )
    return members

@api_router.get("/users/{user_id}/rooms", response_model=List[str])
def get_user_rooms(
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    permissions = getattr(current_user, "permissions", {}) or {}

    if current_user.id != user_id and not permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Not authorized")

    memberships = (
        db.query(RoomMemberORM)
        .filter(RoomMemberORM.user_id == user_id)
        .all()
    )
    return [m.room_id for m in memberships]

@api_router.put("/users/{user_id}/rooms")
def update_user_rooms(
    user_id: str,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    permissions = getattr(current_user, "permissions", {}) or {}
    if not permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Only managers can update memberships")

    room_ids = payload.get("room_ids") if isinstance(payload, dict) else None
    if not room_ids or not isinstance(room_ids, list):
        raise HTTPException(status_code=400, detail="room_ids (list) is required")

    # Prevent removing a user from all rooms
    if len(room_ids) == 0:
        raise HTTPException(status_code=400, detail="User must belong to at least one room")

    # Validate target user exists
    target_user = db.get(UserORM, user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    # Optional: ensure rooms exist
    existing_rooms = {
        r.id
        for r in db.query(RoomORM).filter(RoomORM.id.in_(room_ids)).all()
    }
    missing = set(room_ids) - existing_rooms
    if missing:
        raise HTTPException(status_code=400, detail=f"Invalid room ids: {', '.join(missing)}")

    db.query(RoomMemberORM).filter(RoomMemberORM.user_id == user_id).delete()

    for room_id in room_ids:
        membership = RoomMemberORM(
            id=str(uuid.uuid4()),
            room_id=room_id,
            user_id=user_id,
        )
        db.add(membership)

    db.commit()
    return {"message": "Rooms updated successfully"}

@api_router.patch("/users/{user_id}/permissions", response_model=UserOut)
def update_user_permissions(
    user_id: str,
    payload: Permissions,
    request: Request,
    db = Depends(get_db),
):
    # 1) Auth: use your existing helper
    current_user = require_user(request, db)

    # 2) Simple admin check using ADMIN_EMAILS from config.py
    if current_user.email.lower() not in config.ADMIN_EMAILS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to manage permissions",
        )

    # 3) Look up the target user
    user = db.query(UserORM).filter(UserORM.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # 4) Update JSON field & save
    user.permissions = payload.dict()
    db.commit()
    db.refresh(user)

    # 5) Return in the same shape as /me / /team
    return user_to_dict(user)

@api_router.get("/brief/daily")
def get_daily_brief(
    request: Request,
    force: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logger.info(f"Daily brief requested for user {current_user.id}, force={force}")
    current_user = require_user(request, db)
    today = datetime.now(timezone.utc).date()

    brief = (
        db.query(DailyBriefORM)
        .filter(DailyBriefORM.user_id == current_user.id, DailyBriefORM.date == today)
        .first()
    )

    if brief and not force:
        logger.info(f"Returning cached brief from {brief.generated_at}")
        summary = brief.summary_json or {}
        return {
            "date": brief.date.isoformat(),
            "generated_at": brief.generated_at.isoformat() if brief.generated_at else None,
            "personal": summary.get("personal", {}),
            "org": summary.get("org", {}),
            "outbound": summary.get("outbound", {}),
        }

    logger.info("No cached brief found or force=True, checking integrations...")
    try:
        _check_brief_integrations(db, current_user.id)
        logger.info("Integrations check passed")
    except MissingIntegrationsError as mie:
        logger.warning(f"Missing integrations: {mie.missing}")
        return {"error": "missing_integrations", "missing": mie.missing}
    except Exception as exc:
        logger.error(f"Integration check failed: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))

    logger.info("Generating new brief...")
    summary = generate_daily_brief(current_user, db)
    logger.info(f"Brief generated with {len(summary.get('personal', {}).get('emails', []))} emails, {len(summary.get('personal', {}).get('calendar', []))} calendar events")

    if brief:
        brief.summary_json = summary
        brief.generated_at = datetime.now(timezone.utc)
        logger.info("Updated existing brief")
    else:
        brief = DailyBriefORM(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            org_id=getattr(current_user, "org_id", None),
            date=today,
            summary_json=summary,
            generated_at=datetime.now(timezone.utc),
        )
        db.add(brief)
        logger.info("Created new brief")
    db.commit()

    return {
        "date": summary.get("date"),
        "generated_at": summary.get("generated_at"),
        "personal": summary.get("personal", {}),
        "org": summary.get("org", {}),
        "outbound": summary.get("outbound", {}),
    }



@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)


api_router.include_router(org_graph.router)
api_router.include_router(org_stats.router)
api_router.include_router(outbound.router)
api_router.include_router(admin.router)
app.include_router(api_router)
