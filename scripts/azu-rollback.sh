#!/usr/bin/env bash
# Roll back site + backend code + DB from a backup archive. Usage:
#   sudo bash azu-rollback.sh /var/backups/azu/azu-full-YYYYMMDDTHHMMSSZ.tar.gz
# Takes a pre-rollback snapshot first. Does not touch certs, SSH, DNS or payment.
set -euo pipefail
ARCHIVE="${1:?usage: azu-rollback.sh <archive.tar.gz>}"
SITE_DIR="${AZU_SITE_DIR:-/var/www/azu}"; API_DIR="${AZU_API_DIR:-/opt/azu-api}"
DB_PATH="${AZU_DB_PATH:-/var/lib/azu-api/azu.db}"
[ -f "$ARCHIVE.sha256" ] && (cd "$(dirname "$ARCHIVE")" && sha256sum -c "$(basename "$ARCHIVE").sha256")
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
tar -xzf "$ARCHIVE" -C "$WORK"
sqlite3 "$WORK/azu.db" "PRAGMA integrity_check;" | grep -qx ok
echo "Pre-rollback snapshot:"; AZU_ALTARE_HOST= bash "$(dirname "$0")/azu-backup.sh" || true
systemctl stop azu-api || true
[ -f "$WORK/index.html" ] && install -m 644 "$WORK/index.html" "$SITE_DIR/index.html"
[ -f "$WORK/app.py" ] && install -m 644 "$WORK/app.py" "$API_DIR/app.py"
install -m 600 -o azu -g azu "$WORK/azu.db" "$DB_PATH"; rm -f "$DB_PATH-wal" "$DB_PATH-shm"
systemctl start azu-api; sleep 2
curl -fsS http://127.0.0.1:8001/api/health; echo
nginx -t && systemctl reload nginx
echo "ROLLBACK_OK $ARCHIVE"
