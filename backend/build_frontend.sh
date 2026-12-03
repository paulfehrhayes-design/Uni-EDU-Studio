#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATIC_DIR="$PROJECT_DIR/backend/static"
STATE_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio"
BUILD_MARKER="$STATE_DIR/frontend-build.sha256"

if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js and npm are required to build the hosted frontend." >&2
  exit 1
fi
if [[ ! -d "$PROJECT_DIR/node_modules" ]]; then
  echo "Frontend dependencies are missing; run npm install before building." >&2
  exit 1
fi

BUILD_SIGNATURE="$(
  {
    sha256sum \
      "$PROJECT_DIR/package.json" \
      "$PROJECT_DIR/package-lock.json" \
      "$PROJECT_DIR/index.html" \
      "$PROJECT_DIR/vite.config.js" \
      "$PROJECT_DIR/postcss.config.js" \
      "$PROJECT_DIR/tailwind.config.js"
    find "$PROJECT_DIR/src" "$PROJECT_DIR/public" -type f -print0 \
      | sort -z | xargs -0 -r sha256sum
  } | sha256sum | awk '{print $1}'
)"
INDEX_SIGNATURE=""
if [[ -f "$STATIC_DIR/index.html" ]]; then
  INDEX_SIGNATURE="$(sha256sum "$STATIC_DIR/index.html" | awk '{print $1}')"
fi

if [[ -f "$STATIC_DIR/index.html" &&
      -f "$BUILD_MARKER" &&
      "$(cat "$BUILD_MARKER")" == "$BUILD_SIGNATURE"$'\n'"$INDEX_SIGNATURE" ]]; then
  echo "Hosted frontend matches the current source; skipping rebuild."
  exit 0
fi

mkdir -p "$STATIC_DIR" "$STATE_DIR"
STAGING_DIR="$(mktemp -d "$PROJECT_DIR/backend/static-build.XXXXXX")"
trap 'rm -rf "$STAGING_DIR"' EXIT

echo "Building hosted frontend from current source."
npm run build -- --outDir "$STAGING_DIR"
if [[ ! -s "$STAGING_DIR/index.html" ]]; then
  echo "Frontend build did not produce an index.html." >&2
  exit 1
fi

while IFS= read -r -d '' entry; do
  [[ "$(basename "$entry")" == "index.html" ]] && continue
  cp -a "$entry" "$STATIC_DIR/"
done < <(find "$STAGING_DIR" -mindepth 1 -maxdepth 1 -print0)

INDEX_TMP="$STATIC_DIR/.index.html.$$"
cp "$STAGING_DIR/index.html" "$INDEX_TMP"
mv -f "$INDEX_TMP" "$STATIC_DIR/index.html"
INDEX_SIGNATURE="$(sha256sum "$STATIC_DIR/index.html" | awk '{print $1}')"
printf '%s\n%s\n' "$BUILD_SIGNATURE" "$INDEX_SIGNATURE" > "$BUILD_MARKER"
echo "Hosted frontend is up to date."
