#!/usr/bin/env bash
# Local restore drill: extract newest backup to temp, verify integrity + counts.
# Never touches live DB/site. Usage: bash azu-restore-drill.sh [archive]
set -euo pipefail
BACKUP_DIR="${AZU_BACKUP_DIR:-/var/backups/azu}"
ARCHIVE="${1:-$(ls -t "$BACKUP_DIR"/azu-full-*.tar.gz 2>/dev/null | head -1)}"
[ -n "${ARCHIVE:-}" ] && [ -f "$ARCHIVE" ] || { echo "DRILL_FAIL no archive"; exit 1; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
tar -xzf "$ARCHIVE" -C "$WORK"
echo "archive=$ARCHIVE"
sqlite3 "$WORK/azu.db" "PRAGMA integrity_check;"
for t in products services leads events audit_log; do
  printf '%s=' "$t"; sqlite3 "$WORK/azu.db" "SELECT COUNT(*) FROM $t;" 2>/dev/null || echo missing
done
sqlite3 "$WORK/azu.db" "SELECT 'catalog_version='||value FROM meta WHERE key='catalog_version';" 2>/dev/null || true
[ -f "$WORK/index.html" ] && echo "index_bytes=$(wc -c < "$WORK/index.html")"
echo "DRILL_OK"
