#!/bin/sh
# Installs the Horoscode skill for the coding agents on this machine. Nothing else is changed.
set -e
REPO="${PRAXOS_AUDIT_REPO:-https://github.com/praxosAi/horoscode}"
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Horoscode needs Python 3.9 or newer. Install Python, or use: uvx horoscode"; exit 1; }
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Fetching $REPO"
curl -fsSL "$REPO/archive/refs/heads/main.tar.gz" | tar -xz -C "$TMP"
"$PY" "$TMP"/*/install.py "$@"
