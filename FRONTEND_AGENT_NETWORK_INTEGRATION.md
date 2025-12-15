# Frontend Integration Guide: Agent Network Collaboration

## Overview

The backend has been upgraded with a **collaborative agent network** system. Each user's LLM agent now actively searches for and leverages relevant work from other agents and users across the entire organization.

**Key Changes:**
- ✅ Agents now use **Ollama (Llama 3.1 8B)** instead of OpenAI for chat responses
- ✅ Agents automatically search across **all rooms** in the organization for relevant context
- ✅ Responses include **citations** to other users/agents when their work is referenced
- ✅ Cross-room collaboration happens **transparently** - no frontend changes required for basic functionality

## How It Works (Backend)

### 1. Automatic Network Search
When a user sends a message (`POST /api/chats/{chat_id}/ask`):

1. **User message saved** with embedding
2. **Agent network search** runs automatically:
   - Searches all messages across the organization
   - Uses semantic similarity (vector embeddings)
   - Filters by relevance score (>0.65 similarity)
   - Excludes user's own messages
   - Returns top 10 most relevant items from last 30 days
3. **Enhanced system prompt** includes:
   - Agent persona
   - Network context (what others are working on)
   - Current room context
   - Instructions to cite sources
4. **Ollama generates response** using all this context
5. **Agent response saved** and returned

### 2. Citation Format
Agents are instructed to cite sources like:
- "Based on what Sarah discussed in #engineering..."
- "Your colleague's agent mentioned in #marketing..."
- "John was working on something similar in #product..."

## What This Means for the Frontend

### Option 1: No Changes Required (Recommended for Demo)
The system works **automatically** with your existing frontend:
- Just send messages as normal to `/api/chats/{chat_id}/ask`
- Agent responses will automatically include network context
- Citations appear naturally in the response text
- No UI changes needed

**Existing flow still works:**
```javascript
// Your existing code continues to work
POST /api/chats/{chat_id}/ask
{
  "message": "How do I implement feature X?",
  "mode": "self"
}

// Response now includes network context automatically
{
  "chat": { ... },
  "messages": [
    {
      "role": "user",
      "content": "How do I implement feature X?"
    },
    {
      "role": "assistant",
      "content": "Based on what Sarah discussed in #engineering, you can use approach Y. Your colleague's agent mentioned this in the context of Z..."
    }
  ]
}
```

### Option 2: Advanced Integration (Optional)
If you want to expose the agent network features directly in the UI, three new endpoints are available:

#### A. Search the Agent Network
```javascript
POST /api/agent-network/search
{
  "query": "authentication implementation",
  "limit": 20,                    // optional, default: 20
  "similarity_threshold": 0.65,   // optional, default: 0.65
  "max_age_days": 30              // optional, default: 30
}

// Response
{
  "query": "authentication implementation",
  "count": 5,
  "results": [
    {
      "id": "msg-123",
      "content": "We implemented JWT auth with refresh tokens...",
      "sender_name": "Sarah Chen",
      "sender_id": "user:456",
      "room_name": "Engineering",
      "room_id": "room-789",
      "created_at": "2025-03-10T14:30:00Z",
      "similarity": 0.89,
      "is_agent": false,
      "source_type": "user"
    },
    {
      "id": "msg-124",
      "content": "The authentication flow uses OAuth2...",
      "sender_name": "John's Rep",
      "sender_id": "agent:789",
      "room_name": "Product",
      "room_id": "room-456",
      "created_at": "2025-03-09T10:15:00Z",
      "similarity": 0.82,
      "is_agent": true,
      "source_type": "agent"
    }
  ]
}
```

**Use case:** Create a "Search Network" feature where users can explicitly search what others are working on.

#### B. Get Network Activity Insights
```javascript
GET /api/agent-network/insights?time_window_hours=24

// Response
{
  "total_messages": 342,
  "agent_messages": 156,
  "user_messages": 186,
  "active_rooms": 8,
  "active_users": 12,
  "time_window_hours": 24
}
```

**Use case:** Dashboard widget showing org-wide activity.

#### C. Find Related Agents
```javascript
POST /api/agent-network/related-agents
{
  "query": "working on the new dashboard design",
  "limit": 5  // optional, default: 5
}

// Response
{
  "query": "working on the new dashboard design",
  "count": 2,
  "related_agents": [
    {
      "agent_id": "agent-123",
      "agent_name": "Sarah's Rep",
      "relevant_message_count": 8,
      "max_similarity": 0.91,
      "last_active": "2025-03-10T15:45:00Z"
    },
    {
      "agent_id": "agent-456",
      "agent_name": "Mike's Rep",
      "relevant_message_count": 5,
      "max_similarity": 0.78,
      "last_active": "2025-03-10T12:30:00Z"
    }
  ]
}
```

**Use case:** "Who else is working on this?" feature.

## Technical Requirements

### Backend Requirements (Already Implemented)
- ✅ Ollama running locally at `http://localhost:11434`
- ✅ Llama 3.1 8B model installed (`ollama pull llama3.1:8b`)
- ✅ PostgreSQL with pgvector extension
- ✅ Message embeddings generated (OpenAI `text-embedding-3-small`)

### Frontend Compatibility
Your existing frontend code **requires no changes**. The agent network runs automatically in the background.

If you want to use the new endpoints, they follow your existing API patterns:
- Same auth (JWT tokens)
- Same error handling
- Same CORS configuration
- All endpoints are under `/api/` prefix

## UI/UX Recommendations (Optional)

If you want to make the network features visible:

### 1. Network Context Indicator
Show when an agent response includes network context:
```
💡 This response includes insights from 3 teammates across 2 rooms
```

### 2. Citation Links
Parse citations in agent responses and make them clickable:
```
"Based on what Sarah discussed in #engineering..."
                    ^^^^^^^^^         ^^^^^^^^^^^^
                    Link to user      Link to room
```

### 3. Network Search Widget
Add a search bar that uses `/api/agent-network/search`:
```
┌─────────────────────────────────────────┐
│ 🔍 Search your team's knowledge          │
│ [                                    ] → │
└─────────────────────────────────────────┘
```

### 4. Related Agents Sidebar
When viewing a room, show related agents:
```
┌──────────────────────┐
│ 🤖 Related Agents    │
├──────────────────────┤
│ • Sarah's Rep        │
│   8 relevant msgs    │
│ • Mike's Rep         │
│   5 relevant msgs    │
└──────────────────────┘
```

## Testing the Integration

### 1. Start Ollama
```bash
# Make sure Ollama is running
ollama serve

# Pull the model if not already installed
ollama pull llama3.1:8b
```

### 2. Send a Test Message
```javascript
// Send a message that might have cross-room context
POST /api/chats/{chat_id}/ask
{
  "message": "How should we handle user authentication?",
  "mode": "self"
}

// The agent will search across all rooms for relevant discussions
// Response will cite any relevant work from other users/agents
```

### 3. Test Network Search (Optional)
```javascript
POST /api/agent-network/search
{
  "query": "authentication"
}

// Should return relevant messages from across the org
```

## Error Handling

The implementation includes graceful fallbacks:

1. **If Ollama is down:**
   - Agent returns error message: "Sorry, I'm having trouble connecting to my AI service..."
   - Frontend displays this as a normal message
   - No crashes or silent failures

2. **If network search fails:**
   - Agent still responds using room context only
   - Network context is optional, not required

3. **If no network results found:**
   - Agent responds normally without citations
   - No difference in user experience

## Configuration

All network search parameters can be tuned in the backend code:

```python
# In main.py, process_chat_message function:
network_results = search_agent_network(
    db=db,
    query=payload.content,
    current_user_id=user.id,
    org_id=user.org_id,
    limit=10,                    # Number of results to fetch
    similarity_threshold=0.65,   # Minimum relevance (0-1)
    max_age_days=30,            # How far back to search
)
```

## Performance Considerations

- **Vector search is fast:** Uses PostgreSQL's IVFFLAT index
- **Embeddings are cached:** Messages already have embeddings
- **Ollama is local:** No API latency, but requires GPU for best performance
- **Network search adds ~100-200ms** to response time

## Privacy & Security

Current implementation (demo mode):
- ✅ Searches across all rooms in the organization
- ✅ Excludes user's own messages (prevents echo chamber)
- ✅ Respects organization boundaries
- ⚠️ **Does NOT filter by room permissions** (all org rooms are searchable)

For production, you may want to add:
- Room privacy levels (public/private)
- User opt-out from network sharing
- Per-room network search settings

## Summary

**For your demo, you don't need to change anything in the frontend.** The agent network works automatically:

1. Users send messages as before
2. Agents search the network automatically
3. Responses include cross-room context with citations
4. Everything appears as normal chat messages

**Optional:** Use the new API endpoints to build advanced features like network search or agent discovery.

## Questions?

If you need any clarification or want to customize the behavior, let me know! The system is designed to be flexible and easy to extend.
