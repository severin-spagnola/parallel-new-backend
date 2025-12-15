from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text
from config import openai_client
import logging, os
from datetime import datetime, timedelta, timezone

from models import Message as MessageORM

logger = logging.getLogger(__name__)

# Initialize SYNC OpenAI client (import your existing one or create new)
# If you have openai_client elsewhere, import it instead

def generate_embedding(content: str) -> List[float]:
    """
    Generate embedding vector for text content (SYNCHRONOUS).
    Using text-embedding-3-small: $0.02 per 1M tokens
    """
    try:
        response = openai_client.embeddings.create(
            model="text-embedding-3-small",
            input=content[:8000]  # Truncate to model's max length
        )
        return response.data[0].embedding
    except Exception as e:
        logger.error(f"Failed to generate embedding: {e}")
        raise


def get_relevant_context(
    db: Session,
    query: str,
    room_ids: List[str],
    user_id: Optional[str] = None,
    limit: int = 10,
    similarity_threshold: float = 0.7,
    max_age_days: Optional[int] = 90,
) -> List[MessageORM]:
    """
    Retrieve most relevant messages using vector similarity search.
    
    Args:
        db: Database session
        query: User's question/query to search for
        room_id: Limit search to specific room
        user_id: Optional - limit to messages visible to this user
        limit: Max number of results
        similarity_threshold: Minimum cosine similarity (0-1)
        max_age_days: Optional filter to recent history (None disables time filter)
    
    Returns:
        List of relevant messages, ordered by similarity
    """
    try:
        # Generate embedding for the query (SYNCHRONOUS)
        query_embedding = generate_embedding(query)
        
        # Convert to PostgreSQL array format for binding
        # pgvector accepts arrays directly via parameter binding
        embedding_str = '[' + ','.join(map(str, query_embedding)) + ']'
        
        # Build parameterized query (safe from SQL injection)
        # Cast the parameter to vector type on the database side
        time_filter = "AND created_at >= :cutoff" if max_age_days else ""
        sql = text(f"""
            SELECT 
                id,
                room_id,
                chat_instance_id,
                sender_id,
                sender_name,
                role,
                content,
                user_id,
                created_at,
                1 - (embedding <=> CAST(:query_embedding AS vector)) as similarity
            FROM messages
            WHERE 
                room_id = ANY(:room_ids)
                AND embedding IS NOT NULL
                AND 1 - (embedding <=> CAST(:query_embedding AS vector)) > :threshold
                {time_filter}
            ORDER BY similarity DESC
            LIMIT :limit
        """)
        
        # Execute with proper parameter binding
        params = {
            'query_embedding': embedding_str,
            'room_ids': room_ids or [],
            'threshold': similarity_threshold,
            'limit': limit,
        }
        if max_age_days:
            cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
            params['cutoff'] = cutoff

        result = db.execute(sql, params)
        
        rows = result.fetchall()
        
        if not rows:
            logger.debug(f"No relevant messages found for query in rooms {room_ids}")
            return []
        
        # Convert rows back to ORM objects
        message_ids = [row[0] for row in rows]
        messages = db.query(MessageORM).filter(MessageORM.id.in_(message_ids)).all()
        
        # Sort by similarity (preserve order from SQL query)
        id_to_message = {msg.id: msg for msg in messages}
        sorted_messages = [id_to_message[msg_id] for msg_id in message_ids if msg_id in id_to_message]
        
        logger.info(f"RAG retrieved {len(sorted_messages)} relevant messages")
        return sorted_messages
        
    except Exception as e:
        logger.error(f"RAG retrieval failed: {e}")
        # Return empty list on failure - don't break the chat flow
        return []


def build_rag_context(messages: List[MessageORM], current_user_name: str) -> str:
    """
    Format retrieved messages into context for AI prompt.
    """
    if not messages:
        return ""
    
    context_parts = ["=== RELEVANT PAST CONTEXT ==="]
    context_parts.append("(Retrieved from past conversations using semantic search)\n")
    
    for msg in messages:
        timestamp = msg.created_at.strftime("%Y-%m-%d %H:%M")
        context_parts.append(f"[{timestamp}] {msg.sender_name}: {msg.content}")
    
    context_parts.append("\n=== END CONTEXT ===\n")
    
    return "\n".join(context_parts)
