# AZU Commercial Site — Light Backend (P0)

FastAPI + SQLite on the Tokyo VPS. Payment and delivery stay on platforms
(Gumroad); this backend never handles money, accounts, or files.

## Endpoints
- `GET  /api/health` — health check (compatible with the old demo-api shape)
- `GET  /api/products[?category=ml|web3|gis|games|video|templates]` — 8 products, platform purchase links
- `GET  /api/products/{slug}` — one product
- `POST /api/leads` — demand form {name, contact, project_type, budget?, deadline?, message, website(honeypot)}
  - stored in SQLite, optional SMTP email notification, 5/hour/IP-hash rate limit
- `POST /api/events` — {event_type: pageview|product_click|music_play|lead_submit, path, referrer?}
  - raw IP/UA never stored; daily-rotating hash only
- `GET  /api/stats/summary?days=7` — header `X-Admin-Token` required
- `GET  /api/leads?limit=50` — header `X-Admin-Token` required

## Layout in repo (2002111hhj/azu-commercial-site)
- `backend/app.py`, `backend/requirements.txt`
- `deploy/azu-api.service`, `deploy/nginx-azu-api.conf`,
  `deploy/azu-api.env.example`, `deploy/frontend-snippet.html`,
  `deploy/install-backend.sh`
- `tests/test_app.py`

## Install on Tokyo VPS (one time, then idempotent re-runs)
See `deploy/install-backend.sh` header. Summary: code to /opt/azu-api,
venv, DB dir /var/lib/azu-api, env /etc/azu-api.env (600, fill SMTP +
admin token), systemd azu-api on 127.0.0.1:8001, nginx `location /api/`
proxy, `nginx -t` before reload, old demo-api kept until /api/health
verified on the new service, then demo-api can be disabled.

## Frontend
Paste `deploy/frontend-snippet.html` into index.html Contact section.
Until then the API works standalone; the form/stats just have no caller.

## Backup
SQLite file /var/lib/azu-api/azu.db — add to the existing daily backup set.
