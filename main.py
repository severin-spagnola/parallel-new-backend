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
from sqlalchemy import func
from authlib.integrations.starlette_client import OAuth
from starlette.requests import Request as StarletteRequest

from starlette.middleware.sessions import SessionMiddleware
import secrets

from database import SessionLocal, Base, engine
from models import (
    User,
    User as UserORM,
    UserCredential as UserCredentialORM,
    Organization as OrganizationORM,
    Room as RoomORM,
    Message as MessageORM,
    InboxTask as InboxTaskORM,
    Notification as NotificationORM,
    MemoryRecord as MemoryORM,
    AgentProfile as AgentORM,
    Task as TaskORM,
    RoomMember as RoomMemberORM,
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
    MemoryQueryRequest,
    MessageOut,
    OrgOut,
    OrgMemberOut,
    UserOut,
    ActivateRequest,
    OrgInvite,
    Permissions,
    RoomOut,
    RoomMemberOut,
    RoomMemberCreate,
)

from openai import OpenAI
from config import config, OPENAI_MODEL, openai_client, COOKIE_SECURE
from dotenv import load_dotenv

load_dotenv()

import logging

logger = logging.getLogger("parallel-backend")
logger.setLevel(logging.INFO)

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

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# ---- auth config (unchanged) ----
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 1440

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,   # same key you already use for JWTs
    same_site="none",        # needed for cross-origin
    https_only=True,         # OK in production, see note below for local dev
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

class RoomResponse(BaseModel):
    room_id: str
    room_name: str
    project_summary: str
    memory_summary: str
    memory_count: int
    messages: List[MessageOut]

    class Config:
        from_attributes = True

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

from textwrap import dedent

MAX_CONTEXT_MESSAGES = 30  # last 30 messages per room

def build_system_context(db: Session, room: RoomORM) -> str:
    """
    Super minimal context:
    - Only messages from THIS room.
    - No org-wide summaries.
    - No teammate activity blobs.
    """

    messages = (
        db.query(MessageORM)
        .filter(MessageORM.room_id == room.id)
        .order_by(MessageORM.created_at.asc())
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

    ctx = dedent(
        f"""
        You are inside a shared project room.

        Room metadata:
        - room_id: {room.id}
        - room_name: {room.name or "(unnamed room)"}

        Below is the recent message history for THIS room only:

        --- ROOM MESSAGES START ---
        {transcript}
        --- ROOM MESSAGES END ---
        """
    ).strip()

    return ctx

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
) -> str:
    """
    Stage-1: minimal, safe system prompt.

    - No team activity summaries.
    - No teammate visibility rules.
    - Just room context + "you are this user's rep".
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
    base_ctx = build_system_context(db, room)

    system_header = """
SYSTEM_VERSION_TAG: PARALLEL_V2_NO_TEAM_SUMMARY

You are ONLY allowed to use information that appears in:
- the room context and summaries provided below, and
- the current user's messages.

You DO NOT have access to:
- any hidden teammate logs,
- any activity feeds,
- or any messages from other rooms.

If you are asked what a teammate did, said, or asked, and that is not
explicitly visible in the room context, you MUST answer that you do not know.
Do NOT invent or guess teammate behavior or questions.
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

    prompt = f"""{system_header}

{base_ctx}

{rep_block}

{mode_block}
""".strip()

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

def to_message_out(m: MessageORM) -> MessageOut:
    return MessageOut(
        id=m.id,
        sender_id=m.sender_id,
        sender_name=m.sender_name,
        role=m.role,
        content=m.content,
        created_at=m.created_at,
    )

def room_to_response(db: Session, room: RoomORM) -> RoomResponse:
    messages = (
        db.query(MessageORM)
        .filter(MessageORM.room_id == room.id)
        .order_by(MessageORM.created_at.asc())
        .all()
    )
    memory_count = (
        db.query(MemoryORM).filter(MemoryORM.room_id == room.id).count()
    )
    return RoomResponse(
        room_id=room.id,
        room_name=room.name,
        project_summary=room.project_summary or "",
        memory_summary=room.memory_summary or "",
        memory_count=memory_count,
        messages=[to_message_out(m) for m in messages],
    )

# ============================================================


# Auth shit


# ============================================================

from config import INVITE_CODE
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
        secure=True,  # Changed: Always True in production
        samesite="none",  # Keep as "none" for cross-origin
        max_age=60 * 60 * 24 * 7,
        path="/",
        domain=".parallelos.ai",  # NEW: Add this line!
    )

def clear_auth_cookie(resp: Response):
    resp.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path="/",
        domain=".parallelos.ai",  # NEW: Add this line!
        samesite="none",
        secure=True,
    )

@api_router.post("/auth/register", response_model=UserOut)
def register(payload: CreateUserRequest, db: Session = Depends(get_db)):
    email_lower = (payload.email or "").lower()
    is_admin = email_lower in ADMIN_EMAILS

    invite = None
    if not is_admin:
        if not payload.invite_code:
            raise HTTPException(
                status_code=400,
                detail="Invite code required.",
            )
        invite = (
            db.query(OrgInvite)
            .filter(OrgInvite.token == payload.invite_code, OrgInvite.accepted_at.is_(None))
            .first()
        )
        if not invite:
            raise HTTPException(status_code=400, detail="Invalid or used invite code.")

    # Unique email
    exists = db.query(UserORM).filter(UserORM.email == payload.email).first()
    if exists:
        raise HTTPException(status_code=400, detail="Email already registered")

    role = payload.role or (invite.role if invite else None)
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

    if invite:
        # Attach user to invite's org if attribute exists on model
        if hasattr(user, "org_id"):
            user.org_id = invite.org_id
        invite.accepted_at = datetime.now(timezone.utc)
        db.add(invite)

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

    attach_invited_org_and_role(db, user)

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

@api_router.get("/me")
def read_me(current_user: User = Depends(get_current_user)):
    role = getattr(current_user, "role", None)

    email_lower = (current_user.email or "").lower()
    is_admin = email_lower in ADMIN_EMAILS

    # Only need an invite if:
    # - we actually configured one, AND
    # - user has no role yet (hasn't been activated), AND
    # - they are not an admin
    needs_invite = bool(INVITE_CODE) and (role is None) and not is_admin

    return {
        "id": current_user.id,
        "email": current_user.email,
        "name": current_user.name,
        "role": role,
        "is_admin": is_admin,
        "needs_invite": needs_invite,
    }

@api_router.post("/activate", response_model=UserOut)
def activate_account(
    payload: ActivateRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = require_current_user(request, db)

    email_lower = (user.email or "").lower()
    is_admin = email_lower in ADMIN_EMAILS

    # Admins can activate without a code
    if INVITE_CODE and not is_admin:
        if not payload.invite_code or payload.invite_code != INVITE_CODE:
            raise HTTPException(status_code=400, detail="Invalid invite code")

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

class CreateOrgInviteRequest(BaseModel):
    email: str
    role: Optional[str] = None

@api_router.post("/org/invites", response_model=dict)
def create_org_invite(
    payload: CreateOrgInviteRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    me = require_current_user(request, db)
    org = get_or_create_org_for_user(db, me)

    # (Later: check me is org.owner_user_id or has admin role.)

    email_norm = payload.email.strip().lower()

    invite = OrgInvite(
        id=str(uuid.uuid4()),
        org_id=org.id,
        email=email_norm,
        role=payload.role,
        invited_by_user_id=me.id,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)

    # For now we don't send email – we just rely on "sign up with this email"
    return {"ok": True}

@api_router.post("/org/invites/generate")
def generate_org_invite(
    email: Optional[str] = None,
    role: Optional[str] = None,
    request: Request = None,
    db: Session = Depends(get_db),
):
    current_user = require_user(request, db)
    permissions = getattr(current_user, "permissions", {}) or {}
    if not permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Only managers can generate invites")

    org = (
        db.query(OrganizationORM)
        .filter(OrganizationORM.owner_user_id == current_user.id)
        .first()
    )
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    token = secrets.token_urlsafe(16)
    invite = OrgInvite(
        id=str(uuid.uuid4()),
        org_id=org.id,
        email=email or "",
        token=token,
        role=role,
        invited_by_user_id=current_user.id,
        created_at=datetime.now(timezone.utc),
    )

    db.add(invite)
    db.commit()
    db.refresh(invite)

    return {
        "invite_code": token,
        "org_id": org.id,
        "org_name": org.name,
        "email": email or "Anyone can use this code",
        "role": role,
    }

def attach_invited_org_and_role(db: Session, user: UserORM):
    email_norm = (user.email or "").strip().lower()
    if not email_norm:
        return

    invite = (
        db.query(OrgInvite)
        .filter(OrgInvite.email == email_norm, OrgInvite.accepted_at.is_(None))
        .order_by(OrgInvite.created_at.desc())
        .first()
    )
    if not invite:
        return

    # Attach user to org if they don't have one yet
    if getattr(user, "org_id", None) is None:
        user.org_id = invite.org_id

    # Set role if not already set and invite has a role
    if not getattr(user, "role", None) and invite.role:
        user.role = invite.role

    invite.accepted_at = datetime.now(timezone.utc)

    db.add(user)
    db.add(invite)
    db.commit()
    db.refresh(user)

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

    db.commit()
    db.refresh(room)

    return CreateRoomResponse(room_id=room.id, room_name=room.name)

@api_router.get("/rooms/{room_id}", response_model=RoomResponse)
def get_room(room_id: str, request: Request, db: Session = Depends(get_db)):
    user = require_current_user(request, db)
    room = db.get(RoomORM, room_id)
    room = ensure_room_access(db, user, room)
    return room_to_response(db, room)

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

    Short-term: we assume a single org per deployment, so we only
    segment by role (team).
    """
    user = require_user(request, db)

    if not user.role:
        # No role set: show everyone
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
            if len(text) > 80:
                text = text[:77] + "..."
            last_activity = {
                "room_name": room.name,
                "message": text,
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

    notif = NotificationORM(
        id=str(uuid.uuid4()),
        user_id=user_id,
        type=payload.type or "task",
        title=payload.title,
        message=payload.message or payload.title,
        task_id=payload.task_id,
        created_at=datetime.now(timezone.utc),
        is_read=False,
    )
    db.add(notif)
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
    notif = NotificationORM(
        id=str(uuid.uuid4()),
        user_id=payload.assignee_id,
        type="task",
        title=f"New task from {me.name}",
        message=payload.title,
        task_id=task.id,
        created_at=datetime.now(timezone.utc),
        is_read=False,
    )
    db.add(notif)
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
    last_assistant = (
        db.query(MessageORM)
        .filter(MessageORM.room_id == room.id, MessageORM.role == "assistant")
        .order_by(MessageORM.created_at.desc())
        .first()
    )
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
            sender_id="agent:coordinator",
            sender_name="Coordinator",
            role="assistant",
            content=(
                f"I couldn't find a teammate named {target_name} in your workspace, "
                f"so I couldn’t send it automatically. Here’s the message again for you "
                f"to copy and send manually:\n\n{message_text}"
            ),
            created_at=datetime.now(timezone.utc),
        )
        db.add(bot_msg)
        db.commit()
        return bot_msg

    # Create notification with EXACT approved content
    notif = NotificationORM(
        id=str(uuid.uuid4()),
        user_id=recipient.id,
        type="message",
        title=f"Message from {user.name}",
        message=message_text,
        created_at=datetime.now(timezone.utc),
        is_read=False,
    )
    db.add(notif)

    # Deterministic assistant reply – no LLM call
    bot_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        sender_id="agent:coordinator",
        sender_name="Coordinator",
        role="assistant",
        content=f'Okay, I sent this message to {recipient.name}:\n\n"{message_text}"',
        created_at=datetime.now(timezone.utc),
    )
    db.add(bot_msg)

    db.commit()
    publish_status(room.id, "notification_sent", {"recipient": recipient.name})
    return bot_msg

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

@api_router.post("/rooms/{room_id}/ask", response_model=RoomResponse)
def ask(room_id: str, payload: AskModeRequest, request: Request, db: Session = Depends(get_db)):
    user = require_current_user(request, db)
    room = db.get(RoomORM, room_id)
    room = ensure_room_access(db, user, room)

    # 1) Save user message
    user_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        sender_id=f"user:{user.id}",
        sender_name=user.name,
        role="user",
        content=payload.content,
        created_at=datetime.now(timezone.utc),
    )
    db.add(user_msg)
    db.commit()

    # Optional: existing confirmation handler you already have
    try:
        handled = maybe_send_approved_message(db, room, user, payload.content)
    except Exception as e:
        logger.exception("Error in maybe_send_approved_message: %s", e)
        handled = False

    if handled:
        db.refresh(room)
        return room_to_response(db, room)

    # 2) Get or create this user's Rep
    agent = get_or_create_agent_for_user(db, user)

    effective_mode = "self"

    # 3) Build system prompt: persona + room/org context
    base_system_prompt = build_system_prompt_for_room(
        db=db,
        room=room,
        user=user,
        mode=effective_mode,
    )

    persona_prefix = (
        f"You are {user.name}'s dedicated AI Representative inside Parallel.\n"
        f"Agent ID: {agent.id}.\n"
        f"Your job is to assist {user.name}, keep track of their work, "
        f"and collaborate with their teammates' Reps.\n"
    )

    # Optionally pull in persona_json fields:
    if agent.persona_json:
        desc = agent.persona_json.get("description")
        if desc:
            persona_prefix += f"\nPersona details: {desc}\n"

    system_prompt = persona_prefix + "\n\n" + base_system_prompt

    # 4) Call the LLM using shared client
    completion = openai_client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": payload.content},
        ],
    )
    answer = completion.choices[0].message.content

    # 5) Save assistant (Rep) message
    bot_msg = MessageORM(
        id=str(uuid.uuid4()),
        room_id=room.id,
        sender_id=f"agent:{agent.id}",
        sender_name=agent.name,
        role="assistant",
        content=answer,
        created_at=datetime.now(timezone.utc),
    )
    db.add(bot_msg)
    db.commit()

    db.refresh(room)
    return room_to_response(db, room)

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
def daily_brief(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)

    # Grab the last N messages for this user across rooms (very simple)
    recent_messages = (
        db.query(MessageORM)
        .filter(MessageORM.sender_id == user.id)
        .order_by(MessageORM.created_at.desc())
        .limit(30)
        .all()
    )

    # Build a tiny text context
    lines = []
    for m in reversed(recent_messages):
        ts = m.created_at.isoformat() if m.created_at else ""
        lines.append(f"[{ts}] ({m.room_id}) {m.content}")
    context_blob = "\n".join(lines) or "No recent activity."

    prompt = dedent(
        f"""
        You are an assistant summarizing this user's recent Parallel activity.

        Recent messages (newest last):
        {context_blob}

        Write a concise daily brief with:
        - 3–5 bullet points about what they worked on
        - 1–3 suggested follow-ups or next steps
        """
    ).strip()

    # Use your configured OpenAI client/model
    completion = openai_client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": "You summarize daily work activity."},
            {"role": "user", "content": prompt},
        ],
    )

    summary = completion.choices[0].message.content.strip()
    return {"summary": summary}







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
    
    # Check if user owns the org
    org = db.query(OrganizationORM).filter(
        OrganizationORM.id == room.org_id,
        OrganizationORM.owner_user_id == current_user.id
    ).first()
    
    if not org:
        raise HTTPException(status_code=403, detail="Not authorized to delete this room")
    
    # Don't allow deleting the "team" room
    if room.name.lower() == "team":
        raise HTTPException(status_code=400, detail="Cannot delete the team room")
    
    # Delete associated records
    db.query(MessageORM).filter(MessageORM.room_id == room_id).delete()
    db.query(MemoryORM).filter(MemoryORM.room_id == room_id).delete()
    db.query(InboxTaskORM).filter(InboxTaskORM.room_id == room_id).delete()
    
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

@api_router.post("/org/invites/generate")
def generate_org_invite(
    email: Optional[str] = None,
    role: Optional[str] = None,
    request: Request = None,
    db: Session = Depends(get_db)
):
    current_user = require_user(request, db)
    
    # Only managers can generate invites
    if not current_user.permissions.get("backend"):
        raise HTTPException(status_code=403, detail="Only managers can generate invites")
    
    # Get manager's org
    org = db.query(OrganizationORM).filter(
        OrganizationORM.owner_user_id == current_user.id
    ).first()
    
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    
    # Generate unique token
    token = secrets.token_urlsafe(16)
    
    # Create invite
    invite = OrgInvite(
        id=str(uuid.uuid4()),
        org_id=org.id,
        email=email or "",
        token=token,
        role=role,
        invited_by_user_id=current_user.id,
        created_at=datetime.now(timezone.utc)
    )
    
    db.add(invite)
    db.commit()
    db.refresh(invite)
    
    return {
        "invite_code": token,
        "org_id": org.id,
        "org_name": org.name,
        "email": email or "Anyone can use this code",
        "role": role
    }



@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)

app.include_router(api_router)
