"""FastAPI gateway. Swagger UI at /docs."""
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.db import readonly_engine

app = FastAPI(title="AI Data Analyst", version="0.1.0")


class HealthResponse(BaseModel):
    status: str
    database: str


class Column(BaseModel):
    name: str
    type: str


class Table(BaseModel):
    name: str
    columns: list[Column]


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    try:
        with readonly_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return HealthResponse(status="ok", database="up")
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")


@app.get("/v1/tables", response_model=list[Table])
def list_tables() -> list[Table]:
    """Tables and columns visible to the read-only role (schema context for agents)."""
    sql = text(
        """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    )
    tables: dict[str, list[Column]] = {}
    with readonly_engine.connect() as conn:
        for table, col, dtype in conn.execute(sql):
            tables.setdefault(table, []).append(Column(name=col, type=dtype))
    return [Table(name=n, columns=c) for n, c in tables.items()]
