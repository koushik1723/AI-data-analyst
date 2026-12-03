"""Database engine for the API and agents: always the read-only role."""
from sqlalchemy import create_engine

from app.config import READONLY_DATABASE_URL

# pool_pre_ping drops dead connections; the role itself enforces read-only + timeout.
readonly_engine = create_engine(READONLY_DATABASE_URL, pool_pre_ping=True)
