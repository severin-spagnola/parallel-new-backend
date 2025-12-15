# Agent Network Threshold Configuration

## Environment Variables

All agent network thresholds are now configurable via `.env` file!

### Current Settings (in `.env`)

```bash
# Agent Network Thresholds (0.0 to 1.0)
AGENT_NETWORK_SEARCH_THRESHOLD=0.10        # Min similarity for network search (default: 0.65)
AGENT_NETWORK_CITATION_THRESHOLD=0.10      # Min similarity to cite in response (default: 0.65)
AGENT_NETWORK_MESSAGE_THRESHOLD=0.10       # Min similarity to send auto-message (default: 0.80)
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.10  # Min similarity to send notifications (default: 0.85)
```

**Current values (0.10) = VERY LOW for testing!**
This means almost any message will trigger all features.

## What Each Threshold Does

### 1. AGENT_NETWORK_SEARCH_THRESHOLD
**What it controls:** Minimum similarity to include results in network search

**Examples:**
- `0.10` = Almost everything matches (testing mode) ✅ **CURRENT**
- `0.50` = Somewhat related topics
- `0.65` = Related topics (default for production)
- `0.80` = Very similar topics

### 2. AGENT_NETWORK_CITATION_THRESHOLD
**What it controls:** Minimum similarity for agent to cite work in response

**Currently not used** (future feature - would filter what gets cited)

### 3. AGENT_NETWORK_MESSAGE_THRESHOLD
**What it controls:** Minimum similarity to trigger automatic agent messages

**Examples:**
- `0.10` = Agents message on almost anything ✅ **CURRENT**
- `0.70` = Agents message on related work
- `0.80` = Agents message on very similar work (default)
- `0.90` = Agents message only on nearly identical work

### 4. AGENT_NETWORK_NOTIFICATION_THRESHOLD
**What it controls:** Minimum similarity to send notifications + create tasks

**Examples:**
- `0.10` = Notify on almost anything ✅ **CURRENT**
- `0.75` = Notify on similar work
- `0.85` = Notify on very similar work (default)
- `0.95` = Notify only on nearly identical work

## Testing vs Production

### For Testing (Current)
```bash
AGENT_NETWORK_SEARCH_THRESHOLD=0.10
AGENT_NETWORK_MESSAGE_THRESHOLD=0.10
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.10
```
**Result:** Everything triggers! Great for seeing if features work.

### For Production (Recommended)
```bash
AGENT_NETWORK_SEARCH_THRESHOLD=0.65
AGENT_NETWORK_MESSAGE_THRESHOLD=0.80
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.85
```
**Result:** Only meaningful similarities trigger features.

### Conservative (Less Noise)
```bash
AGENT_NETWORK_SEARCH_THRESHOLD=0.70
AGENT_NETWORK_MESSAGE_THRESHOLD=0.85
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.90
```
**Result:** Only very high similarities trigger.

## How to Change

1. **Edit `.env` file:**
   ```bash
   nano .env
   ```

2. **Change the values:**
   ```bash
   AGENT_NETWORK_MESSAGE_THRESHOLD=0.75  # Example: 75% similarity
   ```

3. **Restart backend:**
   ```bash
   # Stop current server (Ctrl+C)
   uvicorn main:app --reload
   ```

4. **Test immediately** - changes take effect on restart!

## Understanding Similarity Scores

Similarity is calculated using cosine similarity of embeddings (0.0 to 1.0):

| Score | Meaning | Example |
|-------|---------|---------|
| 0.95+ | Nearly identical | "How do I auth?" vs "How to authenticate?" |
| 0.85-0.94 | Very similar | "JWT authentication" vs "Auth with tokens" |
| 0.70-0.84 | Similar topics | "User login" vs "Authentication system" |
| 0.50-0.69 | Related topics | "UX design" vs "Frontend development" |
| 0.30-0.49 | Loosely related | "Design" vs "Engineering" |
| 0.10-0.29 | Barely related | "UX" vs "Database" |
| 0.00-0.09 | Unrelated | "Authentication" vs "Coffee" |

## Your UX Test Case

**Messages:**
- "I need help designing the UX of parallelOS, can you help me?"
- "I want to work on the ParallelOS UX, can you help me?"

**Estimated similarity:** ~0.75-0.85 (75-85%)

**With current thresholds (0.10):**
- ✅ Network search finds it
- ✅ Auto-message sent
- ✅ Notifications sent
- ✅ Tasks created

**With production thresholds:**
- ✅ Network search finds it (0.75 > 0.65)
- ❌ Auto-message (0.75 < 0.80) - just below threshold
- ❌ Notifications (0.75 < 0.85) - just below threshold

**Recommendation for your case:**
```bash
AGENT_NETWORK_MESSAGE_THRESHOLD=0.70    # Lower to catch your UX messages
AGENT_NETWORK_NOTIFICATION_THRESHOLD=0.70
```

## Quick Reference

### See What Threshold Triggered
Check logs:
```bash
tail -f logs/parallel-backend.log | grep -E "similarity|Proactive|Network"
```

You'll see:
```
Network search found 1 results
  Result 1: similarity=0.78, sender=User A, room=design
Proactive collaboration: Found 1 highly similar work items  ← Notifications triggered
Agent sent 1 proactive collaboration messages  ← Auto-message triggered
```

### Adjust on the Fly

1. See similarity score in logs
2. Adjust thresholds accordingly
3. Restart backend
4. Test again!

## Defaults (No .env Values)

If you don't set these in `.env`, the code uses these defaults:

```python
AGENT_NETWORK_SEARCH_THRESHOLD = 0.65
AGENT_NETWORK_MESSAGE_THRESHOLD = 0.80
AGENT_NETWORK_NOTIFICATION_THRESHOLD = 0.85
```

---

**Your current settings (0.10) should trigger on EVERYTHING for testing!** 🎯
