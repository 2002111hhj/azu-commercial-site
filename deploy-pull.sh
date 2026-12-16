#!/usr/bin/env bash
set -euo pipefail
URL="https://raw.githubusercontent.com/2002111hhj/azu-commercial-site/main/index.html"
TARGET="/var/www/azu/index.html"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
curl -fsSL --retry 3 --max-time 30 "$URL" -o "$TMP"
# sanity: must look like our page, 8 product cards, no school names
grep -q "AZU" "$TMP"
test "$(grep -c 'product-card' "$TMP")" -ge 8
if grep -q "西南交通大学\|西南民族大学" "$TMP"; then echo "school name found, abort" >&2; exit 1; fi
NEW_HASH="$(sha256sum "$TMP" | awk '{print $1}')"
OLD_HASH="$(sha256sum "$TARGET" 2>/dev/null | awk '{print $1}' || echo none)"
if [ "$NEW_HASH" = "$OLD_HASH" ]; then echo "unchanged $NEW_HASH"; exit 0; fi
cp -a "$TARGET" "$TARGET.bak-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
install -m 644 "$TMP" "$TARGET"
echo "deployed $NEW_HASH (was $OLD_HASH)"
# keep only last 10 backups
ls -t "$TARGET".bak-* 2>/dev/null | tail -n +11 | xargs -r rm -f
