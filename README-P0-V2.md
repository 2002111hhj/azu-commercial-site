# AZU Commercial Site P0 V2.0 — local deliverable (not deployed)

Tokyo Azure (2vCPU/1GiB/30GiB) Nginx + FastAPI single worker + SQLite is the
sole authoritative source. Payment stays on Gumroad/Fiverr/Contra. Founding
lowest prices, six categories, music default off, English, signed AZU.
No paid services, no card, no R2. Secrets are placeholders only.

## Implemented
- Catalog data: SQLite products/services/audit_log/meta, seed INSERT OR IGNORE
  (admin edits never overwritten), row `version`, `catalog_version`, updated_at.
  Validation: price >= 0, links https only, category in six approved values.
- Public GET /api/products, /api/services: in-memory cache (60s default),
  weak ETag + Vary, Cache-Control, frontend API render + built-in fallback.
- Contact POST /api/leads: validation, honeypot, 5/hr IP-hash limit,
  HMAC dedupe (contact+message, 24h) returning duplicate flag, success/failure
  states in UI. SMTP unconfigured => notify_status=pending_no_smtp (not faked).
- Stats POST /api/events: pageview/product_click/music_play/lead_submit only,
  daily-rotating visitor hash (no raw IP/UA), 120/min limit, AZU_STATS_ENABLED
  kill switch, aggregated /api/stats/summary (admin).
- Hidden #/admin: token in sessionStorage only; edit title/price/link/category/
  status/sort for products and services; audit_log per field; export buttons.
- Admin export GET /api/admin/export/{leads|products|services|audit_log}
  ?format=csv|json, token auth, CSV formula-injection guard, no-store.
  Leads export contains PII: store privately.
- Hardening: WAL, busy_timeout 5s, 8MiB SQLite cache, mmap off, admin auth
  failure throttling, systemd MemoryHigh=650M/MemoryMax=750M, single worker.
- Nginx: rate zones (leads/events/admin/api), gzip, security headers,
  HTML no-cache, static 30d immutable, robots/sitemap cache. Zones file goes
  in http{} (/etc/nginx/conf.d/azu-zones.conf); locations in server block.
- SEO: canonical, OG/Twitter, JSON-LD, robots.txt, sitemap.xml (root only —
  hash routes are not separate crawlable URLs; real paths are P1).
- Images: site currently has no <img> (inline SVG). Policy/script:
  scripts/azu-optimize-images.sh (WebP q82, max 1600w, never enlarge,
  keep original if WebP not smaller, lazy-load + dimensions, OG PNG/JPEG).
- Backup/rollback/drill: scripts/azu-backup.sh (sqlite3 .backup snapshot,
  integrity_check, sha256, local 14d, Altare offsite, optional age encryption,
  flock, umask 077), azu-rollback.sh (pre-rollback snapshot, health check),
  azu-restore-drill.sh (temp restore, integrity, row counts).
  Encryption: set AZU_BACKUP_AGE_RECIPIENT (age PUBLIC key) + install age;
  AZU_BACKUP_REQUIRE_AGE=1 blocks unencrypted offsite. Without a recipient
  the script reports ENCRYPTION=none — never faked. AZU must provide recipient.
- Capacity: scripts/azu-loadtest.py, thresholds p95<800ms, errors<1%.
  Degradation: AZU_STATS_ENABLED=0, raise AZU_CATALOG_CACHE_SECONDS,
  keep one worker. Local shared-CPU dev VM: concurrency 10 passed
  (p95 ~455ms), concurrency 20 p95 ~1.0-1.2s over threshold — retest on
  Tokyo at low peak before claiming capacity.

## Free-server tiering (all usable, graded)
- Tokyo Azure: sole authority — writes, leads PII, admin, audit, events,
  catalog_version, secrets. Never move these off Tokyo.
- Altare (Singapore): encrypted offsite backup + background jobs only.
- Cloudflare Workers + D1/KV: edge READ-ONLY catalog mirror design (P1):
  Tokyo snapshot -> Worker cron verifies version/checksum -> KV latest;
  no writes, no PII, no R2, images stay on Tokyo.
- GitHub Pages: non-transaction portfolio only.
- InstaBox: batch/image/report jobs, no prod PII, no direct DB.
- x10: auxiliary/static pages. PythonAnywhere/Neon/Supabase: experiments
  with synthetic data only. Azure student DB: off by default.

## Remaining P1
1. Workers+D1/KV edge read-only mirror implementation + stale fallback.
2. Real paths (/products etc.) + per-page SEO/OG image PNG.
3. Monitoring/alerts (disk/memory/backup age/5xx), retention cleanup jobs.
4. SMTP notification once AZU provides host/user/app-password via secure env.
5. Fiverr full gig link (unknown, not fabricated; fill in #/admin).
6. Age recipient from AZU -> encrypted offsite mandatory + decrypt drill.
7. CSP report-only -> enforce; dependency audit; Tokyo low-peak load/soak.

## Deploy notes for parent agent
Do not push from here. Parent: apply patch, push main (Tokyo pulls index.html),
run deploy/install-backend.sh on Tokyo, add nginx zones+locations, nginx -t,
reload, public acceptance: health/products/services/contact/admin edit+restore
founding price/export, then close pages.
