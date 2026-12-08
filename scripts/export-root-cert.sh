#!/bin/sh
# Copy the office certificate authority's root certificate out of the caddy container,
# so it can be installed on every office computer and phone (docs/https.md).
# Usage: scripts/export-root-cert.sh [output file]
set -eu
out="${1:-openburo-root.crt}"
docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > "$out"
echo "Saved: $out"
echo "Check this fingerprint on each device before you trust the certificate:"
openssl x509 -in "$out" -noout -fingerprint -sha256 2>/dev/null \
  || echo "  (openssl not installed: compare the file's SHA-256 shown by the device instead)"
