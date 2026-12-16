"""AZU commercial site light backend (P0).

FastAPI + SQLite. Scope: lead (需求) form, product catalog API,
privacy-light visit/event stats, optional SMTP email notification.
Payment/delivery stay on platforms (Gumroad etc.) — no checkout here.
Secrets come only from environment variables; none are stored in code.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import smtplib
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field, field_validator

DB_PATH = Path(os.environ.get("AZU_DB_PATH", "/var/lib/azu-api/azu.db"))
ADMIN_TOKEN = os.environ.get("AZU_ADMIN_TOKEN", "")
ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get(
        "AZU_ALLOWED_ORIGINS",
        "https://azu.qd.je,https://azu-student-vm.japaneast.cloudapp.azure.com",
    ).split(",")
    if o.strip()
]
RATE_LIMIT_LEADS_PER_HOUR = int(os.environ.get("AZU_LEAD_RATE_LIMIT", "5"))
RATE_LIMIT_EVENTS_PER_MIN = int(os.environ.get("AZU_EVENT_RATE_LIMIT", "120"))
DEDUPE_LEAD_HOURS = int(os.environ.get("AZU_LEAD_DEDUPE_HOURS", "24"))
STATS_ENABLED = os.environ.get("AZU_STATS_ENABLED", "1") == "1"
CATALOG_CACHE_SECONDS = int(os.environ.get("AZU_CATALOG_CACHE_SECONDS", "60"))
_admin_failures: dict[str, list[float]] = {}
_catalog_cache: dict[str, tuple[float, dict, int]] = {}
_health_cache: dict[str, tuple[float, dict]] = {}

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="AZU Light Backend", version="1.0.0", docs_url=None,
              redoc_url=None, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)

CATEGORIES = ("ml", "web3", "gis", "games", "video", "templates")
# Seed catalog (founding lowest prices). Seeded once into SQLite with
# INSERT OR IGNORE: later admin edits in the DB are never overwritten.
SEED_PRODUCTS = [{'slug': 'ml-data-science-bundle', 'name': 'ML and Data Science Works Bundle', 'category': 'ml', 'price_usd': 19, 'purchase_url': 'https://azuhanjun.gumroad.com/l/lynhoq', 'platform': 'Gumroad', 'sort_order': 10, 'blurb': 'Sixteen ML modeling and data science works.', 'tag': 'Flagship · ML & Data · 16 works'}, {'slug': 'shoreprint-global', 'name': 'Shoreprint Global', 'category': 'gis', 'price_usd': 9, 'purchase_url': 'https://azuhanjun.gumroad.com/l/unvojv', 'platform': 'Gumroad', 'sort_order': 20, 'blurb': 'Global shoreline change data from satellite and tide records.', 'tag': 'GIS & Research'}, {'slug': 'scientific-data-gis-bundle', 'name': 'Scientific Data and GIS Bundle', 'category': 'gis', 'price_usd': 9, 'purchase_url': 'https://azuhanjun.gumroad.com/l/rqlky', 'platform': 'Gumroad', 'sort_order': 30, 'blurb': 'Three scientific data and geospatial works.', 'tag': 'GIS & Research · 3 works'}, {'slug': 'web3-crypto-tools-bundle', 'name': 'Web3 and Crypto Tools Bundle', 'category': 'web3', 'price_usd': 19, 'purchase_url': 'https://azuhanjun.gumroad.com/l/stcavk', 'platform': 'Gumroad', 'sort_order': 40, 'blurb': 'Eight Web3 and crypto analytics tools.', 'tag': 'Web3 · 8 works'}, {'slug': 'games-algorithms-dev-tools', 'name': 'Games, Algorithms and Dev Tools Bundle', 'category': 'games', 'price_usd': 9, 'purchase_url': 'https://azuhanjun.gumroad.com/l/udiwnc', 'platform': 'Gumroad', 'sort_order': 50, 'blurb': 'Thirty games, solvers and developer tools.', 'tag': 'Games & Tools · 30 works'}, {'slug': 'makefun-games-solvers', 'name': 'make.fun Games and Solvers', 'category': 'games', 'price_usd': 9, 'purchase_url': 'https://azuhanjun.gumroad.com/l/sehws', 'platform': 'Gumroad', 'sort_order': 60, 'blurb': 'Browser games, algorithm solvers and interactive tools.', 'tag': 'Games & Tools'}, {'slug': 'canyon-waterfall', 'name': 'Canyon Waterfall — 30s Demo', 'category': 'video', 'price_usd': 9, 'purchase_url': 'https://azuhanjun.gumroad.com/l/leqaw', 'platform': 'Gumroad', 'sort_order': 70, 'blurb': 'A 30-second cinematic waterfall video product with shareable result card.', 'tag': 'Video'}, {'slug': 'scientific-figure-templates', 'name': 'Scientific Figure Templates', 'category': 'templates', 'price_usd': 5, 'purchase_url': 'https://azuhanjun.gumroad.com/l/nthnzo', 'platform': 'Gumroad', 'sort_order': 80, 'blurb': 'Publication-ready scientific figure templates.', 'tag': 'Templates'}]
SEED_SERVICES = [{'slug': 'ml-modeling-forecasting', 'title': 'ML Modeling and Forecasting', 'blurb': 'Regression, classification and time-series models with train/test validation and a written readout.', 'price_usd': 49, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 10}, {'slug': 'control-optimization-mpc', 'title': 'Control Optimization and MPC', 'blurb': 'Model predictive control and constrained optimization for energy, building and process systems.', 'price_usd': 79, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 20}, {'slug': 'data-analysis-visualization', 'title': 'Data Analysis and Visualization', 'blurb': 'Exploratory analysis, statistics and reproducible Python or R reporting pipelines.', 'price_usd': 99, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 30}, {'slug': 'china-asia-bridge', 'title': 'China / Asia Market Bridge', 'blurb': 'Localization feedback, channel fit and payment-route planning for digital products and tools.', 'price_usd': 99, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 40}, {'slug': 'geospatial-gis', 'title': 'Geospatial Analytics and GIS', 'blurb': 'Spatial risk, shoreline change and environmental data pipelines.', 'price_usd': 149, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 50}, {'slug': 'web3-crypto-analytics', 'title': 'Web3 and Crypto Analytics', 'blurb': 'On-chain analytics tools and risk scoring on live data.', 'price_usd': 199, 'platform_url': None, 'platform': 'Fiverr / Contra', 'sort_order': 60}]
SEED_MENUS = [
    {"slug": "home", "label": "Home", "url": "#/home", "sort_order": 10},
    {"slug": "products", "label": "Products", "url": "#/products", "sort_order": 20},
    {"slug": "services", "label": "Services", "url": "#/services", "sort_order": 30},
    {"slug": "cases", "label": "Cases", "url": "#/cases", "sort_order": 40},
    {"slug": "about", "label": "About", "url": "#/about", "sort_order": 50},
    {"slug": "contact", "label": "Contact", "url": "#/contact", "sort_order": 60},
]
PRODUCTS = SEED_PRODUCTS  # backwards-compatible name


@contextmanager
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-8192")
    conn.execute("PRAGMA mmap_size=0")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                name TEXT NOT NULL,
                contact TEXT NOT NULL,
                project_type TEXT NOT NULL,
                budget TEXT,
                deadline TEXT,
                message TEXT NOT NULL,
                ip_hash TEXT NOT NULL,
                notify_status TEXT NOT NULL DEFAULT 'pending'
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                path TEXT NOT NULL,
                referrer_host TEXT,
                visitor_hash TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);
            CREATE INDEX IF NOT EXISTS idx_leads_created ON leads(created_at);

            CREATE TABLE IF NOT EXISTS products (
                slug TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
                price_usd REAL NOT NULL, purchase_url TEXT, platform TEXT,
                sort_order INTEGER NOT NULL DEFAULT 100,
                status TEXT NOT NULL DEFAULT 'active',
                blurb TEXT NOT NULL DEFAULT '', tag TEXT NOT NULL DEFAULT '',
                updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS services (
                slug TEXT PRIMARY KEY, title TEXT NOT NULL,
                blurb TEXT NOT NULL DEFAULT '', price_usd REAL NOT NULL,
                platform_url TEXT, platform TEXT,
                sort_order INTEGER NOT NULL DEFAULT 100,
                status TEXT NOT NULL DEFAULT 'active', updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS menus (
                slug TEXT PRIMARY KEY, label TEXT NOT NULL, url TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 100,
                status TEXT NOT NULL DEFAULT 'active',
                version INTEGER NOT NULL DEFAULT 1, updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
                entity TEXT NOT NULL, slug TEXT NOT NULL, field TEXT NOT NULL,
                old_value TEXT, new_value TEXT
            );
            """
        )
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('catalog_version','1')")
        conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version','3')")
        for table in ("products", "services"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "version" not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        lead_cols = {r[1] for r in conn.execute("PRAGMA table_info(leads)")}
        if "dedupe_hash" not in lead_cols:
            conn.execute("ALTER TABLE leads ADD COLUMN dedupe_hash TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_dedupe ON leads(dedupe_hash, created_at)")
        for it in SEED_PRODUCTS:
            conn.execute("INSERT OR IGNORE INTO products(slug,name,category,price_usd,purchase_url,platform,sort_order,status,blurb,tag) VALUES(?,?,?,?,?,?,?,?,?,?)",(it["slug"],it["name"],it["category"],it["price_usd"],it["purchase_url"],it["platform"],it["sort_order"],"active",it["blurb"],it["tag"]))
        for it in SEED_SERVICES:
            conn.execute("INSERT OR IGNORE INTO services(slug,title,blurb,price_usd,platform_url,platform,sort_order,status) VALUES(?,?,?,?,?,?,?,?)",(it["slug"],it["title"],it["blurb"],it["price_usd"],it["platform_url"],it["platform"],it["sort_order"],"active"))
        for it in SEED_MENUS:
            conn.execute("INSERT OR IGNORE INTO menus(slug,label,url,sort_order,status) VALUES(?,?,?,?,?)",(it["slug"],it["label"],it["url"],it["sort_order"],"active"))


def _hash(value: str) -> str:
    # Daily-rotating salt: hashes cannot be linked across days, raw IP/UA never stored.
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return hashlib.sha256(f"{day}:{value}".encode()).hexdigest()[:32]


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _catalog_version(conn) -> int:
    row = conn.execute("SELECT value FROM meta WHERE key='catalog_version'").fetchone()
    return int(row[0]) if row else 1


def _bump_catalog_version(conn) -> int:
    _catalog_cache.clear()
    conn.execute("INSERT INTO meta(key,value) VALUES('catalog_version','1') "
                 "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
    return _catalog_version(conn)


def _catalog_response(payload: dict, version: int, request: Request):
    etag = f'W/"azu-catalog-{version}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Vary": "Accept-Encoding"})
    body = dict(payload)
    body["catalog_version"] = version
    return JSONResponse(body, headers={
        "ETag": etag,
        "Cache-Control": f"public, max-age={CATALOG_CACHE_SECONDS}, stale-while-revalidate=300",
        "Vary": "Accept-Encoding",
    })


@app.get("/api/health")
def health():
    hit = _health_cache.get("h")
    if hit and time.time() - hit[0] < 5:
        return JSONResponse(hit[1], headers={"Cache-Control": "no-store"})
    try:
        with db() as conn:
            ok = conn.execute("SELECT 1").fetchone()[0]
            version = _catalog_version(conn)
        db_ok = ok == 1
    except Exception:
        db_ok, version = False, None
    payload = {"status": "ok" if db_ok else "degraded", "service": "azu-api",
         "db": "ok" if db_ok else "error", "catalog_version": version,
         "stats_enabled": STATS_ENABLED,
         "time_utc": datetime.now(timezone.utc).isoformat()}
    if db_ok:
        _health_cache["h"] = (time.time(), payload)
    return JSONResponse(payload, status_code=200 if db_ok else 503,
        headers={"Cache-Control": "no-store"})


@app.get("/api/products")
def list_products(request: Request, category: str | None = None):
    cache_key = f"products:{category or 'all'}"
    hit = _catalog_cache.get(cache_key)
    if hit and time.time() - hit[0] < CATALOG_CACHE_SECONDS:
        return _catalog_response(hit[1], hit[2], request)
    q = "SELECT * FROM products WHERE status='active'"
    args: tuple = ()
    if category is not None:
        q += " AND category=?"; args = (category,)
    q += " ORDER BY sort_order, slug"
    with db() as conn:
        items = [dict(r) for r in conn.execute(q, args).fetchall()]
        version = _catalog_version(conn)
    payload = {"count": len(items), "products": items,
            "note": "Checkout and delivery are handled by the platform (Gumroad)."}
    _catalog_cache[cache_key] = (time.time(), payload, version)
    return _catalog_response(payload, version, request)


@app.get("/api/products/{slug}")
def get_product(slug: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM products WHERE slug=? AND status='active'", (slug,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="product not found")
    return dict(row)


@app.get("/api/services")
def list_services(request: Request):
    hit = _catalog_cache.get("services")
    if hit and time.time() - hit[0] < CATALOG_CACHE_SECONDS:
        return _catalog_response(hit[1], hit[2], request)
    with db() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT * FROM services WHERE status='active' ORDER BY sort_order, slug").fetchall()]
        version = _catalog_version(conn)
    payload = {"count": len(items), "services": items,
            "note": "Founding one-time prices. Booking and payment stay on the platform."}
    _catalog_cache["services"] = (time.time(), payload, version)
    return _catalog_response(payload, version, request)


@app.get("/api/menus")
def list_menus(request: Request):
    hit = _catalog_cache.get("menus")
    if hit and time.time() - hit[0] < CATALOG_CACHE_SECONDS:
        return _catalog_response(hit[1], hit[2], request)
    with db() as conn:
        items = [dict(r) for r in conn.execute(
            "SELECT slug,label,url,sort_order,status,version,updated_at FROM menus"
            " WHERE status='active' ORDER BY sort_order, slug").fetchall()]
        version = _catalog_version(conn)
    payload = {"count": len(items), "menus": items}
    _catalog_cache["menus"] = (time.time(), payload, version)
    return _catalog_response(payload, version, request)


class LeadIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    contact: str = Field(min_length=3, max_length=120)
    project_type: str = Field(min_length=1, max_length=60)
    budget: str | None = Field(default=None, max_length=60)
    deadline: str | None = Field(default=None, max_length=60)
    message: str = Field(min_length=5, max_length=4000)
    website: str | None = Field(default=None, max_length=200)  # honeypot

    @field_validator("name", "contact", "project_type", "message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


def _notify_email(lead_id: int, lead: LeadIn) -> str:
    host = os.environ.get("AZU_SMTP_HOST", "")
    to_addr = os.environ.get("AZU_NOTIFY_TO", "")
    if not host or not to_addr:
        return "pending_no_smtp"
    try:
        msg = EmailMessage()
        msg["Subject"] = f"[AZU site] New lead #{lead_id}: {lead.project_type}"
        msg["From"] = os.environ.get("AZU_SMTP_FROM", to_addr)
        msg["To"] = to_addr
        msg.set_content(
            f"Name: {lead.name}\nContact: {lead.contact}\n"
            f"Project type: {lead.project_type}\nBudget: {lead.budget or '-'}\n"
            f"Deadline: {lead.deadline or '-'}\n\n{lead.message}\n"
        )
        port = int(os.environ.get("AZU_SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=10) as smtp:
            if os.environ.get("AZU_SMTP_STARTTLS", "1") == "1":
                smtp.starttls()
            user = os.environ.get("AZU_SMTP_USER", "")
            password = os.environ.get("AZU_SMTP_PASSWORD", "")
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
        return "sent"
    except Exception:
        return "failed"


@app.post("/api/leads", status_code=201)
def create_lead(lead: LeadIn, request: Request):
    if lead.website:  # honeypot filled -> silently accept, store nothing
        return {"ok": True, "id": None}
    ip_hash = _hash(_client_ip(request))
    _salt = (os.environ.get("AZU_DEDUPE_SALT") or ADMIN_TOKEN or "azu-dedupe").encode()
    dedupe_hash = hmac.new(
        _salt,
        (lead.contact.strip().lower() + "|" + " ".join(lead.message.lower().split())).encode(),
        hashlib.sha256).hexdigest()
    since = datetime.fromtimestamp(time.time() - 3600, timezone.utc).isoformat()
    dedupe_since = datetime.fromtimestamp(time.time() - DEDUPE_LEAD_HOURS * 3600, timezone.utc).isoformat()
    with db() as conn:
        recent = conn.execute(
            "SELECT COUNT(*) AS c FROM leads WHERE ip_hash=? AND created_at>=?",
            (ip_hash, since),
        ).fetchone()["c"]
        if recent >= RATE_LIMIT_LEADS_PER_HOUR:
            raise HTTPException(status_code=429, detail="too many submissions, try later")
        dup = conn.execute(
            "SELECT id FROM leads WHERE dedupe_hash=? AND created_at>=? ORDER BY id DESC LIMIT 1",
            (dedupe_hash, dedupe_since)).fetchone()
        if dup:
            return {"ok": True, "id": dup["id"], "duplicate": True,
                    "notify_status": "duplicate_not_resent", "reply_within": "24 hours"}
        cur = conn.execute(
            "INSERT INTO leads(created_at,name,contact,project_type,budget,deadline,"
            "message,ip_hash,dedupe_hash) VALUES(?,?,?,?,?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), lead.name, lead.contact,
             lead.project_type, lead.budget, lead.deadline, lead.message, ip_hash, dedupe_hash),
        )
        lead_id = cur.lastrowid
    status = _notify_email(lead_id, lead)
    with db() as conn:
        conn.execute("UPDATE leads SET notify_status=? WHERE id=?", (status, lead_id))
    return {"ok": True, "id": lead_id, "notify_status": status,
            "reply_within": "24 hours"}


class EventIn(BaseModel):
    event_type: str = Field(pattern=r"^(pageview|product_click|music_play|lead_submit)$")
    path: str = Field(min_length=1, max_length=200)
    referrer: str | None = Field(default=None, max_length=300)

    @field_validator("path")
    @classmethod
    def _path_ok(cls, v: str) -> str:
        if not v.startswith(("/", "#")):
            raise ValueError("path must start with / or #")
        return v


@app.post("/api/events", status_code=202)
def create_event(event: EventIn, request: Request):
    if not STATS_ENABLED:
        return {"ok": True, "degraded": "stats_disabled"}
    ref_host = None
    if event.referrer:
        m = re.match(r"https?://([^/]+)", event.referrer)
        ref_host = m.group(1) if m else None
    visitor = _hash(_client_ip(request) + "|" + request.headers.get("user-agent", ""))
    since = datetime.fromtimestamp(time.time() - 60, timezone.utc).isoformat()
    with db() as conn:
        recent = conn.execute(
            "SELECT COUNT(*) AS c FROM events WHERE visitor_hash=? AND created_at>=?",
            (visitor, since)).fetchone()["c"]
        if recent >= RATE_LIMIT_EVENTS_PER_MIN:
            raise HTTPException(status_code=429, detail="event rate limit")
        conn.execute(
            "INSERT INTO events(created_at,event_type,path,referrer_host,visitor_hash)"
            " VALUES(?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), event.event_type,
             event.path, ref_host, visitor),
        )
    return {"ok": True}


def _require_admin(token: str | None, request: Request | None = None) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="admin token not configured")
    if token != ADMIN_TOKEN:
        if request is not None:
            key = _hash(_client_ip(request))
            now = time.time()
            hits = [t for t in _admin_failures.get(key, []) if now - t < 900]
            hits.append(now)
            _admin_failures[key] = hits
            if len(hits) >= 10:
                raise HTTPException(status_code=429, detail="too many admin auth failures")
        raise HTTPException(status_code=401, detail="unauthorized")


@app.get("/api/stats/summary")
def stats_summary(days: int = 7, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    days = max(1, min(days, 90))
    since = datetime.fromtimestamp(time.time() - days * 86400, timezone.utc).isoformat()
    with db() as conn:
        by_type = conn.execute(
            "SELECT event_type, COUNT(*) AS c, COUNT(DISTINCT visitor_hash) AS v"
            " FROM events WHERE created_at>=? GROUP BY event_type", (since,),
        ).fetchall()
        top_paths = conn.execute(
            "SELECT path, COUNT(*) AS c FROM events WHERE created_at>=?"
            " AND event_type='pageview' GROUP BY path ORDER BY c DESC LIMIT 10",
            (since,),
        ).fetchall()
        leads = conn.execute(
            "SELECT COUNT(*) AS c FROM leads WHERE created_at>=?", (since,)
        ).fetchone()["c"]
    return {"days": days,
            "events": [dict(r) for r in by_type],
            "top_paths": [dict(r) for r in top_paths],
            "leads": leads}


@app.get("/api/leads")
def list_leads(limit: int = 50, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    limit = max(1, min(limit, 200))
    with db() as conn:
        rows = conn.execute(
            "SELECT id,created_at,name,contact,project_type,budget,deadline,message,"
            "notify_status FROM leads ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"count": len(rows), "leads": [dict(r) for r in rows]}


class ProductPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    category: str | None = None
    price_usd: float | None = Field(default=None, ge=0, le=100000)
    purchase_url: str | None = Field(default=None, max_length=500)
    platform: str | None = Field(default=None, max_length=60)
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    status: str | None = Field(default=None, pattern=r"^(active|hidden)$")
    blurb: str | None = Field(default=None, max_length=500)
    tag: str | None = Field(default=None, max_length=120)

    @field_validator("category")
    @classmethod
    def _cat(cls, v):
        if v is not None and v not in CATEGORIES:
            raise ValueError("category must be one of " + "/".join(CATEGORIES))
        return v

    @field_validator("purchase_url")
    @classmethod
    def _url(cls, v):
        if v is not None and v != "" and not v.startswith("https://"):
            raise ValueError("purchase_url must start with https://")
        return v or None


class ServicePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    blurb: str | None = Field(default=None, max_length=500)
    price_usd: float | None = Field(default=None, ge=0, le=100000)
    platform_url: str | None = Field(default=None, max_length=500)
    platform: str | None = Field(default=None, max_length=60)
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    status: str | None = Field(default=None, pattern=r"^(active|hidden)$")

    @field_validator("platform_url")
    @classmethod
    def _url(cls, v):
        if v is not None and v != "" and not v.startswith("https://"):
            raise ValueError("platform_url must start with https://")
        return v or None


def _apply_patch(table: str, slug: str, patch: BaseModel) -> dict:
    changes = patch.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="no fields to update")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        row = conn.execute(f"SELECT * FROM {table} WHERE slug=?", (slug,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        for field, value in changes.items():
            conn.execute(
                "INSERT INTO audit_log(created_at,entity,slug,field,old_value,new_value)"
                " VALUES(?,?,?,?,?,?)",
                (now, table, slug, field,
                 None if row[field] is None else str(row[field]),
                 None if value is None else str(value)))
            conn.execute(f"UPDATE {table} SET {field}=?, updated_at=?, version=version+1 WHERE slug=?",
                         (value, now, slug))
        catalog_version = _bump_catalog_version(conn)
        updated = conn.execute(f"SELECT * FROM {table} WHERE slug=?", (slug,)).fetchone()
    result = dict(updated)
    result["catalog_version"] = catalog_version
    return result


@app.patch("/api/admin/products/{slug}")
def patch_product(slug: str, patch: ProductPatch,
                  x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "product": _apply_patch("products", slug, patch)}


@app.patch("/api/admin/services/{slug}")
def patch_service(slug: str, patch: ServicePatch,
                  x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "service": _apply_patch("services", slug, patch)}



_SLUG_RE = r"^[a-z0-9][a-z0-9-]{1,63}$"


def _menu_url_ok(v: str) -> str:
    v = (v or "").strip()
    if v.startswith("https://") and len(v) <= 500 and " " not in v:
        return v
    if v.startswith("#/") and len(v) <= 120 and all(c.isalnum() or c in "-_/?=&" for c in v[2:]):
        return v
    raise ValueError("url must start with https:// or #/")


class ProductCreate(BaseModel):
    slug: str = Field(pattern=_SLUG_RE)
    name: str = Field(min_length=1, max_length=160)
    category: str
    price_usd: float = Field(ge=0, le=100000)
    purchase_url: str | None = Field(default=None, max_length=500)
    platform: str | None = Field(default="Gumroad", max_length=60)
    sort_order: int = Field(default=100, ge=0, le=10000)
    status: str = Field(default="active", pattern=r"^(active|hidden)$")
    blurb: str = Field(default="", max_length=500)
    tag: str = Field(default="", max_length=120)

    @field_validator("category")
    @classmethod
    def _cat(cls, v):
        if v not in CATEGORIES:
            raise ValueError("category must be one of " + "/".join(CATEGORIES))
        return v

    @field_validator("purchase_url")
    @classmethod
    def _url(cls, v):
        if v is not None and v != "" and not v.startswith("https://"):
            raise ValueError("purchase_url must start with https://")
        return v or None


class ServiceCreate(BaseModel):
    slug: str = Field(pattern=_SLUG_RE)
    title: str = Field(min_length=1, max_length=160)
    blurb: str = Field(default="", max_length=500)
    price_usd: float = Field(ge=0, le=100000)
    platform_url: str | None = Field(default=None, max_length=500)
    platform: str | None = Field(default=None, max_length=60)
    sort_order: int = Field(default=100, ge=0, le=10000)
    status: str = Field(default="active", pattern=r"^(active|hidden)$")

    @field_validator("platform_url")
    @classmethod
    def _url(cls, v):
        if v is not None and v != "" and not v.startswith("https://"):
            raise ValueError("platform_url must start with https://")
        return v or None


class MenuCreate(BaseModel):
    slug: str = Field(pattern=_SLUG_RE)
    label: str = Field(min_length=1, max_length=40)
    url: str = Field(min_length=2, max_length=500)
    sort_order: int = Field(default=100, ge=0, le=10000)
    status: str = Field(default="active", pattern=r"^(active|hidden)$")

    @field_validator("label")
    @classmethod
    def _label(cls, v):
        v = v.strip()
        if not v:
            raise ValueError("label cannot be empty")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v):
        return _menu_url_ok(v)


class MenuPatch(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=40)
    url: str | None = Field(default=None, min_length=2, max_length=500)
    sort_order: int | None = Field(default=None, ge=0, le=10000)
    status: str | None = Field(default=None, pattern=r"^(active|hidden)$")

    @field_validator("label")
    @classmethod
    def _label(cls, v):
        if v is not None:
            v = v.strip()
            if not v:
                raise ValueError("label cannot be empty")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v):
        return _menu_url_ok(v) if v is not None else v


def _admin_list(table: str, status: str) -> dict:
    if status not in ("all", "active", "hidden"):
        raise HTTPException(status_code=422, detail="status must be all, active or hidden")
    q = f"SELECT * FROM {table}"
    args: tuple = ()
    if status != "all":
        q += " WHERE status=?"; args = (status,)
    q += " ORDER BY sort_order, slug"
    with db() as conn:
        items = [dict(r) for r in conn.execute(q, args).fetchall()]
        version = _catalog_version(conn)
    return {"count": len(items), table: items, "catalog_version": version}


def _create_row(table: str, data: dict) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    cols = list(data.keys())
    with db() as conn:
        exists = conn.execute(f"SELECT slug FROM {table} WHERE slug=?", (data["slug"],)).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail="slug already exists")
        conn.execute(
            f"INSERT INTO {table}({','.join(cols)},updated_at) VALUES({','.join('?' * len(cols))},?)",
            tuple(data[c] for c in cols) + (now,))
        conn.execute(
            "INSERT INTO audit_log(created_at,entity,slug,field,old_value,new_value) VALUES(?,?,?,?,?,?)",
            (now, table, data["slug"], "__create__", None,
             json.dumps({k: data[k] for k in cols if k != "slug"}, ensure_ascii=False)[:1000]))
        version = _bump_catalog_version(conn)
        row = conn.execute(f"SELECT * FROM {table} WHERE slug=?", (data["slug"],)).fetchone()
    result = dict(row); result["catalog_version"] = version
    return result


@app.get("/api/admin/products")
def admin_products(status: str = "all", x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return _admin_list("products", status)


@app.get("/api/admin/services")
def admin_services(status: str = "all", x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return _admin_list("services", status)


@app.get("/api/admin/menus")
def admin_menus(status: str = "all", x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return _admin_list("menus", status)


@app.post("/api/admin/products", status_code=201)
def create_product(item: ProductCreate, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "product": _create_row("products", item.model_dump())}


@app.post("/api/admin/services", status_code=201)
def create_service(item: ServiceCreate, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "service": _create_row("services", item.model_dump())}


@app.post("/api/admin/menus", status_code=201)
def create_menu(item: MenuCreate, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "menu": _create_row("menus", item.model_dump())}


@app.patch("/api/admin/menus/{slug}")
def patch_menu(slug: str, patch: MenuPatch,
               x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token)
    return {"ok": True, "menu": _apply_patch("menus", slug, patch)}


_EXPORT_TABLES = {
    "leads": "SELECT id,created_at,name,contact,project_type,budget,deadline,message,notify_status FROM leads ORDER BY id",
    "products": "SELECT * FROM products ORDER BY sort_order, slug",
    "services": "SELECT * FROM services ORDER BY sort_order, slug",
    "audit_log": "SELECT * FROM audit_log ORDER BY id",
    "menus": "SELECT * FROM menus ORDER BY sort_order, slug",
}


@app.get("/api/admin/export/{table}")
def export_table(table: str, format: str = "json", request: Request = None,
                 x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token, request)
    if table not in _EXPORT_TABLES:
        raise HTTPException(status_code=404, detail="unknown export table")
    if format not in ("json", "csv"):
        raise HTTPException(status_code=422, detail="format must be json or csv")
    with db() as conn:
        rows = [dict(r) for r in conn.execute(_EXPORT_TABLES[table]).fetchall()]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if format == "json":
        return Response(json.dumps({"table": table, "exported_at": stamp, "rows": rows},
                                   ensure_ascii=False, indent=2),
                        media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="azu-{table}-{stamp}.json"',
                                 "Cache-Control": "no-store"})
    buf = io.StringIO()
    fields = list(rows[0].keys()) if rows else ["empty"]
    writer = csv.DictWriter(buf, fieldnames=fields, quoting=csv.QUOTE_MINIMAL)
    writer.writeheader()
    for row in rows:
        safe = {}
        for k, v in row.items():
            text = "" if v is None else str(v)
            if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
                text = "'" + text  # spreadsheet formula-injection guard
            safe[k] = text
        writer.writerow(safe)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="azu-{table}-{stamp}.csv"',
                                      "Cache-Control": "no-store"})


@app.exception_handler(HTTPException)
async def _http_exc(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
