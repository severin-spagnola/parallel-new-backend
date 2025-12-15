# 🤖 Agent Network - Quick Start

## What Is This?

Your Parallel backend now has **truly proactive agents** that:
- 🔍 Search across the entire organization for relevant work
- 💬 **Actively message other users** when they detect similar work
- 🔔 **Send notifications** to encourage collaboration
- 🤖 **Take initiative** without waiting to be asked

## 🚀 Quick Start (3 Steps)

### 1. Start Ollama
```bash
# Install if needed
curl -fsSL https://ollama.com/install.sh | sh

# Pull the model
ollama pull llama3.1:8b

# Start the server
ollama serve
```

### 2. Start Backend
```bash
# Set environment (optional, has defaults)
export OLLAMA_URL=http://localhost:11434

# Start FastAPI
uvicorn main:app --reload
```

### 3. Use Your Frontend
**No changes needed!** Agents automatically search the network and include relevant context from across the org.

## ✨ What Changed

### Automatic Features
- 🔍 **Cross-room search**: Agents search ALL rooms in the org (65%+ similarity)
- 🎯 **Smart context**: Vector similarity finds relevant work
- 📝 **Citations**: Agents cite sources ("Based on what Sarah said in #engineering...")
- 🔔 **Proactive notifications**: Users get notified when working on similar things (85%+ similarity)
- 💬 **Auto-messaging**: Agents message each other autonomously (90%+ similarity)
- 🤖 **Ollama-powered**: Fast, local, private (no OpenAI for chat)

### Three Levels of Proactivity
| Similarity | What Happens |
|-----------|--------------|
| 65-79% | Agent cites relevant work in response |
| 80-84% | **Agent sends message to other user's room** automatically! |
| 85%+ | **Notifications sent to both users** + inbox tasks created + auto-message

### New API Endpoints (Optional)
```bash
# Search the network
POST /api/agent-network/search
{"query": "authentication", "limit": 10}

# Get activity stats
GET /api/agent-network/insights?time_window_hours=24

# Find related agents
POST /api/agent-network/related-agents
{"query": "working on dashboard"}
```

## 📖 Documentation

- **[AGENT_NETWORK_SETUP.md](AGENT_NETWORK_SETUP.md)** - Full setup guide
- **[FRONTEND_AGENT_NETWORK_INTEGRATION.md](FRONTEND_AGENT_NETWORK_INTEGRATION.md)** - Frontend guide
- **[IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md)** - Complete technical details

## 🧪 Test It

```bash
# Run the test suite
python test_agent_network.py
```

## 📋 Example Usage

**Scenario: High Similarity (92%) - All Features Triggered**

1. **Sarah in #engineering** (10:00 AM): "We're implementing JWT authentication with refresh tokens"
2. **John in #product** (10:30 AM): "How should we handle authentication for the mobile app?"

**What happens automatically:**

✅ **10:30:01** - John's agent searches network → finds Sarah's message (92% similarity)
✅ **10:30:02** - John's agent responds with citation: "Based on what Sarah discussed in #engineering..."
✅ **10:30:03** - **Notification sent to John**: "🤝 Sarah is working on something similar (92%)"
✅ **10:30:03** - **Notification sent to Sarah**: "🤝 John is working on something similar to you (92%)"
✅ **10:30:04** - **Inbox tasks created for both** to encourage collaboration
✅ **10:30:05** - **John's agent sends message to Sarah's room**:
```
🤝 Collaboration Suggestion

Hi! I'm John's agent. I noticed John is working on authentication
for the mobile app, which is very similar to the JWT implementation
you discussed (match: 92%). You two might want to coordinate!
```
✅ **10:30:06** - Sarah sees the agent message and can reach out to John

**All of this happens automatically with zero manual intervention!**

## 🔧 Configuration

All defaults are in `main.py` → `process_chat_message()`:

```python
network_results = search_agent_network(
    limit=10,                    # Top 10 results
    similarity_threshold=0.65,   # 65% relevance minimum
    max_age_days=30,            # Last 30 days
)
```

Tune these based on your needs:
- **More precise**: Higher threshold (0.75)
- **More results**: Lower threshold (0.60)
- **Recent only**: Fewer days (7)
- **Historical**: More days (90)

## ⚠️ Prerequisites

- ✅ Ollama installed and running
- ✅ PostgreSQL with pgvector
- ✅ Message embeddings populated
- ✅ Multiple users in the org (for cross-room context)

## 🐛 Common Issues

### "Ollama server not running"
```bash
ollama serve
```

### No network context in responses
```bash
# Check embeddings exist
psql -d parallel -c "SELECT COUNT(*) FROM messages WHERE embedding IS NOT NULL;"

# Generate if needed
python scripts/generate_embeddings.py
```

### Slow responses
- Use GPU for Ollama (10x faster)
- Reduce `limit` parameter
- Use smaller model: `llama3.1:3b`

## 📞 Need Help?

1. Check `AGENT_NETWORK_SETUP.md` for detailed troubleshooting
2. Run `python test_agent_network.py` to diagnose issues
3. Check logs for errors in `process_chat_message()` or `search_agent_network()`

## 🎯 Key Files

```
app/services/agent_network.py    ← Core network service
app/services/proactive_agents.py ← Proactive messaging (NEW!)
main.py (line ~3099)             ← Proactive notification logic
main.py (line ~3196)             ← Updated chat processing
main.py (line ~3294)             ← New API endpoints
app/services/llm.py              ← Ollama integration
```

## 🎉 That's It!

Your agents are now networked and collaborating. No frontend changes required - just use your app normally and watch agents cite each other's work!

For advanced features and frontend integration, see the detailed docs.

---

**Quick Links:**
- **[Proactive Agents Guide](PROACTIVE_AGENTS_GUIDE.md)** ← **NEW! How proactive features work**
- [Setup Guide](AGENT_NETWORK_SETUP.md)
- [Frontend Guide](FRONTEND_AGENT_NETWORK_INTEGRATION.md)
- [Full Implementation Details](IMPLEMENTATION_SUMMARY.md)
