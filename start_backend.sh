#!/bin/bash

# Parallel Backend Startup Script
# This ensures the backend runs with the correct Python environment

echo "🚀 Starting Parallel Backend with Agent Network Features..."
echo ""
echo "📋 Current Configuration:"
echo "  - Thresholds: $(grep AGENT_NETWORK_NOTIFICATION_THRESHOLD .env | cut -d'=' -f2 | cut -d' ' -f1)"
echo "  - Using: Ollama (Llama 3.1 8B)"
echo "  - Features: Similarity detection, proactive agents, network search"
echo ""
echo "💡 Watch for these indicators when testing:"
echo "  - 🔥 NEW MESSAGE FROM USER"
echo "  - ✅ Generated embedding: 1536 dimensions"
echo "  - 🔍 SEARCHING AGENT NETWORK"
echo "  - 🚨🚨🚨 MATCH FOUND! (spams 200x)"
echo ""
echo "Starting server..."
echo ""

# Use venv Python to ensure numpy and all dependencies are available
./venv/bin/python -m uvicorn main:app --reload
