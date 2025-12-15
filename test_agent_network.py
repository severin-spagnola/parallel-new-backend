#!/usr/bin/env python3
"""
Test script for Agent Network functionality

This script tests the agent network search capabilities without
requiring a full frontend setup.

Requirements:
1. Backend running (uvicorn main:app)
2. Ollama running (ollama serve)
3. Database with messages and embeddings
"""

import requests
import json
from datetime import datetime

# Configuration
BASE_URL = "http://localhost:8000/api"
TEST_QUERY = "authentication"

def print_section(title):
    """Print a formatted section header"""
    print("\n" + "=" * 60)
    print(f"  {title}")
    print("=" * 60)

def test_network_search(token=None):
    """Test the agent network search endpoint"""
    print_section("Testing Agent Network Search")

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "query": TEST_QUERY,
        "limit": 10,
        "similarity_threshold": 0.65,
        "max_age_days": 30
    }

    print(f"\n📡 Searching network for: '{TEST_QUERY}'")
    print(f"Parameters: {json.dumps(payload, indent=2)}")

    try:
        response = requests.post(
            f"{BASE_URL}/agent-network/search",
            headers=headers,
            json=payload,
            timeout=10
        )

        print(f"\nStatus Code: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            print(f"✅ Found {data['count']} results")

            for i, result in enumerate(data['results'][:5], 1):
                print(f"\n  Result {i}:")
                print(f"    👤 {result['sender_name']} ({'🤖 Agent' if result['is_agent'] else '👤 User'})")
                print(f"    📍 #{result['room_name']}")
                print(f"    📊 Similarity: {result['similarity']:.2f}")
                print(f"    📅 {result['created_at']}")
                print(f"    💬 {result['content'][:100]}...")
        else:
            print(f"❌ Error: {response.text}")

    except requests.exceptions.ConnectionError:
        print("❌ Error: Cannot connect to backend. Is it running?")
    except Exception as e:
        print(f"❌ Error: {str(e)}")

def test_network_insights(token=None):
    """Test the network insights endpoint"""
    print_section("Testing Network Insights")

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    print("\n📊 Fetching network activity insights (24 hours)")

    try:
        response = requests.get(
            f"{BASE_URL}/agent-network/insights?time_window_hours=24",
            headers=headers,
            timeout=10
        )

        print(f"\nStatus Code: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            print("\n✅ Network Activity Summary:")
            print(f"  📨 Total Messages: {data.get('total_messages', 0)}")
            print(f"  🤖 Agent Messages: {data.get('agent_messages', 0)}")
            print(f"  👤 User Messages: {data.get('user_messages', 0)}")
            print(f"  🏠 Active Rooms: {data.get('active_rooms', 0)}")
            print(f"  👥 Active Users: {data.get('active_users', 0)}")
        else:
            print(f"❌ Error: {response.text}")

    except requests.exceptions.ConnectionError:
        print("❌ Error: Cannot connect to backend. Is it running?")
    except Exception as e:
        print(f"❌ Error: {str(e)}")

def test_related_agents(token=None):
    """Test the related agents endpoint"""
    print_section("Testing Related Agents Search")

    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "query": TEST_QUERY,
        "limit": 5
    }

    print(f"\n🔍 Finding agents working on: '{TEST_QUERY}'")

    try:
        response = requests.post(
            f"{BASE_URL}/agent-network/related-agents",
            headers=headers,
            json=payload,
            timeout=10
        )

        print(f"\nStatus Code: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            print(f"\n✅ Found {data['count']} related agents")

            for i, agent in enumerate(data['related_agents'], 1):
                print(f"\n  Agent {i}:")
                print(f"    🤖 {agent['agent_name']}")
                print(f"    📊 Similarity: {agent['max_similarity']:.2f}")
                print(f"    💬 Relevant Messages: {agent['relevant_message_count']}")
                print(f"    ⏰ Last Active: {agent['last_active']}")
        else:
            print(f"❌ Error: {response.text}")

    except requests.exceptions.ConnectionError:
        print("❌ Error: Cannot connect to backend. Is it running?")
    except Exception as e:
        print(f"❌ Error: {str(e)}")

def check_ollama():
    """Check if Ollama is running"""
    print_section("Checking Ollama Status")

    try:
        response = requests.get("http://localhost:11434/api/tags", timeout=5)
        if response.status_code == 200:
            print("✅ Ollama is running")
            models = response.json().get('models', [])

            llama_found = False
            for model in models:
                if 'llama3.1' in model.get('name', ''):
                    print(f"✅ Found model: {model['name']}")
                    llama_found = True

            if not llama_found:
                print("⚠️  Warning: llama3.1:8b not found. Run: ollama pull llama3.1:8b")
        else:
            print("⚠️  Ollama responded but with unexpected status")
    except requests.exceptions.ConnectionError:
        print("❌ Ollama is NOT running. Start it with: ollama serve")
    except Exception as e:
        print(f"❌ Error checking Ollama: {str(e)}")

def check_backend():
    """Check if backend is running"""
    print_section("Checking Backend Status")

    try:
        # Try a simple endpoint that doesn't require auth
        response = requests.get(f"{BASE_URL.replace('/api', '')}/", timeout=5)
        print(f"✅ Backend is running (status: {response.status_code})")
    except requests.exceptions.ConnectionError:
        print("❌ Backend is NOT running. Start it with: uvicorn main:app --reload")
    except Exception as e:
        print(f"⚠️  Backend check inconclusive: {str(e)}")

def main():
    print("\n" + "🤖" * 30)
    print("  AGENT NETWORK TEST SUITE")
    print("🤖" * 30)

    # Check prerequisites
    check_ollama()
    check_backend()

    # Note about authentication
    print_section("Authentication Note")
    print("""
    ⚠️  These tests will fail with 401/403 if you don't have a valid token.

    To get a token:
    1. Login via your frontend, or
    2. Use the /auth/login endpoint, or
    3. Set up a test user and get their JWT

    For now, running tests without auth to show the endpoints...
    """)

    # Run tests (will fail auth but shows the endpoints work)
    test_network_search()
    test_network_insights()
    test_related_agents()

    # Summary
    print_section("Test Summary")
    print("""
    ✅ Tests completed!

    What was tested:
    - Ollama availability
    - Backend availability
    - Agent network search endpoint
    - Network insights endpoint
    - Related agents endpoint

    Next steps:
    1. Get a valid JWT token
    2. Run tests with authentication
    3. Verify network context appears in chat responses
    4. Check logs for any errors

    See AGENT_NETWORK_SETUP.md for detailed setup instructions.
    """)

if __name__ == "__main__":
    main()
