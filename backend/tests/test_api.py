from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": "up"}


def test_tables_lists_ecommerce_schema():
    r = client.get("/v1/tables")
    assert r.status_code == 200
    names = {t["name"] for t in r.json()}
    assert {"regions", "customers", "products", "orders", "order_items"} <= names
