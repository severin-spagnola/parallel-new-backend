#!/usr/bin/env python3
"""
Debug script to test similarity between two messages

Usage:
  python debug_similarity.py "message 1" "message 2"
"""

import sys
from app.services.rag import generate_embedding
import numpy as np


def cosine_similarity(vec1, vec2):
    """Calculate cosine similarity between two vectors"""
    vec1 = np.array(vec1)
    vec2 = np.array(vec2)
    return np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))


def main():
    if len(sys.argv) < 3:
        print("Usage: python debug_similarity.py 'message 1' 'message 2'")
        print("\nExample:")
        print('  python debug_similarity.py "I need help with UX design" "I want to work on UX"')
        sys.exit(1)

    msg1 = sys.argv[1]
    msg2 = sys.argv[2]

    print("\n" + "=" * 60)
    print("  SIMILARITY CHECKER")
    print("=" * 60)

    print(f"\nMessage 1: {msg1}")
    print(f"Message 2: {msg2}")

    print("\n📊 Generating embeddings...")

    try:
        emb1 = generate_embedding(msg1)
        print(f"✅ Embedding 1: {len(emb1)} dimensions")

        emb2 = generate_embedding(msg2)
        print(f"✅ Embedding 2: {len(emb2)} dimensions")

        similarity = cosine_similarity(emb1, emb2)

        print("\n" + "=" * 60)
        print(f"  SIMILARITY SCORE: {similarity:.4f} ({similarity*100:.2f}%)")
        print("=" * 60)

        print("\n📈 Threshold Analysis:")
        print(f"  {'✅' if similarity >= 0.65 else '❌'} Citation threshold (0.65): Agent will cite in response")
        print(f"  {'✅' if similarity >= 0.85 else '❌'} Notification threshold (0.85): Notifications sent")
        print(f"  {'✅' if similarity >= 0.80 else '❌'} Auto-message threshold (0.80): Agent sends message")

        print("\n💡 What will happen:")
        if similarity >= 0.80:
            print("  🚀 ALL FEATURES TRIGGERED!")
            print("     - Agent cites similar work")
            print("     - Notifications sent to both users")
            print("     - Tasks created")
            print("     - Agent messages sent automatically")
        elif similarity >= 0.85:
            print("  🔔 NOTIFICATIONS ONLY")
            print("     - Agent cites similar work")
            print("     - Notifications sent to both users")
            print("     - Tasks created")
            print("     - No auto-messaging (similarity < 0.90)")
        elif similarity >= 0.65:
            print("  📝 CITATION ONLY")
            print("     - Agent will mention similar work in response")
            print("     - No notifications or auto-messaging")
        else:
            print("  ❌ NO PROACTIVE FEATURES")
            print("     - Similarity too low")
            print("     - Agent will respond normally without citing this work")

        print("\n")

    except Exception as e:
        print(f"\n❌ Error: {e}")
        print("\nMake sure:")
        print("  - OpenAI API key is set (OPENAI_API_KEY)")
        print("  - You're in the project directory")
        sys.exit(1)


if __name__ == "__main__":
    main()
