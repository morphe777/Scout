#!/usr/bin/env bash
# End-to-end tests: the real app, a throw-away database, a fake outside world (tests/fake.py),
# browsers of the official Playwright image. Build the front first: pnpm run build.
set -euo pipefail
cd "$(dirname "$0")/../.."
TMP="$(mktemp -d)"
.venv/bin/python tests/fake_app.py --port 4649 --data "$TMP/data" --slow 0.15 > "$TMP/app.log" 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true; rm -rf "$TMP"' EXIT
for _ in $(seq 100); do grep -q "Fake Scout ready" "$TMP/app.log" && break; sleep 0.2; done
CODE="$(grep -oP 'setup code: \K\S+' "$TMP/app.log")"
VERSION="$(node -p 'require("./web/node_modules/@playwright/test/package.json").version')"
docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e E2E_SETUP_CODE="$CODE" -v "$PWD/web:/work" -w /work \
  "mcr.microsoft.com/playwright:v${VERSION}-noble" npx playwright test "$@"
