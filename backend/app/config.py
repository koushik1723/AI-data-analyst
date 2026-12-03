"""Loads settings from the repo-root .env file."""
import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

ADMIN_DATABASE_URL = os.environ["ADMIN_DATABASE_URL"]
READONLY_DATABASE_URL = os.environ.get("READONLY_DATABASE_URL", "")
ANALYST_RO_PASSWORD = os.environ.get("ANALYST_RO_PASSWORD", "")

LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "groq/llama-3.3-70b-versatile")
