import os
import sys
import tempfile
from pathlib import Path

os.environ["AZU_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["AZU_ADMIN_TOKEN"] = "test-token"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
from app import app, init_db  # noqa: E402

init_db()
client = TestClient(app)


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_products():
    r = client.get("/api/products")
    assert r.status_code == 200 and r.json()["count"] == 8
    r = client.get("/api/products", params={"category": "gis"})
    assert r.json()["count"] == 2
    assert client.get("/api/products/nope").status_code == 404


def test_lead_and_stats():
    r = client.post("/api/leads", json={
        "name": "Test", "contact": "t@example.com",
        "project_type": "ML modeling", "message": "Need a forecasting model."})
    assert r.status_code == 201 and r.json()["ok"] is True
    assert r.json()["notify_status"] == "pending_no_smtp"
    # honeypot: accepted silently, not stored
    r = client.post("/api/leads", json={
        "name": "Bot", "contact": "b@example.com", "project_type": "x",
        "message": "spam spam spam", "website": "http://spam.example"})
    assert r.status_code == 201 and r.json()["id"] is None
    # validation
    assert client.post("/api/leads", json={"name": "x"}).status_code == 422
    # events + stats auth
    assert client.post("/api/events", json={
        "event_type": "pageview", "path": "#/products"}).status_code == 202
    assert client.get("/api/stats/summary").status_code == 401
    r = client.get("/api/stats/summary", headers={"X-Admin-Token": "test-token"})
    assert r.status_code == 200 and r.json()["leads"] == 1
    r = client.get("/api/leads", headers={"X-Admin-Token": "test-token"})
    assert r.json()["count"] == 1
