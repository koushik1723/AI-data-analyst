"""create memory schema for checkpoints

LangGraph checkpoints (conversation state: questions, SQL, answers) live in their own
`memory` schema. The checkpoint tables themselves are created by PostgresSaver.setup()
at API startup; this migration only creates the schema and keeps analyst_ro out of it.

Revision ID: 9914a14580dd
Revises: 0f9385c73d6b
"""
from typing import Sequence, Union

from alembic import op

revision: str = "9914a14580dd"
down_revision: Union[str, None] = "0f9385c73d6b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS memory")
    op.execute("REVOKE ALL ON SCHEMA memory FROM PUBLIC, analyst_ro")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS memory CASCADE")
