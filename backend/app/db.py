"""Database engines.

readonly_engine: analyst_ro, used for ALL data queries (agents, /v1/tables).
auth_engine: admin role, used ONLY for the auth.users lookup. Simplification for this
project; in production this would be its own role with SELECT on auth.users only.
"""
from sqlalchemy import create_engine

from app.config import ADMIN_DATABASE_URL, READONLY_DATABASE_URL

# pool_pre_ping drops dead connections; the role itself enforces read-only + timeout.
readonly_engine = create_engine(READONLY_DATABASE_URL, pool_pre_ping=True)
auth_engine = create_engine(ADMIN_DATABASE_URL, pool_pre_ping=True)
