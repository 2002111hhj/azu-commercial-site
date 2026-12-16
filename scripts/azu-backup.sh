#!/usr/bin/env bash
# AZU daily backup: local 14 days + Altare offsite. No secrets in this script.
# Env placeholders (set in /etc/azu-api.env or cron env, never commit values):
#   AZU_SITE_DIR=/var/www/azu  AZU_API_DIR=/opt/azu-api  AZU_DB_PATH=/var/lib/azu-api/azu.db
#   AZU_BACKUP_DIR=/var/backups/azu  AZU_ALTARE_HOST=sg-sgp05.altare.global
#   AZU_ALTARE_PORT=30460  AZU_ALTARE_KEY=/home/azu/.ssh/altare_ed25519
#   AZU_BACKUP_AGE_RECIPIENT=  (optional age public key; empty = no encryption, reported)
set -euo pipefail
umask 077
SITE_DIR="${AZU_SITE_DIR:-/var/www/azu}"; API_DIR="${AZU_API_DIR:-/opt/azu-api}"
DB_PATH="${AZU_DB_PATH:-/var/lib/azu-api/azu.db}"; BACKUP_DIR="${AZU_BACKUP_DIR:-/var/backups/azu}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"
exec 9>"$BACKUP_DIR/.lock"; flock -n 9 || { echo "BACKUP_SKIP another backup running"; exit 0; }
# Consistent SQLite snapshot (never copy a live WAL DB file directly).
sqlite3 "$DB_PATH" ".backup '$WORK/azu.db'"
sqlite3 "$WORK/azu.db" "PRAGMA integrity_check;" | grep -qx ok
cp -a "$SITE_DIR/index.html" "$WORK/index.html" 2>/dev/null || true
cp -a "$API_DIR/app.py" "$WORK/app.py" 2>/dev/null || true
[ -f "$SITE_DIR/robots.txt" ] && cp -a "$SITE_DIR/robots.txt" "$WORK/" || true
[ -f "$SITE_DIR/sitemap.xml" ] && cp -a "$SITE_DIR/sitemap.xml" "$WORK/" || true
ARCHIVE="$BACKUP_DIR/azu-full-$STAMP.tar.gz"
tar -czf "$ARCHIVE" -C "$WORK" .
chmod 600 "$ARCHIVE"; (cd "$BACKUP_DIR" && sha256sum "$(basename "$ARCHIVE")" > "$(basename "$ARCHIVE").sha256")
find "$BACKUP_DIR" -name 'azu-full-*.tar.gz' -mtime +14 -delete
find "$BACKUP_DIR" -name 'azu-full-*.sha256' -mtime +14 -delete
UPLOAD="$ARCHIVE"
if [ -n "${AZU_BACKUP_AGE_RECIPIENT:-}" ] && command -v age >/dev/null; then
  age -r "$AZU_BACKUP_AGE_RECIPIENT" -o "$ARCHIVE.age" "$ARCHIVE"; chmod 600 "$ARCHIVE.age"; UPLOAD="$ARCHIVE.age"
  echo "ENCRYPTION=age"
else
  echo "ENCRYPTION=none (set AZU_BACKUP_AGE_RECIPIENT + install age to enable; not faked)"
fi
if [ -n "${AZU_ALTARE_HOST:-}" ] && [ "${AZU_BACKUP_REQUIRE_AGE:-0}" = "1" ] && [ "$UPLOAD" = "$ARCHIVE" ]; then
  echo "OFFSITE=blocked AZU_BACKUP_REQUIRE_AGE=1 but no age recipient/binary; local backup kept"
elif [ -n "${AZU_ALTARE_HOST:-}" ]; then
  scp -P "${AZU_ALTARE_PORT:-30460}" -i "${AZU_ALTARE_KEY:-/home/azu/.ssh/altare_ed25519}" \
      -o BatchMode=yes -o ConnectTimeout=15 "$UPLOAD" "$ARCHIVE.sha256" \
      "root@${AZU_ALTARE_HOST}:/root/azu-backups/"
  ssh -p "${AZU_ALTARE_PORT:-30460}" -i "${AZU_ALTARE_KEY:-/home/azu/.ssh/altare_ed25519}" \
      -o BatchMode=yes "root@${AZU_ALTARE_HOST}" \
      "cd /root/azu-backups && ls -t azu-full-*.tar.gz* | tail -n +15 | xargs -r rm -f"
  echo "OFFSITE=altare ok"
else
  echo "OFFSITE=skipped (AZU_ALTARE_HOST unset)"
fi
echo "BACKUP_OK $ARCHIVE"
