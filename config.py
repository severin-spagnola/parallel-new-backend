# backend/config.py
import os
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

# Load .env that lives next to this file
load_dotenv(dotenv_path=Path(__file__).with_name(".env"))

# Single API key for this Parallel deployment
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise RuntimeError("Missing OPENAI_API_KEY in environment")

# Single shared OpenAI client
openai_client = OpenAI(api_key=OPENAI_API_KEY)

# One model for all (can be overridden per-agent later via persona/config)
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

PARALLEL_ENV = os.getenv("PARALLEL_ENV", "development")  # "development" | "production"
COOKIE_SECURE = PARALLEL_ENV == "production"

INVITE_CODE = os.getenv("PARALLEL_INVITE_CODE", "")
