#!/usr/bin/env python3
"""
Quick test to verify similarity calculation works
"""
import numpy as np
from app.services.rag import generate_embedding

def cosine_similarity(vec1, vec2):
    """Calculate cosine similarity between two vectors"""
    vec1 = np.array(vec1)
    vec2 = np.array(vec2)
    return np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2))

# Test with two similar messages about UX
message1 = "I need help designing the UX of parallelOS, can you help me?"
message2 = "I want to work on the ParallelOS UX, can you help me?"

print("Testing similarity calculation...")
print(f"\nMessage 1: {message1}")
print(f"Message 2: {message2}")

try:
    print("\nGenerating embeddings...")
    emb1 = generate_embedding(message1)
    print(f"✅ Embedding 1 generated: {len(emb1)} dimensions")

    emb2 = generate_embedding(message2)
    print(f"✅ Embedding 2 generated: {len(emb2)} dimensions")

    similarity = cosine_similarity(emb1, emb2)
    print(f"\n🎯 SIMILARITY SCORE: {similarity:.4f} ({similarity*100:.1f}%)")

    if similarity > 0.70:
        print("✅ These messages are VERY similar!")
    elif similarity > 0.50:
        print("✅ These messages are similar")
    else:
        print("❌ These messages are not very similar")

except Exception as e:
    print(f"❌ ERROR: {e}")
    import traceback
    traceback.print_exc()
