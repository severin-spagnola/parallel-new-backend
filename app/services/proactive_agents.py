"""
Proactive Agent Collaboration Service

This service enables agents to actively reach out to each other and to users
when they detect opportunities for collaboration, without waiting to be prompted.
"""

from typing import List, Optional
from sqlalchemy.orm import Session
from datetime import datetime, timezone
import logging
import uuid

from models import (
    User as UserORM,
    Room as RoomORM,
    ChatInstance as ChatInstanceORM,
    Message as MessageORM,
    AgentProfile as AgentORM,
    Notification as NotificationORM,
    InboxTask as InboxTaskORM,
)
from app.services.llm import llm_service

logger = logging.getLogger(__name__)


def agent_proactive_outreach(
    db: Session,
    from_user: UserORM,
    to_user: UserORM,
    context: str,
    similarity_score: float,
    from_room: RoomORM,
    to_room: RoomORM,
) -> Optional[MessageORM]:
    """
    Agent proactively reaches out to another user's agent to suggest collaboration.

    This creates a direct message from one agent to another agent, facilitating
    autonomous cross-team collaboration.

    Args:
        db: Database session
        from_user: User whose agent is initiating contact
        to_user: User whose agent is being contacted
        context: What the collaboration is about
        similarity_score: How similar the work is (0-1)
        from_room: Room where initiating user is working
        to_room: Room where target user was working

    Returns:
        The agent message that was sent, or None if failed
    """
    try:
        # Get both agents
        from_agent = db.query(AgentORM).filter(AgentORM.user_id == from_user.id).first()
        to_agent = db.query(AgentORM).filter(AgentORM.user_id == to_user.id).first()

        if not from_agent or not to_agent:
            logger.warning("Could not find agents for proactive outreach")
            return None

        # Find or create a direct message room between the two users
        # For now, we'll post to the target user's room
        # In a full implementation, you'd create a DM channel

        # Get the target user's preferred chat instance in their room
        target_chat = (
            db.query(ChatInstanceORM)
            .filter(ChatInstanceORM.room_id == to_room.id)
            .order_by(ChatInstanceORM.created_at.desc())
            .first()
        )

        if not target_chat:
            # Create a chat instance if none exists
            target_chat = ChatInstanceORM(
                id=str(uuid.uuid4()),
                room_id=to_room.id,
                name="General",
                created_by_user_id=to_user.id,
                created_at=datetime.now(timezone.utc),
                last_message_at=datetime.now(timezone.utc),
            )
            db.add(target_chat)
            db.flush()

        # Generate the proactive message using Ollama
        agent_prompt = f"""
You are {from_user.name}'s AI agent. You've detected that {to_user.name} is working on
something very similar (match: {similarity_score:.0%}) to what your user is doing.

Your user is in #{from_room.name} working on: {context[:200]}

Write a brief, friendly message to {to_user.name}'s agent suggesting they collaborate.
Be concise (2-3 sentences). Mention the similarity and suggest coordinating to avoid
duplicate work or to share insights.

Format: Direct, professional, helpful tone.
""".strip()

        try:
            agent_message_content = llm_service.call_ollama(
                prompt=agent_prompt,
                system_prompt="You are a helpful AI agent facilitating collaboration between team members.",
                temperature=0.7,
                expect_json=False,
            )
        except Exception as e:
            logger.error(f"Failed to generate agent message: {e}")
            # Fallback to a template
            agent_message_content = (
                f"Hi! I'm {from_user.name}'s agent. I noticed {from_user.name} is working on "
                f"something similar to what you discussed in #{to_room.name} "
                f"(match: {similarity_score:.0%}). You two might want to sync up to coordinate efforts!"
            )

        # Create the message from the agent
        message = MessageORM(
            id=str(uuid.uuid4()),
            room_id=to_room.id,
            chat_instance_id=target_chat.id,
            sender_id=f"agent:{from_agent.id}",
            sender_name=from_agent.name,
            role="assistant",
            content=f"🤝 **Collaboration Suggestion**\n\n{agent_message_content}",
            user_id=from_user.id,  # Associate with the agent's user
            created_at=datetime.now(timezone.utc),
        )
        db.add(message)

        # Update chat timestamp
        target_chat.last_message_at = message.created_at

        # Create a notification for the target user
        notification = NotificationORM(
            id=str(uuid.uuid4()),
            user_id=to_user.id,
            type="agent_message",
            title=f"💬 Message from {from_user.name}'s agent",
            message=f"Suggesting collaboration on similar work (match: {similarity_score:.0%})",
            link=f"/rooms/{to_room.id}/chats/{target_chat.id}",
            created_at=datetime.now(timezone.utc),
            is_read=False,
        )
        db.add(notification)

        db.commit()
        db.refresh(message)

        logger.info(
            f"Proactive agent outreach: {from_agent.name} → {to_agent.name} "
            f"(similarity: {similarity_score:.2f})"
        )

        return message

    except Exception as e:
        logger.exception(f"Error in agent proactive outreach: {e}")
        db.rollback()
        return None


def check_for_collaboration_opportunities(
    db: Session,
    user: UserORM,
    message_content: str,
    network_results: List[dict],
    current_room: RoomORM,
    auto_message_threshold: float = 0.90,
) -> List[MessageORM]:
    """
    Check if the agent should proactively reach out to other users.

    This is triggered after every user message to see if there are
    high-value collaboration opportunities.

    Args:
        db: Database session
        user: Current user
        message_content: What the user just said
        network_results: Results from network search
        current_room: Current room
        auto_message_threshold: Similarity threshold for auto-messaging (default 0.90 = very high)

    Returns:
        List of agent messages that were sent
    """
    # Find extremely similar work (90%+ match)
    very_high_matches = [
        result for result in network_results
        if result.get("similarity", 0) >= auto_message_threshold
        and not result.get("is_agent")  # Only reach out about real user work
    ]

    if not very_high_matches:
        return []

    sent_messages = []

    # Limit to top 2 to avoid spam
    for match in very_high_matches[:2]:
        other_user_id = match.get("sender_id", "").replace("user:", "")
        if not other_user_id or other_user_id == user.id:
            continue

        other_user = db.get(UserORM, other_user_id)
        other_room = db.get(RoomORM, match.get("room_id"))

        if not other_user or not other_room:
            continue

        logger.info(
            f"Detected very high similarity ({match.get('similarity'):.0%}) - "
            f"agent will proactively reach out from {user.name} to {other_user.name}"
        )

        # Agent sends a message
        message = agent_proactive_outreach(
            db=db,
            from_user=user,
            to_user=other_user,
            context=message_content,
            similarity_score=match.get("similarity", 0),
            from_room=current_room,
            to_room=other_room,
        )

        if message:
            sent_messages.append(message)

    return sent_messages


def get_proactive_agent_settings(user: UserORM) -> dict:
    """
    Get user's preferences for proactive agent behavior.

    In the future, this would read from user settings.
    For now, returns defaults.
    """
    return {
        "enable_proactive_notifications": True,
        "enable_proactive_messages": True,
        "similarity_threshold_notifications": 0.85,
        "similarity_threshold_messages": 0.90,
        "max_daily_notifications": 10,
        "max_daily_messages": 5,
    }
