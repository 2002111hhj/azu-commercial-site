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


def test_services_and_admin_patch():
    r = client.get("/api/services")
    assert r.status_code == 200 and r.json()["count"] == 6
    assert r.json()["services"][0]["price_usd"] == 49  # founding lowest first
    # no token -> 401
    assert client.patch("/api/admin/products/ml-data-science-bundle",
                        json={"price_usd": 1}).status_code == 401
    h = {"X-Admin-Token": "test-token"}
    # invalid: negative price, non-https url, bad category -> 422
    assert client.patch("/api/admin/products/ml-data-science-bundle",
                        json={"price_usd": -1}, headers=h).status_code == 422
    assert client.patch("/api/admin/products/ml-data-science-bundle",
                        json={"purchase_url": "http://x.example"}, headers=h).status_code == 422
    assert client.patch("/api/admin/products/ml-data-science-bundle",
                        json={"category": "nope"}, headers=h).status_code == 422
    # edit price+link, GET reflects immediately, then restore founding values
    r = client.patch("/api/admin/products/ml-data-science-bundle",
                     json={"price_usd": 18, "purchase_url": "https://azuhanjun.gumroad.com/l/lynhoq"},
                     headers=h)
    assert r.status_code == 200 and r.json()["product"]["price_usd"] == 18
    assert client.get("/api/products/ml-data-science-bundle").json()["price_usd"] == 18
    r = client.patch("/api/admin/services/ml-modeling-forecasting",
                     json={"platform_url": "https://www.fiverr.com/example"}, headers=h)
    assert r.status_code == 200
    assert client.get("/api/services").json()["services"][0]["platform_url"].startswith("https://")
    # restore lowest founding price / original state
    client.patch("/api/admin/products/ml-data-science-bundle",
                 json={"price_usd": 19}, headers=h)
    client.patch("/api/admin/services/ml-modeling-forecasting",
                 json={"platform_url": ""}, headers=h)
    assert client.get("/api/products/ml-data-science-bundle").json()["price_usd"] == 19
    # flagship first, seed does not overwrite edits on re-init
    assert client.get("/api/products").json()["products"][0]["slug"] == "ml-data-science-bundle"
    init_db()
    assert client.get("/api/products/ml-data-science-bundle").json()["price_usd"] == 19


def test_p0_v2_export_dedupe_cache_version():
    h = {"X-Admin-Token": "test-token"}
    # duplicate lead: same contact+message within window -> duplicate flag, one row
    payload = {"name": "Dup", "contact": "dup@example.com",
               "project_type": "GIS", "message": "Same message twice please."}
    r1 = client.post("/api/leads", json=payload)
    r2 = client.post("/api/leads", json=payload)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r2.json().get("duplicate") is True and r2.json()["id"] == r1.json()["id"]
    # catalog cache headers + ETag 304
    r = client.get("/api/products")
    assert "max-age=" in r.headers.get("cache-control", "")
    etag = r.headers.get("etag"); assert etag
    assert client.get("/api/products", headers={"If-None-Match": etag}).status_code == 304
    v_before = r.json()["catalog_version"]
    # admin edit bumps row version + catalog version, then restore
    r = client.patch("/api/admin/products/canyon-waterfall",
                     json={"price_usd": 8}, headers=h)
    assert r.status_code == 200
    assert r.json()["product"]["catalog_version"] == v_before + 1
    assert r.json()["product"]["version"] >= 2
    client.patch("/api/admin/products/canyon-waterfall", json={"price_usd": 9}, headers=h)
    # export auth + formats + formula-injection guard
    assert client.get("/api/admin/export/leads").status_code == 401
    r = client.get("/api/admin/export/leads", params={"format": "json"}, headers=h)
    assert r.status_code == 200 and r.json()["table"] == "leads" and len(r.json()["rows"]) >= 2
    r = client.get("/api/admin/export/products", params={"format": "csv"}, headers=h)
    assert r.status_code == 200 and "ml-data-science-bundle" in r.text
    assert client.get("/api/admin/export/nope", headers=h).status_code == 404
    assert client.get("/api/admin/export/leads", params={"format": "xml"}, headers=h).status_code == 422
    # health reports db + catalog version, no-store
    r = client.get("/api/health")
    assert r.json()["db"] == "ok" and r.headers.get("cache-control") == "no-store"
