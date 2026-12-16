"""AZU commercial site light backend (P0).

FastAPI + SQLite. Scope: lead (需求) form, product catalog API,
privacy-light visit/event stats, optional SMTP email notification.
Payment/delivery stay on platforms (Gumroad etc.) — no checkout here.
Secrets come only from environment variables; none are stored in code.
"""
from __future__ import annotations

import hashlib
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
from fastapi.responses import JSONResponse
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
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Admin-Token"],
)

# Product catalog mirrors the live site (8 items, 6 categories).
# purchase_url points to the platform checkout; payment is never handled here.
PRODUCTS = [
    {"slug": "canyon-waterfall", "name": "Canyon Waterfall — 30s Cinematic Video",
     "category": "video", "price_usd": 9,
     "purchase_url": "https://azuhanjun.gumroad.com/l/leqaw", "platform": "Gumroad"},
    {"slug": "shoreprint-global", "name": "Shoreprint Global",
     "category": "gis", "price_usd": 9,
     "purchase_url": "https://azuhanjun.gumroad.com/l/unvojv", "platform": "Gumroad"},
    {"slug": "makefun-games-solvers", "name": "make.fun Games and Solvers",
     "category": "games", "price_usd": 9,
     "purchase_url": "https://azuhanjun.gumroad.com/l/lynhoq", "platform": "Gumroad"},
    {"slug": "ml-data-science-bundle", "name": "ML and Data Science Works Bundle",
     "category": "ml", "price_usd": 19,
     "purchase_url": "https://azuhanjun.gumroad.com/l/stcavk", "platform": "Gumroad"},
    {"slug": "web3-crypto-tools-bundle", "name": "Web3 and Crypto Tools Bundle",
     "category": "web3", "price_usd": 19,
     "purchase_url": "https://azuhanjun.gumroad.com/l/udiwnc", "platform": "Gumroad"},
    {"slug": "scientific-data-gis-bundle", "name": "Scientific Data and GIS Bundle",
     "category": "gis", "price_usd": 9,
     "purchase_url": "https://azuhanjun.gumroad.com/l/sehws", "platform": "Gumroad"},
    {"slug": "games-algorithms-dev-tools", "name": "Games Algorithms and Dev Tools Bundle",
     "category": "games", "price_usd": 9,
     "purchase_url": "https://azuhanjun.gumroad.com/l/rqlky", "platform": "Gumroad"},
    {"slug": "scientific-figure-templates", "name": "Scientific Figure Templates",
     "category": "templates", "price_usd": 5,
     "purchase_url": "https://azuhanjun.gumroad.com/l/nthnzo", "platform": "Gumroad"},
]


@contextmanager
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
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
            """
        )


def _hash(value: str) -> str:
    # Daily-rotating salt: hashes cannot be linked across days, raw IP/UA never stored.
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return hashlib.sha256(f"{day}:{value}".encode()).hexdigest()[:32]


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "azu-api",
            "time_utc": datetime.now(timezone.utc).isoformat()}


@app.get("/api/products")
def list_products(category: str | None = None):
    items = [p for p in PRODUCTS if category is None or p["category"] == category]
    return {"count": len(items), "products": items,
            "note": "Checkout and delivery are handled by the platform (Gumroad)."}


@app.get("/api/products/{slug}")
def get_product(slug: str):
    for p in PRODUCTS:
        if p["slug"] == slug:
            return p
    raise HTTPException(status_code=404, detail="product not found")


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
    since = datetime.fromtimestamp(time.time() - 3600, timezone.utc).isoformat()
    with db() as conn:
        recent = conn.execute(
            "SELECT COUNT(*) AS c FROM leads WHERE ip_hash=? AND created_at>=?",
            (ip_hash, since),
        ).fetchone()["c"]
        if recent >= RATE_LIMIT_LEADS_PER_HOUR:
            raise HTTPException(status_code=429, detail="too many submissions, try later")
        cur = conn.execute(
            "INSERT INTO leads(created_at,name,contact,project_type,budget,deadline,"
            "message,ip_hash) VALUES(?,?,?,?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), lead.name, lead.contact,
             lead.project_type, lead.budget, lead.deadline, lead.message, ip_hash),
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
    ref_host = None
    if event.referrer:
        m = re.match(r"https?://([^/]+)", event.referrer)
        ref_host = m.group(1) if m else None
    visitor = _hash(_client_ip(request) + "|" + request.headers.get("user-agent", ""))
    with db() as conn:
        conn.execute(
            "INSERT INTO events(created_at,event_type,path,referrer_host,visitor_hash)"
            " VALUES(?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), event.event_type,
             event.path, ref_host, visitor),
        )
    return {"ok": True}


def _require_admin(token: str | None) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="admin token not configured")
    if token != ADMIN_TOKEN:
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


@app.exception_handler(HTTPException)
async def _http_exc(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
