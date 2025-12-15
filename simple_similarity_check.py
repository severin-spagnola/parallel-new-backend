"""
SUPER SIMPLE similarity check - bypasses all the complex stuff
Runs right after a message is saved
"""
import os
from sqlalchemy.orm import Session
from app.services.rag import generate_embedding
import numpy as np


def cosine_similarity(vec1, vec2):
    """Calculate cosine similarity between two vectors"""
    vec1 = np.array(vec1)
    vec2 = np.array(vec2)
    return np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))


def simple_check_all_messages(db: Session, current_user_id: str, current_message: str, org_id: str):
    """
    DEAD SIMPLE: Compare current message to ALL past messages
    No fancy network search, no embeddings column - just raw comparison
    """
    from models import Message as MessageORM

    threshold = float(os.getenv("AGENT_NETWORK_NOTIFICATION_THRESHOLD", "0.0"))

    print(f"\n{'🔥'*40}")
    print(f"SIMPLE SIMILARITY CHECK STARTING")
    print(f"{'🔥'*40}")
    print(f"Current message: '{current_message}'")
    print(f"Current user: {current_user_id}")
    print(f"Threshold: {threshold}")
    print(f"\n")

    # Get ALL messages from other users in this org
    from models import User as UserORM, Room as RoomORM

    # Get all other users in the org
    other_users = db.query(UserORM).filter(
        UserORM.org_id == org_id,
        UserORM.id != current_user_id
    ).all()

    print(f"Found {len(other_users)} other users in org")

    if not other_users:
        print(f"❌ NO OTHER USERS - Can't compare!")
        return

    other_user_ids = [u.id for u in other_users]

    # Get ALL their messages
    all_messages = db.query(MessageORM).filter(
        MessageORM.user_id.in_(other_user_ids),
        MessageORM.role == "user"  # Only user messages, not agent responses
    ).order_by(MessageORM.created_at.desc()).limit(50).all()  # Last 50 messages

    print(f"Found {len(all_messages)} messages from other users")
    print(f"\n")

    if not all_messages:
        print(f"❌ NO MESSAGES FROM OTHER USERS")
        return

    # Generate embedding for current message
    try:
        current_embedding = generate_embedding(current_message)
        print(f"✅ Generated embedding for current message")
    except Exception as e:
        print(f"❌ Failed to generate embedding: {e}")
        return

    # Compare to each message
    matches = []

    for i, msg in enumerate(all_messages):
        print(f"\nComparing to message {i+1}/{len(all_messages)}")
        print(f"  Content: '{msg.content[:60]}...'")
        print(f"  From: user {msg.user_id}")

        try:
            # Generate embedding for this message
            other_embedding = generate_embedding(msg.content)

            # Calculate similarity
            similarity = cosine_similarity(current_embedding, other_embedding)

            print(f"  Similarity: {similarity:.4f} ({similarity*100:.1f}%)")

            if similarity >= threshold:
                print(f"  ✅ ABOVE THRESHOLD!")
                matches.append({
                    'message': msg,
                    'similarity': similarity
                })
            else:
                print(f"  ❌ Below threshold")

        except Exception as e:
            print(f"  ❌ Error: {e}")
            continue

    print(f"\n{'='*80}")
    print(f"RESULTS: Found {len(matches)} matches above threshold {threshold}")
    print(f"{'='*80}")

    if matches:
        # Sort by similarity
        matches.sort(key=lambda x: x['similarity'], reverse=True)

        print(f"\n🎉 TOP MATCHES:")
        for i, match in enumerate(matches[:5]):
            msg = match['message']
            sim = match['similarity']
            print(f"\n  Match #{i+1}:")
            print(f"    Similarity: {sim:.4f} ({sim*100:.1f}%)")
            print(f"    From user: {msg.user_id}")
            print(f"    Content: '{msg.content}'")

        # SPAM LOGS AS REQUESTED
        for _ in range(200):
            print(f"🚨🚨🚨 MATCH FOUND! Similarity: {matches[0]['similarity']:.2f} 🚨🚨🚨")

        return matches
    else:
        print(f"\n❌ NO MATCHES FOUND")
        return []
