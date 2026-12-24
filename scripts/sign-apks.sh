#!/usr/bin/env bash
# Sign the phone apps' new versions with the release key. Run by scripts/deploy.sh:
# the dashboard leaves each APK it fetches as <app>-<version>.unsigned and asks for
# a run; signed, it becomes the .apk that phones are offered (app/routes/phone_apps.py).
#
# The key stays in keys/, beside the folder of repos. Signing happens in a container
# with no network, which sees only the key and the APKs.
#
# Env:
#   SIGNING_KEYS_DIR  the folder with the key and its password (default ~/keys)

set -euo pipefail

STACK_DIR=$(cd "$(dirname "$0")/../.." && pwd)
KEYS_DIR=${SIGNING_KEYS_DIR:-$(dirname "$STACK_DIR")/keys}
APKS_DIR=${PHONE_APPS_HOST_DIR:-$STACK_DIR/dashboard/data/phone-apps}
KEY=doc-scanner-release   # every phone app's: Capture was the first

shopt -s nullglob
waiting=("$APKS_DIR"/*/*.unsigned)
(( ${#waiting[@]} )) || exit 0

if ! docker image inspect apk-signer:1 >/dev/null 2>&1; then
  docker build -q -t apk-signer:1 - >/dev/null <<'EOF'
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends apksigner && rm -rf /var/lib/apt/lists/*
EOF
fi

failed=0
for apk in "${waiting[@]}"; do
  file=${apk#"$APKS_DIR"/}
  if docker run --rm --network none -v "$KEYS_DIR:/keys:ro" -v "$APKS_DIR:/apks" apk-signer:1 sh -ec '
    out="${1%.unsigned}"
    apksigner sign --ks "/keys/$2.p12" --ks-pass "file:/keys/$2.password" --v4-signing-enabled false \
      --out "$out.signing" "$1"
    apksigner verify "$out.signing"
    mv "$out.signing" "$out.apk"
    rm "$1"' sh "/apks/$file" "$KEY"; then
    echo "signed ${file%.unsigned}"
  else
    echo "couldn't sign $file" >&2
    failed=1
  fi
done
exit "$failed"
