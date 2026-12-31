# Mac 部署

新安装使用 Python 3.13+。从项目根目录执行以下命令。

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -e .
# 通过密码管理器向当前进程注入 DOTLINK_ADMIN_KEY
./start.sh
```

管理员密钥为 24–128 位可打印 ASCII 字符，首尾无空格。首次启动后摘要保存在加密库中，后续重启可以复用。启动脚本读取进程环境，不读取 Compose 的 .env。launchd 不写入密钥，请先前台初始化并停止，再注册。外部主密钥模式每次启动都要安全注入原主密钥，默认 launchd 模板仅适用文件主密钥。

默认访问 http://127.0.0.1:8767。可设置 DOTLINK_DATA_DIR。已有 .local/data 或原 Application Support 目录继续复用，全新实例默认 ~/.dotlink。旧 .local/public-url 仍生效，可显式设置 DOTLINK_PUBLIC_URL 为空跳过该文件。配置公网时使用 HTTPS 源。详见 [ChatGPT Tunnel](chatgpt-tunnel.md)。同一微信只启动一个实例，单独保护并备份 master.key。

- python3.13 deploy/macos/agent.py start 在当前图形登录会话中注册服务。stop 注销。
- 本人需要跨登录自动启动时，在 Mac 终端先 stop 再 install。install 写入本人 ~/Library/LaunchAgents，uninstall 注销并移除该配置。不会清空数据。
- Cloudflare Tunnel 将你的 HTTPS 域名映射至 http://127.0.0.1:8767，保留 Host，禁用缓存。服务自己负责 OAuth。不要将交互式登录挑战插在 MCP 回调前。验证 /health、/.well-known/oauth-authorization-server 和未授权 POST /mcp（401）。
- 本机使用 deploy/macos/dotlink doctor、trace。日常登录和微信扫码在管理页完成。CLI 的 key 会轮换密钥，revoke 会清除授权、管理员和订阅，logout 清除微信绑定。维护前先阅读[密钥与恢复](configuration.md)。
- 回滚时先停服务，移除本应用路由，恢复匹配版本和离线备份，重新检查授权。勿修改其他 Tunnel 路由。
