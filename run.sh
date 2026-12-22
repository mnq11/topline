#!/usr/bin/env sh
# Topline — local development server (Python 3.8+, no dependencies).
cd "$(dirname "$0")" || exit 1
export TOPLINE_DEV="${TOPLINE_DEV:-1}"
export TOPLINE_DEMO="${TOPLINE_DEMO:-1}"
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python
echo "Starting Topline - the address is printed below (nearest free port from ${PORT:-8080})."
exec $PY server/app.py
