#!/bin/sh
# Foreground launcher for DotLink's shared HTTP endpoint. See docs/chatgpt-tunnel.md.
set -eu
umask 077
: "${CONTROL_PLANE_TUNNEL_ID:?Set your OpenAI tunnel ID}"
: "${CONTROL_PLANE_API_KEY:?Set a restricted tunnel runtime key}"
port=${DOTLINK_PORT:-${DOTLINK_LOCAL_PORT:-${PORT:-8767}}}
case "$port" in
  0*|*[!0-9]*|??????*) echo 'Invalid port' >&2; exit 2 ;;
esac
[ "$port" -le 65535 ] || { echo 'Invalid port' >&2; exit 2; }
client=$(command -v tunnel-client) || { echo 'Install tunnel-client first' >&2; exit 1; }
unset DOTLINK_ADMIN_KEY DOTLINK_MASTER_KEY DOTLINK_SETUP_KEY MCP_SERVER_URL MCP_COMMAND OPENAI_ADMIN_KEY OPENAI_API_KEY
exec "$client" run --control-plane.tunnel-id "$CONTROL_PLANE_TUNNEL_ID" \
  --mcp.server-url "http://127.0.0.1:$port/mcp" \
  --health.listen-addr 127.0.0.1:0
