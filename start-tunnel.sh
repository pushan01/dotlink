#!/bin/sh
set -eu
exec "$(dirname "$0")/deploy/start-tunnel.sh"
