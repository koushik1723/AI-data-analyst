"""Loads settings from the repo-root .env file."""
import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

ADMIN_DATABASE_URL = os.environ["ADMIN_DATABASE_URL"]
READONLY_DATABASE_URL = os.environ.get("READONLY_DATABASE_URL", "")
ANALYST_RO_PASSWORD = os.environ.get("ANALYST_RO_PASSWORD", "")

JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_EXPIRE_MINUTES = int(os.environ.get("JWT_EXPIRE_MINUTES", "60"))
RATE_LIMIT_PER_MINUTE = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "10"))

LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "groq/openai/gpt-oss-120b")
# Tried once when LLM_MODEL is rate limited (e.g. its daily quota is used up). Empty = no fallback.
LLM_FALLBACK_MODEL = os.environ.get("LLM_FALLBACK_MODEL", "groq/openai/gpt-oss-20b")

INPUT_GUARD_MODEL = os.environ.get("INPUT_GUARD_MODEL", "groq/meta-llama/llama-prompt-guard-2-86m")
INPUT_GUARD_THRESHOLD = float(os.environ.get("INPUT_GUARD_THRESHOLD", "0.5"))
