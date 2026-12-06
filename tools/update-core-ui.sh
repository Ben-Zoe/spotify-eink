#!/usr/bin/env bash
# Holt die gebauten Dateien von core-ui (github.com/Ben-Zoe/core-ui) nach web/vendor/core-ui.
# Aufruf: tools/update-core-ui.sh [Pfad zu einem core-ui-Klon]   (ohne Pfad: frischer Klon von GitHub)
set -euo pipefail
cd "$(dirname "$0")/.."
src="${1:-}"
if [ -z "$src" ]; then
  src="$(mktemp -d)"; trap 'rm -rf "$src"' EXIT
  git clone -q --depth 1 https://github.com/Ben-Zoe/core-ui "$src"
fi
mkdir -p web/vendor/core-ui
cp "$src/dist/core-ui.css" "$src/dist/core-ui.js" web/vendor/core-ui/
ver="$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['version'])" "$src/package.json")"
echo "$ver $(git -C "$src" rev-parse --short HEAD)" > web/vendor/core-ui/VERSION
echo "core-ui $(cat web/vendor/core-ui/VERSION) übernommen"
