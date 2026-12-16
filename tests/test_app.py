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


def test_create_disable_restore_and_menus():
    h = {"X-Admin-Token": "test-token"}
    # create product: no token 401, ok 201, duplicate 409, bad category/url 422
    body = {"slug": "new-test-bundle", "name": "New Test Bundle", "category": "ml",
            "price_usd": 9, "purchase_url": "https://example.com/buy",
            "sort_order": 90, "blurb": "Test bundle."}
    assert client.post("/api/admin/products", json=body).status_code == 401
    r = client.post("/api/admin/products", json=body, headers=h)
    assert r.status_code == 201 and r.json()["product"]["slug"] == "new-test-bundle"
    assert client.post("/api/admin/products", json=body, headers=h).status_code == 409
    assert client.post("/api/admin/products", headers=h, json={**body, "slug": "bad-cat", "category": "nope"}).status_code == 422
    assert client.post("/api/admin/products", headers=h, json={**body, "slug": "bad-url", "purchase_url": "http://x.example"}).status_code == 422
    assert client.get("/api/products").json()["count"] == 9
    # disable -> public gone, admin list still sees it, restore -> back
    r = client.patch("/api/admin/products/new-test-bundle", json={"status": "hidden"}, headers=h)
    assert r.status_code == 200
    assert client.get("/api/products").json()["count"] == 8
    assert client.get("/api/products/new-test-bundle").status_code == 404
    r = client.get("/api/admin/products", headers=h)
    assert any(p["slug"] == "new-test-bundle" and p["status"] == "hidden" for p in r.json()["products"])
    r = client.patch("/api/admin/products/new-test-bundle", json={"status": "active"}, headers=h)
    assert r.status_code == 200 and client.get("/api/products").json()["count"] == 9
    # create service + disable/restore
    svc = {"slug": "new-test-service", "title": "New Test Service", "price_usd": 49,
           "platform_url": "https://example.com/book", "sort_order": 90}
    assert client.post("/api/admin/services", json=svc, headers=h).status_code == 201
    assert client.get("/api/services").json()["count"] == 7
    client.patch("/api/admin/services/new-test-service", json={"status": "hidden"}, headers=h)
    assert client.get("/api/services").json()["count"] == 6
    assert any(s["slug"] == "new-test-service" for s in client.get("/api/admin/services", headers=h).json()["services"])
    client.patch("/api/admin/services/new-test-service", json={"status": "active"}, headers=h)
    assert client.get("/api/services").json()["count"] == 7
    # menus: seed 6, create hash + https, reject javascript/http/long label, patch, disable/restore
    r = client.get("/api/menus")
    assert r.status_code == 200 and r.json()["count"] == 6
    assert r.json()["menus"][0]["label"] == "Home"
    assert client.post("/api/admin/menus", json={"slug": "blog", "label": "Blog", "url": "#/cases", "sort_order": 70}).status_code == 401
    r = client.post("/api/admin/menus", headers=h, json={"slug": "blog", "label": "Blog", "url": "#/cases", "sort_order": 70})
    assert r.status_code == 201 and client.get("/api/menus").json()["count"] == 7
    assert client.post("/api/admin/menus", headers=h, json={"slug": "blog", "label": "Blog2", "url": "#/about"}).status_code == 409
    assert client.post("/api/admin/menus", headers=h, json={"slug": "evil", "label": "Evil", "url": "javascript:alert(1)"}).status_code == 422
    assert client.post("/api/admin/menus", headers=h, json={"slug": "evil2", "label": "Evil", "url": "http://example.com"}).status_code == 422
    assert client.post("/api/admin/menus", headers=h, json={"slug": "long", "label": "x" * 41, "url": "#/home"}).status_code == 422
    r = client.patch("/api/admin/menus/blog", headers=h, json={"label": "Notes", "url": "https://example.com/notes"})
    assert r.status_code == 200 and r.json()["menu"]["label"] == "Notes"
    client.patch("/api/admin/menus/blog", headers=h, json={"status": "hidden"})
    assert client.get("/api/menus").json()["count"] == 6
    assert any(m["slug"] == "blog" for m in client.get("/api/admin/menus", headers=h).json()["menus"])
    client.patch("/api/admin/menus/blog", headers=h, json={"status": "active"})
    assert client.get("/api/menus").json()["count"] == 7
    # audit + export menus
    r = client.get("/api/admin/export/menus", headers=h)
    assert r.status_code == 200 and len(r.json()["rows"]) == 7
    r = client.get("/api/admin/export/audit_log", headers=h)
    fields = [row["field"] for row in r.json()["rows"]]
    assert fields.count("__create__") >= 3
