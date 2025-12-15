# Testing Guide: Agent Network Similarity Detection

## ✅ VERIFIED: Similarity Detection is Working!

The test confirms that similarity calculation works perfectly:
- **Test Messages:**
  - "I need help designing the UX of parallelOS, can you help me?"
  - "I want to work on the ParallelOS UX, can you help me?"
- **Similarity Score:** 87.9% ✅

## Current Configuration

### Thresholds (in .env)
```bash
AGENT_NETWORK_SEARCH_THRESHOLD=0.0        # Will match EVERYTHING
AGENT_NETWORK_CITATION_THRESHOLD=0.0      # Will match EVERYTHING
AGENT_NETWORK_MESSAGE_THRESHOLD=0.0       # Will match EVERYTHING
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.0  # Will match EVERYTHING
```

**With 0.0 thresholds, ANY similarity (even 1%) will trigger all features!**

## How to Test

### Step 1: Ensure NumPy is Installed
```bash
./venv/bin/pip install numpy
```

### Step 2: Start the Backend
```bash
./venv/bin/python -m uvicorn main:app --reload
```

**IMPORTANT:** You MUST use `./venv/bin/python` to run the backend so it has access to numpy!

### Step 3: Send Test Messages

**From User 1's account:**
1. Login to frontend
2. Send message: "I need help designing the UX of parallelOS, can you help me?"
3. Watch the backend console output

**From User 2's account:**
1. Login to frontend (different user, SAME organization)
2. Send message: "I want to work on the ParallelOS UX, can you help me?"
3. Watch the backend console output

### What You Should See in Console

When User 2 sends their message, you'll see:

```
================================================================================
🔥 NEW MESSAGE FROM USER: [User 2 name]
🔥 CONTENT: 'I want to work on the ParallelOS UX, can you help me?'
🔥 USER ID: [user_id]
🔥 ORG ID: [org_id]
================================================================================

✅ Generated embedding: 1536 dimensions
✅ Saved embedding to database for message [message_id]

********************************************************************************
RUNNING SIMPLE BRUTE FORCE SIMILARITY CHECK
********************************************************************************

🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥
SIMPLE SIMILARITY CHECK STARTING
🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥🔥
Current message: 'I want to work on the ParallelOS UX, can you help me?'
Current user: [user_2_id]
Threshold: 0.0

Found 1 other users in org

Found 1 messages from other users

Comparing to message 1/1
  Content: 'I need help designing the UX of parallelOS, can you ...'
  From: user [user_1_id]
  Similarity: 0.8786 (87.9%)
  ✅ ABOVE THRESHOLD!

================================================================================
RESULTS: Found 1 matches above threshold 0.0
================================================================================

🎉 TOP MATCHES:

  Match #1:
    Similarity: 0.8786 (87.9%)
    From user: [user_1_id]
    Content: 'I need help designing the UX of parallelOS, can you help me?'

🚨🚨🚨 MATCH FOUND! Similarity: 0.88 🚨🚨🚨
🚨🚨🚨 MATCH FOUND! Similarity: 0.88 🚨🚨🚨
🚨🚨🚨 MATCH FOUND! Similarity: 0.88 🚨🚨🚨
... (repeats 200 times!)
```

### What Should Happen

With 87.9% similarity and 0.0 threshold, this should trigger:

1. ✅ **Network Search** - Finds the similar message
2. ✅ **Brute Force Check** - Compares all messages and logs 200x spam
3. ✅ **Agent Response** - Mentions the similar work in response
4. ✅ **Notifications** - Creates bidirectional notifications for both users
5. ✅ **Tasks** - Adds collaboration tasks to both users' inboxes

## Troubleshooting

### Issue: "No other users in org"
**Solution:** Make sure both users are in the SAME organization (same `org_id`)

### Issue: "No messages from other users"
**Solution:** Make sure User 1 sent their message BEFORE User 2 sends theirs

### Issue: "ModuleNotFoundError: No module named 'numpy'"
**Solution:** Install numpy: `./venv/bin/pip install numpy`

### Issue: Still no matches
**Debug steps:**
1. Check that both users have same `org_id`
2. Check that messages are being saved with embeddings
3. Look for error messages in console
4. Verify OpenAI API key is set in .env (for embeddings)

### Issue: Backend crashes on startup
**Solution:** Make sure to run with venv Python: `./venv/bin/python -m uvicorn main:app --reload`

## Understanding Similarity Scores

| Score | Meaning |
|-------|---------|
| 95%+ | Nearly identical |
| 85-94% | Very similar (like your UX test case!) |
| 70-84% | Similar topics |
| 50-69% | Related topics |
| 30-49% | Loosely related |
| 10-29% | Barely related |
| 0-9% | Unrelated |

Your test case (87.9%) is in the "Very similar" range - perfect for testing!

## Next Steps

Once you confirm it's working:

1. **Adjust Thresholds for Production**
   ```bash
   AGENT_NETWORK_SEARCH_THRESHOLD=0.65
   AGENT_NETWORK_MESSAGE_THRESHOLD=0.75
   AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.85
   ```

2. **Restart Backend**
   ```bash
   # Stop current server (Ctrl+C)
   ./venv/bin/python -m uvicorn main:app --reload
   ```

3. **Reduce Logging** - Remove the 200x spam once confirmed working

## Quick Test Command

Test similarity calculation without running the full backend:
```bash
./venv/bin/python test_similarity.py
```

This will show you the similarity score between the two UX messages.
