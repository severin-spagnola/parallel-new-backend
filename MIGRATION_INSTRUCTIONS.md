# Database Migration Required

## Issue

The `embedding` column doesn't exist in the `messages` table yet. You need to run a migration to add it.

## Quick Fix (Option 1: Add Column Manually)

```bash
# If using PostgreSQL
psql -d parallel -c "ALTER TABLE messages ADD COLUMN embedding JSON;"

# If using SQLite
sqlite3 parallel.db "ALTER TABLE messages ADD COLUMN embedding TEXT;"
```

## Proper Fix (Option 2: Use Alembic)

```bash
# Run the migration
alembic upgrade head

# Or if you want to create a new migration from scratch
alembic revision --autogenerate -m "add embedding to messages"
alembic upgrade head
```

## Verify It Worked

```bash
# PostgreSQL
psql -d parallel -c "\d messages"

# SQLite
sqlite3 parallel.db ".schema messages"

# Should see 'embedding' column in the output
```

## What This Does

Adds the `embedding` column to store vector embeddings (1536-dimensional arrays) for semantic search. This enables:
- Immediate searchability of new messages
- Proactive agent collaboration
- Network search features

## After Migration

Restart your backend and the error should be gone:
```bash
uvicorn main:app --reload
```

The code now:
1. Saves the message first (without embedding)
2. Generates the embedding
3. Updates the message with the embedding

This way it works whether or not the column exists yet!
