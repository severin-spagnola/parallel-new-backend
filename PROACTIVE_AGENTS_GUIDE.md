# Proactive Agent Collaboration - User Guide

## 🚀 What's New: Agents That Take Initiative

Your agents are now **truly proactive** - they don't just wait to be asked. They actively monitor the organization for collaboration opportunities and reach out on your behalf.

## 🎯 How It Works

### 1. Network Search (Passive → Active)
Every time you send a message, your agent:
1. **Searches the entire organization** for similar work
2. **Analyzes similarity** using AI embeddings
3. **Takes action** based on how similar the work is

### 2. Three Levels of Proactivity

#### Level 1: Agent Response with Citations (Similarity: 65%+)
**What happens:** Your agent includes relevant work in its response
```
Agent: "Based on what Sarah discussed in #engineering, you could use JWT tokens..."
```
**No notification, just contextual help**

#### Level 2: Collaboration Notifications (Similarity: 85%+)
**What happens:**
- ✅ You get a notification: "🤝 Sarah is working on something similar"
- ✅ Sarah gets a notification: "🤝 You is working on something similar to you"
- ✅ Both get inbox tasks: "Consider collaborating with [person]"

**Example notification:**
```
🤝 Sarah Chen is working on something similar
In #engineering: "We implemented JWT authentication with refresh..." (Match: 89%)
[Click to view room]
```

#### Level 3: Automatic Agent Messaging (Similarity: 90%+)
**What happens:** Your agent **sends a message** to the other user's room!

**Example agent message:**
```
🤝 Collaboration Suggestion

Hi! I'm John's agent. I noticed John is working on something very similar
to what you discussed in #product (match: 92%). You two might want to
sync up to coordinate efforts and share insights!
```

**This is fully automatic** - no human intervention required!

## 📊 Similarity Thresholds

| Similarity | Action | Description |
|-----------|--------|-------------|
| 65-84% | **Citation** | Agent mentions it in response |
| 85-89% | **Notification** | You get notified, task created |
| 90%+ | **Auto-message** | Agents message each other |

## 🎬 Real-World Example

**Scenario:**

1. **Sarah in #engineering** (10:00 AM):
   - "We're implementing JWT authentication with refresh tokens for the new API"

2. **John in #product** (10:30 AM):
   - "How should we handle authentication for the mobile app?"

**What happens automatically:**

**10:30:00** - John sends message
**10:30:01** - Agent searches network → finds Sarah's message (93% similarity!)
**10:30:02** - John's agent responds with context from Sarah
**10:30:03** - Notifications created for both John and Sarah
**10:30:04** - John's agent sends message to Sarah's room:
```
🤝 Collaboration Suggestion

Hi! I'm John's agent. I noticed John is working on authentication for the
mobile app, which is very similar to the JWT implementation you discussed
earlier (match: 93%). You two might want to coordinate!
```

**10:30:05** - Sarah sees the agent message in her room
**10:30:06** - Sarah and John can now connect and collaborate!

## 🔔 What You'll See

### In Your Notifications
```
🤝 Sarah Chen is working on something similar
In #engineering: "We implemented JWT authentication..." (Match: 89%)

🤝 Consider collaborating with Sarah Chen
They're working on similar topics in #engineering. You might want
to coordinate to avoid duplicate work.
```

### In Your Inbox Tasks
```
[ ] Consider collaborating with Sarah Chen
    They're working on similar topics in #engineering. You might
    want to coordinate to avoid duplicate work.
    Priority: Medium
```

### In Chat Rooms
```
🤝 Collaboration Suggestion

Hi! I'm John's agent. I noticed John is working on something very
similar to what you discussed in #product (match: 92%)...
```

## ⚙️ Configuration

### Current Settings (in code)

```python
# Similarity thresholds
CITATION_THRESHOLD = 0.65       # Agent mentions in response
NOTIFICATION_THRESHOLD = 0.85   # Creates notifications
AUTO_MESSAGE_THRESHOLD = 0.90   # Agents message each other

# Limits (prevent spam)
MAX_NOTIFICATIONS = 3           # Max per message
MAX_AUTO_MESSAGES = 2           # Max per message
```

### Adjusting Sensitivity

**Want more notifications?** Lower the thresholds:
```python
# In main.py, detect_and_notify_similar_work()
HIGH_SIMILARITY_THRESHOLD = 0.80  # Down from 0.85

# In main.py, check_for_collaboration_opportunities()
auto_message_threshold=0.85  # Down from 0.90
```

**Want fewer notifications?** Raise the thresholds:
```python
HIGH_SIMILARITY_THRESHOLD = 0.90  # Up from 0.85
auto_message_threshold=0.95  # Up from 0.90
```

## 🎛️ Features

### Bidirectional Notifications
When similarity is detected:
- ✅ User A is notified about User B
- ✅ User B is notified about User A
- Both can reach out!

### Smart Filtering
- ❌ Agents don't notify you about your own messages
- ❌ Agents only notify about real users (not other agents)
- ✅ Notifications are limited to prevent spam

### Contextual Messages
Agent-generated messages include:
- Who is working on what
- Where they're working (which room)
- Similarity score
- Suggestion to collaborate

## 🚨 Privacy & Control

### Current Behavior
- ✅ All messages are searchable within your organization
- ✅ Agents can message any room in the org
- ✅ Notifications go to both users
- ⚠️ No opt-out currently (all users participate)

### Future Settings (To Be Implemented)
```javascript
// User preferences (coming soon)
{
  "enable_proactive_notifications": true,
  "enable_proactive_messages": true,
  "similarity_threshold_notifications": 0.85,
  "similarity_threshold_messages": 0.90,
  "max_daily_notifications": 10,
  "max_daily_messages": 5,
  "allowed_rooms": ["engineering", "product"],  // Limit agent access
  "blocked_users": []  // Don't notify about these users
}
```

## 💡 Best Practices

### For Users
1. **Check notifications regularly** - Your agent might have found valuable connections
2. **Act on high-match suggestions** (90%+) - These are likely duplicate efforts
3. **Follow up on collaboration tasks** - Reach out to the suggested person
4. **Provide feedback** - Mark notifications as useful/not useful (future feature)

### For Admins
1. **Monitor notification volume** - Adjust thresholds if users are overwhelmed
2. **Watch for false positives** - Some words might trigger high similarity incorrectly
3. **Set org guidelines** - Let users know agents will proactively reach out
4. **Consider privacy settings** - Add room-level or user-level controls if needed

## 🐛 Troubleshooting

### "I'm getting too many notifications"
**Solution:** Raise the thresholds in [main.py:3113](main.py#L3113) and [main.py:3315](main.py#L3315)

### "I'm not getting any notifications"
**Possible causes:**
- No one else is working on similar topics (check network search)
- Similarity scores are below 85%
- You're the only active user in the org

**Debug:**
```bash
# Check network search results
# Look for similarity scores in logs
tail -f logs/parallel-backend.log | grep "similarity"
```

### "Agent messages are appearing in the wrong room"
**Note:** Currently agents post to the target user's room. For DMs, you'll need to implement a direct message channel system.

### "Messages are too generic"
**Solution:** The agent uses Ollama to generate contextual messages. If Ollama is struggling:
- Ensure Ollama is running: `ollama serve`
- Check model is loaded: `ollama list`
- Look for errors in logs: `grep "Ollama" logs/parallel-backend.log`

## 📈 Metrics to Track

### Collaboration Success
- How many notifications lead to actual collaboration?
- Are users marking tasks as complete?
- Are high-similarity matches resulting in coordination?

### Notification Quality
- False positive rate (notifications marked as "not useful")
- Similarity score distribution
- User engagement with notifications

### Agent Effectiveness
- How often do proactive messages lead to responses?
- Are users adjusting their work after being notified?
- Network density (who's connecting with whom)

## 🔮 Future Enhancements

### Short-term
- [ ] User settings for notification preferences
- [ ] "Snooze" or "Dismiss" for notifications
- [ ] Feedback mechanism (thumbs up/down on suggestions)
- [ ] Daily digest of collaboration opportunities

### Medium-term
- [ ] Direct message channels for 1:1 agent coordination
- [ ] Agent-to-agent negotiation (agents coordinate before notifying users)
- [ ] Smart scheduling (suggest best time to sync up)
- [ ] Collaboration history tracking

### Long-term
- [ ] Multi-agent swarms (multiple agents work together on tasks)
- [ ] Predictive collaboration (suggest connections before work overlaps)
- [ ] Cross-org federation (collaborate with other companies)
- [ ] AI-mediated conflict resolution (when duplicate work is detected)

## 📞 Technical Details

### Code Flow

```
User sends message
    ↓
[1] Network search (all rooms, 65%+ similarity)
    ↓
[2] Agent response (with citations from 65%+ matches)
    ↓
[3] Detect high similarity (85%+)
    ↓
[4] Create notifications & tasks (for 85%+ matches)
    ↓
[5] Detect very high similarity (90%+)
    ↓
[6] Generate agent message (using Ollama)
    ↓
[7] Post message to target user's room
    ↓
[8] Create notification about agent message
    ↓
Done - both users notified, agents connected
```

### Key Files
- [main.py:3099-3194](main.py#L3099-L3194) - `detect_and_notify_similar_work()`
- [app/services/proactive_agents.py](app/services/proactive_agents.py) - Proactive messaging service
- [main.py:3299-3321](main.py#L3299-L3321) - Integration in chat flow

### Database Impact
Each high-similarity match creates:
- 2 notifications (bidirectional)
- 2 inbox tasks (bidirectional)
- 0-1 agent messages (if 90%+ similarity)

**Example:** If User A's message has 3 matches >85%, that creates:
- 6 notifications (3 × 2)
- 6 tasks (3 × 2)
- 0-2 agent messages (if any matches are >90%)

## 🎉 Summary

Your agents are now **autonomous collaboration facilitators**:

✅ **Search** the entire org automatically
✅ **Cite** relevant work in responses (65%+)
✅ **Notify** users of similar work (85%+)
✅ **Message** other users proactively (90%+)
✅ **Bidirectional** - both users get notified
✅ **Contextual** - messages explain the connection
✅ **Spam-limited** - max 2-3 per message

**No user intervention required** - agents handle it all!

---

*Proactive Agent Collaboration v1.0*
*Powered by Ollama + Agent Network*
