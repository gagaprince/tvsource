#!/bin/bash

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HOST="${TVSOURCE_ADULT_HOST:-gagaprince}"
CONFIG="${1:-$ROOT/adult/output/config.cloud.local.json}"

if [[ ! -f "$CONFIG" ]]; then
    printf 'Config not found: %s\n' "$CONFIG" >&2
    exit 1
fi

REMOTE_DIR="$(ssh -o BatchMode=yes "$HOST" 'mktemp -d /tmp/tvsource-adult-deploy.XXXXXX')"

upload() {
    local name="$1"
    local source="$2"
    ssh -o BatchMode=yes "$HOST" "cat > '$REMOTE_DIR/$name'" < "$source"
}

upload config.json "$CONFIG"
upload landing.html "$ROOT/adult/deploy/landing.html"
upload locations.conf.template "$ROOT/adult/deploy/tvsource-adult-locations.conf.template"
upload zone.conf "$ROOT/adult/deploy/tvsource-adult-zone.conf"
upload install.py "$ROOT/adult/deploy/install_cloud_preview.py"
upload service.template "$ROOT/adult/deploy/tvsource-adult.service"

tar -czf - -C "$ROOT/adult" scripts sources/vod_candidates.json sources/category_policy.json sources/custom_sites.json | \
    ssh -o BatchMode=yes "$HOST" "mkdir -p '$REMOTE_DIR/code' && tar -xzf - -C '$REMOTE_DIR/code'"

JARS="$(python3 - "$CONFIG" <<'PY'
import json
import os
import sys
import urllib.parse

document = json.load(open(sys.argv[1], encoding="utf-8"))
for site in document.get("sites", []):
    if site.get("type") != 3:
        continue
    path = urllib.parse.urlsplit(site["jar"]).path
    name = os.path.basename(path)
    if not name:
        raise SystemExit("custom jar has no filename")
    print("jar/" + name)
PY
)"

for relative in $JARS; do
    ssh -o BatchMode=yes "$HOST" "mkdir -p '$REMOTE_DIR/jar'"
    upload "$relative" "$ROOT/adult/output/$relative"
done

ssh -o BatchMode=yes "$HOST" \
    "python3 '$REMOTE_DIR/install.py' --config '$REMOTE_DIR/config.json' --landing '$REMOTE_DIR/landing.html' --template '$REMOTE_DIR/locations.conf.template' --zone '$REMOTE_DIR/zone.conf' --code '$REMOTE_DIR/code' --jars '$REMOTE_DIR/jar' --service '$REMOTE_DIR/service.template'"
