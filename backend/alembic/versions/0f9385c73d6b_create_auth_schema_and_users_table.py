"""create auth schema and users table

Users live in their own `auth` schema. analyst_ro only has USAGE/SELECT on `public`
(and default privileges only cover `public`), so the AI's database role can never read
password hashes. We also revoke explicitly so this stays true if grants change later.

Revision ID: 0f9385c73d6b
Revises: a2867e28eea2
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0f9385c73d6b"
down_revision: Union[str, None] = "a2867e28eea2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS auth")
    op.execute(
        """
        CREATE TABLE auth.users (
            id SERIAL PRIMARY KEY,
            username VARCHAR(50) UNIQUE NOT NULL,
            password_hash VARCHAR(100) NOT NULL,
            role VARCHAR(20) NOT NULL DEFAULT 'analyst',
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("REVOKE ALL ON SCHEMA auth FROM PUBLIC, analyst_ro")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA auth FROM PUBLIC, analyst_ro")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS auth.users")
    op.execute("DROP SCHEMA IF EXISTS auth")
