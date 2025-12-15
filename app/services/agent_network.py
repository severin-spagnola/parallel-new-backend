"""
Agent Network Service - Cross-agent collaborative intelligence

This service enables agents to search for and leverage work from other agents
and users across the entire organization, creating a collaborative agent network.
"""

from typing import List, Optional, Dict, Any, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import text, and_, or_
from datetime import datetime, timedelta, timezone
import logging
import numpy as np

from models import Message as MessageORM, Room as RoomORM, User as UserORM
from app.services.rag import generate_embedding

logger = logging.getLogger(__name__)


def search_agent_network(
    db: Session,
    query: str,
    current_user_id: str,
    org_id: str,
    limit: int = 20,
    similarity_threshold: float = 0.65,
    max_age_days: Optional[int] = 30,
    include_all_rooms: bool = True  # For demo: search across all rooms
) -> List[Dict[str, Any]]:
    """
    Search across all agents and users in the organization for relevant work.

    This is the core of the agent network - it allows each agent to discover
    what other agents and users are working on, discussing, and solving.

    Args:
        db: Database session
        query: Current user's query/context to search for
        current_user_id: User making the query (for filtering self)
        org_id: Organization scope
        limit: Max number of results
        similarity_threshold: Minimum cosine similarity (0-1)
        max_age_days: How far back to search
        include_all_rooms: If True, search all org rooms (demo mode)

    Returns:
        List of relevant messages with metadata including:
        - content: Message text
        - sender_name: Who said it
        - room_name: Where it was said
        - similarity: Relevance score
        - created_at: When it was said
        - is_agent: Whether sender was an agent
    """
    try:
        logger.info(
            "[agent-network] search start org=%s user=%s limit=%s threshold=%.3f max_age_days=%s include_all_rooms=%s",
            org_id, current_user_id, limit, similarity_threshold, max_age_days, include_all_rooms,
        )

        # Generate embedding for the query
        query_embedding = generate_embedding(query)
        q_vec = np.array(query_embedding, dtype=float)
        logger.debug("[agent-network] query embedding len=%s", len(query_embedding))

        # Time window
        cutoff = None
        if max_age_days:
            cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)

        # Build candidate set via ORM to avoid pgvector/SQLite differences
        candidate_limit = max(limit * 8, 100)  # grab a wider net, then filter in Python
        q = (
            db.query(
                MessageORM.id,
                MessageORM.content,
                MessageORM.sender_name,
                MessageORM.sender_id,
                MessageORM.role,
                MessageORM.created_at,
                MessageORM.embedding,
                RoomORM.name.label("room_name"),
                RoomORM.id.label("room_id"),
            )
            .join(RoomORM, MessageORM.room_id == RoomORM.id)
            .filter(
                RoomORM.org_id == org_id,
                MessageORM.embedding.isnot(None),
                MessageORM.user_id != current_user_id,
            )
        )

        if cutoff:
            q = q.filter(MessageORM.created_at >= cutoff)

        q = q.order_by(MessageORM.created_at.desc()).limit(candidate_limit)
        rows = q.all()

        logger.info(
            "[agent-network] candidates fetched: %d (org=%s, cutoff=%s)",
            len(rows), org_id, cutoff.isoformat() if cutoff else "none",
        )

        if not rows:
            logger.warning(
                "[agent-network] no candidate messages found (org=%s, user=%s); check embeddings/org_id data",
                org_id, current_user_id,
            )
            return []

        # Compute cosine similarity in Python to support both pg + sqlite
        def cosine(a: np.ndarray, b: np.ndarray) -> float:
            denom = np.linalg.norm(a) * np.linalg.norm(b)
            if denom == 0:
                return 0.0
            return float(np.dot(a, b) / denom)

        matches: List[Tuple[float, Dict[str, Any]]] = []
        skipped = 0
        for row in rows:
            emb = row[6]
            if not emb:
                skipped += 1
                continue
            try:
                v = np.array(emb, dtype=float)
                sim = cosine(q_vec, v)
            except Exception as exc:
                skipped += 1
                logger.debug("[agent-network] skip row=%s due to embedding error: %s", row[0], exc)
                continue

            if sim >= similarity_threshold:
                is_agent = row[3].startswith("agent:") if row[3] else False
                matches.append((
                    sim,
                    {
                        "id": row[0],
                        "content": row[1],
                        "sender_name": row[2],
                        "sender_id": row[3],
                        "role": row[4],
                        "created_at": row[5],
                        "room_name": row[7],
                        "room_id": row[8],
                        "similarity": sim,
                        "is_agent": is_agent,
                        "source_type": "agent" if is_agent else "user",
                    },
                ))

        if skipped:
            logger.info("[agent-network] skipped %d rows lacking usable embeddings", skipped)

        if not matches:
            logger.info(
                "[agent-network] no matches >= threshold %.3f from %d candidates (org=%s)",
                similarity_threshold, len(rows), org_id,
            )
            return []

        # Sort by similarity desc and trim
        matches.sort(key=lambda tup: tup[0], reverse=True)
        top = [m[1] for m in matches[:limit]]
        logger.info(
            "[agent-network] returning %d/%d matches (top sim=%.4f)",
            len(top), len(matches), matches[0][0] if matches else 0.0,
        )
        return top

    except Exception as e:
        logger.error(f"Agent network search failed: {e}", exc_info=True)
        return []


def build_network_context_prompt(
    network_results: List[Dict[str, Any]],
    max_items: int = 10
) -> str:
    """
    Format agent network search results into a prompt section.

    This creates a structured context block that shows the agent what
    other agents and users in the organization have been working on
    that's relevant to the current query.
    """
    if not network_results:
        return ""

    # Limit to most relevant items
    items = network_results[:max_items]

    context_parts = [
        "=== RELEVANT WORK FROM YOUR ORGANIZATION'S AGENT NETWORK ===",
        "(Your agent network has found relevant discussions and work from colleagues)",
        ""
    ]

    for item in items:
        timestamp = item["created_at"].strftime("%Y-%m-%d %H:%M")
        source_type = "🤖 Agent" if item["is_agent"] else "👤 User"
        room = item["room_name"]
        sender = item["sender_name"]
        content = item["content"]
        similarity = item["similarity"]

        context_parts.append(
            f"[{timestamp}] {source_type} {sender} in #{room} (relevance: {similarity:.2f}):\n"
            f'"{content}"\n'
        )

    context_parts.append("=== END NETWORK CONTEXT ===\n")

    instructions = (
        "You have access to relevant work from other agents and users in your organization. "
        "When this context is helpful, reference it naturally and cite the source "
        "(e.g., 'Based on what Sarah discussed in #engineering...', "
        "'Your colleague's agent mentioned in #marketing...'). "
        "Only use this context when it's genuinely relevant to the user's query.\n"
    )

    return instructions + "\n".join(context_parts)


def get_network_insights_summary(
    db: Session,
    org_id: str,
    time_window_hours: int = 24
) -> Dict[str, Any]:
    """
    Get a high-level summary of recent activity across the agent network.

    This can be used for daily briefs or activity feeds to show what
    the entire organization's agent network has been working on.
    """
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=time_window_hours)

        # Count messages by agents vs users
        sql = text("""
            SELECT
                COUNT(*) as total_messages,
                COUNT(CASE WHEN m.sender_id LIKE 'agent:%' THEN 1 END) as agent_messages,
                COUNT(CASE WHEN m.sender_id LIKE 'user:%' THEN 1 END) as user_messages,
                COUNT(DISTINCT m.room_id) as active_rooms,
                COUNT(DISTINCT m.user_id) as active_users
            FROM messages m
            JOIN rooms r ON m.room_id = r.id
            WHERE
                r.org_id = :org_id
                AND m.created_at >= :cutoff
        """)

        result = db.execute(sql, {"org_id": org_id, "cutoff": cutoff})
        row = result.fetchone()

        return {
            "total_messages": row[0] or 0,
            "agent_messages": row[1] or 0,
            "user_messages": row[2] or 0,
            "active_rooms": row[3] or 0,
            "active_users": row[4] or 0,
            "time_window_hours": time_window_hours
        }

    except Exception as e:
        logger.error(f"Failed to get network insights: {e}")
        return {
            "error": str(e),
            "time_window_hours": time_window_hours
        }


def find_related_agents_working_on_similar_tasks(
    db: Session,
    query: str,
    org_id: str,
    current_user_id: str,
    limit: int = 5
) -> List[Dict[str, Any]]:
    """
    Find other agents in the org that are working on similar topics.

    This enables agent-to-agent collaboration recommendations.
    """
    try:
        query_embedding = generate_embedding(query)
        embedding_str = '[' + ','.join(map(str, query_embedding)) + ']'

        # Find agents with recent high-similarity messages
        sql = text("""
            SELECT
                m.sender_id,
                m.sender_name,
                COUNT(*) as relevant_message_count,
                MAX(1 - (m.embedding <=> CAST(:query_embedding AS vector))) as max_similarity,
                MAX(m.created_at) as last_active
            FROM messages m
            JOIN rooms r ON m.room_id = r.id
            WHERE
                r.org_id = :org_id
                AND m.sender_id LIKE 'agent:%'
                AND m.user_id != :current_user_id
                AND m.embedding IS NOT NULL
                AND 1 - (m.embedding <=> CAST(:query_embedding AS vector)) > 0.6
                AND m.created_at >= NOW() - INTERVAL '7 days'
            GROUP BY m.sender_id, m.sender_name
            ORDER BY max_similarity DESC, relevant_message_count DESC
            LIMIT :limit
        """)

        result = db.execute(sql, {
            'query_embedding': embedding_str,
            'org_id': org_id,
            'current_user_id': current_user_id,
            'limit': limit
        })

        rows = result.fetchall()

        related_agents = []
        for row in rows:
            related_agents.append({
                "agent_id": row[0],
                "agent_name": row[1],
                "relevant_message_count": row[2],
                "max_similarity": float(row[3]),
                "last_active": row[4]
            })

        return related_agents

    except Exception as e:
        logger.error(f"Failed to find related agents: {e}")
        return []
