"""create analyst_ro readonly role

Revision ID: a2867e28eea2
Revises: 3ef85eec3d26
"""
from typing import Sequence, Union

from alembic import op

from app.config import ANALYST_RO_PASSWORD

revision: str = "a2867e28eea2"
down_revision: Union[str, None] = "3ef85eec3d26"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if not ANALYST_RO_PASSWORD:
        raise RuntimeError("Set ANALYST_RO_PASSWORD in .env before migrating")

    bind = op.get_bind()
    db_name = bind.exec_driver_sql("SELECT current_database()").scalar()
    pw = ANALYST_RO_PASSWORD.replace("'", "''").replace("%", "%%")

    # Create the role only if it does not exist yet, otherwise refresh its password.
    exists = bind.exec_driver_sql(
        "SELECT 1 FROM pg_roles WHERE rolname = 'analyst_ro'"
    ).scalar()
    verb = "ALTER" if exists else "CREATE"
    bind.exec_driver_sql(
        f"{verb} ROLE analyst_ro WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"PASSWORD '{pw}'"
    )

    op.execute(f'GRANT CONNECT ON DATABASE "{db_name}" TO analyst_ro')
    op.execute("GRANT USAGE ON SCHEMA public TO analyst_ro")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst_ro")
    # Tables created by later migrations are readable too.
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO analyst_ro"
    )
    # Hard guardrails at the database level.
    op.execute("ALTER ROLE analyst_ro SET statement_timeout = '10s'")
    op.execute("ALTER ROLE analyst_ro SET default_transaction_read_only = on")
    # The agent never needs Alembic's bookkeeping table.
    op.execute("REVOKE ALL ON alembic_version FROM analyst_ro")


def downgrade() -> None:
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES FROM analyst_ro")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM analyst_ro")
    op.execute("REVOKE USAGE ON SCHEMA public FROM analyst_ro")
    op.execute("DROP OWNED BY analyst_ro")
    op.execute("DROP ROLE IF EXISTS analyst_ro")
