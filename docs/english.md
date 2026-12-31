# DotLink

DotLink connects one personal WeChat account to Dot over iLink and MCP Events. It supports conversational replies, progress messages, attachments, reminders and a web console.

## Quick start

1. For a fresh Docker Compose deployment, copy `.env.example` to `.env`. Set `DOTLINK_ADMIN_KEY` to a random 32-character ASCII secret. Keep the data volume and its encryption key across upgrades.
2. Run `docker compose up --build -d`. Open [the local console](http://127.0.0.1:8767/), sign in and scan the WeChat QR code.
3. For remote access, set `DOTLINK_PUBLIC_URL` to your HTTPS origin, configure a reverse proxy preserving Host and Origin, then recreate the container. Sign in through that origin. Add its `/mcp` endpoint to ChatGPT and approve OAuth.
4. Run `wechat_bootstrap` with role `all` for a single agent. For delegation, initialize WeDot as `worker` before the main Dot as `coordinator`. To reload saved instructions manually, call the tool again with the original role and keep the subscription. Verify the event subscription before sending a test message. The client must support MCP Events.

The Mac HTTPS deployment has been tested. Docker passed the CI rebuild test. Render needs live validation. Secure MCP Tunnel is experimental, including local OAuth and event delivery. Render uses paid resources.

Message bodies are stored in SQLite. Protect the volume, credentials and backups. Never post real conversations or secrets in an issue.

[Chinese guide](../README.md) · [Security](../SECURITY.md) · [MIT license](../LICENSE)
