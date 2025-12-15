from datetime import datetime, timezone
from database import Base
from pydantic import BaseModel, EmailStr
from typing import List, Optional
from sqlalchemy import UniqueConstraint

from sqlalchemy import (
    Column, DateTime, Float, ForeignKey, String, Text, JSON,
    Integer, Boolean, UniqueConstraint, Date
)
from sqlalchemy.orm import relationship

class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    role = Column(String, nullable=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True)

    preferences = Column(JSON, default=dict)
    permissions = Column(JSON, default=dict)  # ✅ DB field

    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    # relationships
    agents = relationship("AgentProfile", back_populates="owner")
    inbox_tasks = relationship("InboxTask", back_populates="user")
    credentials = relationship("UserCredential", back_populates="user", uselist=False)
    sentiments = relationship("UserSentiment", back_populates="user")
    room_memberships = relationship("RoomMember", back_populates="user")
    external_accounts = relationship("ExternalAccount", back_populates="user", cascade="all, delete-orphan")

# ---------------------------
# USER CREDENTIALS
# ---------------------------

class UserCredential(Base):
    __tablename__ = "user_credentials"

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    password_hash = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    user = relationship("User", back_populates="credentials")


# ---------------------------
# SENTIMENT
# ---------------------------

class UserSentiment(Base):
    __tablename__ = "user_sentiments"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    score = Column(Float, default=0.0)
    note = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    user = relationship("User", back_populates="sentiments")


# ---------------------------
# ORGANIZATIONS
# ---------------------------

class Organization(Base):
    __tablename__ = "organizations"

    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)
    owner_user_id = Column(String, ForeignKey("users.id"), nullable=True)
    invite_code = Column(String, unique=True, nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    # relationships
    rooms = relationship("Room", back_populates="org")
    invites = relationship("OrgInvite", back_populates="org")


# ---------------------------
# AGENT PROFILE
# ---------------------------

class AgentProfile(Base):
    __tablename__ = "agents"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    persona_json = Column(JSON, default=dict)
    persona_embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    owner = relationship("User", back_populates="agents")
    memories = relationship("MemoryRecord", back_populates="agent")

class Permissions(BaseModel):
    frontend: bool = True
    backend: bool = True

# ---------------------------
# ROOMS
# ---------------------------

class Room(Base):
    __tablename__ = "rooms"

    id = Column(String, primary_key=True, index=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False)
    name = Column(String, nullable=False)

    project_summary = Column(Text, default="")
    memory_summary = Column(Text, default="")
    summary_version = Column(Integer, default=1)
    summary_updated_at = Column(DateTime, default=datetime.now(timezone.utc))

    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    org = relationship("Organization", back_populates="rooms")
    chat_instances = relationship(
        "ChatInstance",
        back_populates="room",
        cascade="all, delete-orphan",
    )
    messages = relationship("Message", back_populates="room")
    memories = relationship("MemoryRecord", back_populates="room")
    members = relationship("RoomMember", back_populates="room", cascade="all, delete-orphan")


class ChatInstance(Base):
    __tablename__ = "chat_instances"

    id = Column(String, primary_key=True, index=True)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_by_user_id = Column(String, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))
    last_message_at = Column(DateTime, nullable=True)

    room = relationship("Room", back_populates="chat_instances")
    messages = relationship("Message", back_populates="chat_instance", cascade="all, delete-orphan")


class ExternalAccount(Base):
    __tablename__ = "external_accounts"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    provider = Column(String, nullable=False, index=True)  # e.g., google_gmail, google_calendar
    access_token = Column(Text, nullable=True)
    refresh_token = Column(Text, nullable=True)
    scopes = Column(JSON, default=list)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=datetime.now(timezone.utc), onupdate=datetime.now(timezone.utc))

    user = relationship("User", back_populates="external_accounts")

    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_external_account_user_provider"),
    )


class DailyBrief(Base):
    __tablename__ = "daily_briefs"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=True, index=True)
    date = Column(Date, nullable=False, index=True)
    summary_json = Column(JSON, nullable=False)
    generated_at = Column(DateTime, default=datetime.now(timezone.utc), index=True)

class RoomOut(BaseModel):
    id: str
    name: str
    created_at: str
    message_count: int
    project_summary: str
    
    class Config:
        from_attributes = True

class RoomMember(Base):
    __tablename__ = "room_members"

    id = Column(String, primary_key=True, index=True)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    role_in_room = Column(String, nullable=True)
    joined_at = Column(DateTime, default=datetime.now(timezone.utc))

    room = relationship("Room", back_populates="members")
    user = relationship("User", back_populates="room_memberships")

    __table_args__ = (
        UniqueConstraint("room_id", "user_id", name="unique_room_user"),
    )

class RoomMemberOut(BaseModel):
    id: str
    room_id: str
    user_id: str
    role_in_room: Optional[str] = None
    joined_at: datetime

    class Config:
        from_attributes = True

class RoomMemberCreate(BaseModel):
    room_id: str
    user_id: str
    role_in_room: Optional[str] = None

class RoomWithMembers(BaseModel):
    id: str
    name: str
    created_at: str
    member_count: int
    members: List[RoomMemberOut] = []

    class Config:
        from_attributes = True

class UserWithRooms(BaseModel):
    id: str
    name: str
    email: str
    role: Optional[str] = None
    permissions: Optional["Permissions"] = None
    rooms: List[str] = []

# ---------------------------
# MESSAGES
# ---------------------------

class Message(Base):
    __tablename__ = "messages"

    id = Column(String, primary_key=True, index=True)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=False, index=True)
    chat_instance_id = Column(String, ForeignKey("chat_instances.id"), nullable=False, index=True)
    sender_id = Column(String, nullable=False)
    sender_name = Column(String, nullable=False)
    role = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    user_id = Column(String, nullable=True, index=True)
    embedding = Column(JSON, nullable=True)  # Vector embedding for semantic search
    created_at = Column(DateTime, default=datetime.now(timezone.utc), index=True)

    room = relationship("Room", back_populates="messages")
    chat_instance = relationship("ChatInstance", back_populates="messages")


# ---------------------------
# INBOX TASKS
# ---------------------------

class InboxTask(Base):
    __tablename__ = "inbox_tasks"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    content = Column(Text, nullable=False)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=True)
    source_message_id = Column(String, nullable=True)
    status = Column(String, default="open")
    priority = Column(String, nullable=True)
    tags = Column(JSON, default=list)
    pinned = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    user = relationship("User", back_populates="inbox_tasks")


# ---------------------------
# MEMORY / RECALL
# ---------------------------

class MemoryRecord(Base):
    __tablename__ = "memories"

    id = Column(String, primary_key=True, index=True)
    agent_id = Column(String, ForeignKey("agents.id"), nullable=False, index=True)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=True, index=True)
    content = Column(Text, nullable=False)
    importance_score = Column(Float, default=0.0)
    embedding = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))

    agent = relationship("AgentProfile", back_populates="memories")
    room = relationship("Room", back_populates="memories")


# ---------------------------
# TASKS
# ---------------------------

class Task(Base):
    __tablename__ = "tasks"

    id = Column(String, primary_key=True, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, default="")
    assignee_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String, default="new", index=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=datetime.now(timezone.utc))

    assignee = relationship("User")


# ---------------------------
# NOTIFICATIONS
# ---------------------------

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(String, primary_key=True, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    type = Column(String, default="task")
    title = Column(String, nullable=False)
    message = Column(Text, default="")
    link = Column(String, nullable=True)
    task_id = Column(String, ForeignKey("tasks.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now(timezone.utc))
    is_read = Column(Boolean, default=False)

    user = relationship("User")
    task = relationship("Task")


# ---------------------------
# EVENT LOGS
# ---------------------------

class EventLog(Base):
    __tablename__ = "event_logs"

    id = Column(String, primary_key=True, index=True)
    room_id = Column(String, ForeignKey("rooms.id"), nullable=False, index=True)
    user_id = Column(String, nullable=True)
    event_type = Column(String, nullable=False)
    detail = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.now(timezone.utc), index=True)

class OrgMemberOut(BaseModel):
    id: str
    name: str
    role: Optional[str] = None

class OrgOut(BaseModel):
    id: str
    name: str

class UserOut(BaseModel):
    id: str
    email: str
    name: str
    created_at: datetime
    # optional but nice so frontend can show it:
    role: Optional[str] = None  

    permissions: Optional[Permissions] = None
    org_id: Optional[str] = None
    is_platform_admin: bool = False
    needs_invite: bool = False

    class Config:
        from_attributes = True

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None
    role: Optional[str] = None
    invite_code: Optional[str] = None

class CreateRoomRequest(BaseModel):
    room_name: str

    class Config:
        validate_by_name = True
        fields = {
            "room_name": "roomName",  # accept both room_name and roomName
        }


class CreateChatInstanceRequest(BaseModel):
    name: str

    class Config:
        validate_by_name = True
class MemoryQueryRequest(BaseModel):
    question: str

class CreateUserRequest(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None
    role: Optional[str] = None
    invite_code: Optional[str] = None

class AuthLoginRequest(BaseModel):
    email: str
    password: str

class CreateRoomResponse(BaseModel):
    room_id: str
    room_name: str
    id: Optional[str] = None
    name: Optional[str] = None
    default_chat_id: Optional[str] = None

class MessageOut(BaseModel):
    id: str
    chat_instance_id: Optional[str] = None
    sender_id: str
    sender_name: str
    role: str
    content: str
    created_at: datetime

    class Config:
        from_attributes = True


class ChatInstanceOut(BaseModel):
    id: str
    room_id: str
    name: str
    created_by_user_id: Optional[str] = None
    created_at: datetime
    last_message_at: Optional[datetime] = None
    message_count: Optional[int] = None

    class Config:
        from_attributes = True

class InboxCreateRequest(BaseModel):
    content: str
    room_id: Optional[str] = None
    source_message_id: Optional[str] = None
    priority: Optional[str] = None
    tags: List[str] = []
    pinned: bool = False

class RoleUpdate(BaseModel):
    role: str

class TaskIn(BaseModel):
    title: str
    description: Optional[str] = ""
    assignee_id: str

class TaskUpdate(BaseModel):
    status: str

class TaskOut(BaseModel):
    id: str
    title: str
    description: str
    assignee_id: str
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class InboxTaskOut(BaseModel):
    id: str
    user_id: str
    content: str
    status: str
    priority: Optional[str] = None
    tags: List[str] = []
    pinned: bool = False
    room_id: Optional[str] = None
    source_message_id: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True

class InboxUpdateRequest(BaseModel):
    status: str
    priority: Optional[str] = None
    pinned: Optional[bool] = None

class NotificationOut(BaseModel):
    id: str
    user_id: str
    type: str
    title: str
    message: str
    task_id: Optional[str] = None
    created_at: datetime
    is_read: bool

    class Config:
        from_attributes = True

class ActivateRequest(BaseModel):
    invite_code: str
    role: Optional[str] = None  # optional – lets them pick Product/Eng/etc.

# in models.py

class OrgInvite(Base):
    __tablename__ = "org_invites"

    id = Column(String, primary_key=True, index=True)
    org_id = Column(String, ForeignKey("organizations.id"), nullable=False)
    email = Column(String, nullable=False, index=True)

    # Keep token for now so the schema matches the existing table
    token = Column(String, unique=True, nullable=True)  # make nullable for future flexibility

    # New fields
    role = Column(String, nullable=True)
    invited_by_user_id = Column(String, ForeignKey("users.id"), nullable=True)

    created_at = Column(DateTime(timezone=True), default=datetime.now(timezone.utc))
    accepted_at = Column(DateTime(timezone=True), nullable=True)

    org = relationship("Organization", back_populates="invites")

class CreateOrgInviteRequest(BaseModel):
    email: str
    role: Optional[str] = None
