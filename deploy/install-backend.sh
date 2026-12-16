#!/usr/bin/env bash
# AZU light backend installer for the Tokyo VPS. Idempotent.
# Run as root (sudo bash install-backend.sh) from a checkout of
# 2002111hhj/azu-commercial-site, or after copying backend/ + deploy/ over.
# It does NOT touch payment, certificates, SSH, or the static site files.
# Nginx: you must add the /api/ location (deploy/nginx-azu-api.conf) into
# the azu.qd.je server block yourself, then nginx -t && systemctl reload nginx.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
install -d -o azu -g azu /opt/azu-api /var/lib/azu-api
install -m 644 "$SRC_DIR/backend/app.py" /opt/azu-api/app.py
install -m 644 "$SRC_DIR/backend/requirements.txt" /opt/azu-api/requirements.txt
install -d /usr/local/sbin
for f in "$SRC_DIR"/scripts/azu-*.sh "$SRC_DIR"/scripts/azu-*.py; do
  [ -f "$f" ] && install -m 755 "$f" "/usr/local/sbin/$(basename "$f")"
done
# Static SEO files into site root (does not overwrite index.html here;
# index.html ships via the existing Tokyo pull from main).
if [ -d /var/www/azu ]; then
  [ -f "$SRC_DIR/static/robots.txt" ] && install -m 644 "$SRC_DIR/static/robots.txt" /var/www/azu/robots.txt
  [ -f "$SRC_DIR/static/sitemap.xml" ] && install -m 644 "$SRC_DIR/static/sitemap.xml" /var/www/azu/sitemap.xml
fi
[ -f "$SRC_DIR/deploy/logrotate-azu" ] && install -m 644 "$SRC_DIR/deploy/logrotate-azu" /etc/logrotate.d/azu
[ -f "$SRC_DIR/deploy/nginx-azu-zones.conf" ] && install -m 644 "$SRC_DIR/deploy/nginx-azu-zones.conf" /etc/nginx/conf.d/azu-zones.conf

if [ ! -x /opt/azu-api/.venv/bin/python ]; then
  python3 -m venv /opt/azu-api/.venv
fi
/opt/azu-api/.venv/bin/pip install --quiet --upgrade pip
/opt/azu-api/.venv/bin/pip install --quiet -r /opt/azu-api/requirements.txt
chown -R azu:azu /opt/azu-api /var/lib/azu-api

if [ ! -f /etc/azu-api.env ]; then
  install -m 600 "$SRC_DIR/deploy/azu-api.env.example" /etc/azu-api.env
  echo "Created /etc/azu-api.env from example — fill AZU_ADMIN_TOKEN and SMTP, then restart azu-api."
fi

install -m 644 "$SRC_DIR/deploy/azu-api.service" /etc/systemd/system/azu-api.service
systemctl daemon-reload
systemctl enable azu-api
systemctl restart azu-api
sleep 2
curl -fsS http://127.0.0.1:8001/api/health
echo
curl -fsS "http://127.0.0.1:8001/api/products" | head -c 300
echo
echo "Backend up on 127.0.0.1:8001. Next: add nginx /api/ location, nginx -t, reload,"
echo "then verify https://azu.qd.je/api/health and https://azu.qd.je/api/products."
echo "Keep demo-api running until the public /api/health check passes on azu-api."
