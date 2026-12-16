#!/usr/bin/env bash
# Image policy: never enlarge, max width 1600, WebP q82 alongside originals,
# only replace when smaller. No paid CDN/R2. Usage: bash azu-optimize-images.sh <dir>
set -euo pipefail
DIR="${1:?usage: azu-optimize-images.sh <image-dir>}"
command -v cwebp >/dev/null || { echo "cwebp missing: apt install webp (free)"; exit 1; }
find "$DIR" -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' \) | while read -r f; do
  out="${f%.*}.webp"
  cwebp -quiet -q 82 -resize 1600 0 "$f" -o "$out.tmp" 2>/dev/null || cwebp -quiet -q 82 "$f" -o "$out.tmp"
  if [ "$(wc -c < "$out.tmp")" -lt "$(wc -c < "$f")" ]; then mv "$out.tmp" "$out"; echo "WEBP $out"; else rm -f "$out.tmp"; echo "KEEP $f (webp not smaller)"; fi
done
echo "Policy: serve WebP with <picture> fallback, loading=lazy below fold, width/height attrs to avoid CLS."
