#!/bin/sh
set -eu
cd "$(dirname "$0")"
unset CONTROL_PLANE_API_KEY CONTROL_PLANE_TUNNEL_ID
if [ ! -x .venv/bin/python ]; then
    echo "Create .venv and install this project first (see docs/deployment.md)" >&2
    exit 1
fi
exec ./deploy/macos/dotlink serve
