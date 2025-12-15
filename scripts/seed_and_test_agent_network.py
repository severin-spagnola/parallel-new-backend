"""
Quick dev helper to seed two users with similar messages and verify that
agent network similarity search returns matches locally.

Usage:
    DATABASE_URL=postgresql+psycopg2://parallel:parallel@localhost:5433/parallel \\
    ./venv/bin/python scripts/seed_and_test_agent_network.py
"""

import os
import uuid
import pathlib
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv
from passlib.context import CryptContext
from sqlalchemy.orm import Session

# Ensure project root on path
ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from database import SessionLocal, engine, Base
from models import (
    User,
    UserCredential,
    Organization,
    Room,
    ChatInstance,
    Message,
)
from app.services.agent_network import search_agent_network
from app.services.rag import generate_embedding

load_dotenv()

pwd_context = CryptContext(schemes=["bcrypt_sha256", "bcrypt"], deprecated="auto")


def ensure_seed_data(db: Session):
    """
    Create a simple org with two users, a room, and two similar messages
    (with embeddings) so the network search has something to find.
    """
    org = db.query(Organization).first()
    if not org:
        org = Organization(
            id=str(uuid.uuid4()),
            name="Dev Org",
            invite_code="local-dev",
            created_at=datetime.now(timezone.utc),
        )
        db.add(org)
        db.flush()

    def ensure_user(email: str, name: str):
        user = db.query(User).filter(User.email == email).first()
        if not user:
            user = User(
                id=str(uuid.uuid4()),
                email=email,
                name=name,
                role="Member",
                org_id=org.id,
                created_at=datetime.now(timezone.utc),
            )
            cred = UserCredential(
                user_id=user.id,
                password_hash=pwd_context.hash("password123"),
                created_at=datetime.now(timezone.utc),
            )
            db.add(user)
            db.add(cred)
            db.flush()
        return user

    alice = ensure_user("alice@example.com", "Alice")
    bob = ensure_user("bob@example.com", "Bob")

    room = db.query(Room).filter(Room.org_id == org.id).first()
    if not room:
        room = Room(
            id=str(uuid.uuid4()),
            org_id=org.id,
            name="team",
            project_summary="",
            memory_summary="",
            created_at=datetime.now(timezone.utc),
        )
        db.add(room)
        db.flush()

    chat = db.query(ChatInstance).filter(ChatInstance.room_id == room.id).first()
    if not chat:
        chat = ChatInstance(
            id=str(uuid.uuid4()),
            room_id=room.id,
            name="default",
            created_at=datetime.now(timezone.utc),
        )
        db.add(chat)
        db.flush()

    def ensure_message(user: User, content: str):
        msg = (
            db.query(Message)
            .filter(Message.user_id == user.id, Message.content == content)
            .first()
        )
        if not msg:
            embedding = generate_embedding(content)
            msg = Message(
                id=str(uuid.uuid4()),
                room_id=room.id,
                chat_instance_id=chat.id,
                sender_id=f"user:{user.id}",
                sender_name=user.name,
                role="user",
                content=content,
                user_id=user.id,
                embedding=embedding,
                created_at=datetime.now(timezone.utc),
            )
            db.add(msg)
        return msg

    ensure_message(alice, "I'm working on the ParallelOS UX flows and need design support.")
    ensure_message(bob, "I need help designing the UX for the new ParallelOS workspace experience.")

    db.commit()
    return org, alice, bob, room


def main():
    print("Ensuring schema exists...")
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        org, alice, bob, room = ensure_seed_data(db)
        print(f"Seeded org {org.id} with users {alice.email}, {bob.email} in room {room.name}")

        print("\nRunning agent network search for Alice's query (should find Bob's msg)...")
        results = search_agent_network(
            db=db,
            query="I want to work on the ParallelOS UX and need design help.",
            current_user_id=alice.id,
            org_id=org.id,
            limit=5,
            similarity_threshold=0.0,
            max_age_days=365,
        )
        print(f"Results: {len(results)}")
        for r in results:
            print(f"- sim={r['similarity']:.3f} from {r['sender_name']} in #{r['room_name']}: {r['content'][:80]}...")

    finally:
        db.close()


if __name__ == "__main__":
    main()
