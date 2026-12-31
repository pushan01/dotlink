# ChatGPT Secure MCP Tunnel

DotLink 使用同一个 HTTP 监听端口。管理页面位于 /，Tunnel 客户端只配置 /mcp。OAuth、Host、Origin、工具权限、单订阅和微信轮询逻辑保留。运行 Tunnel 不会关闭已有的 Cloudflare 路由。若要求 Web 仅本机访问，须另行检查现有反代规则。

## Mac

1. 按 [Mac 部署](deployment.md) 启动一个 DotLink。默认地址为 http://127.0.0.1:8767。已在运行时不用再启动第二份。
2. 在 [Platform](https://platform.openai.com/settings/organization/tunnels) 创建或选择本人可用的隧道，安装官方 tunnel-client。使用只能读取和使用隧道的运行密钥。
3. 在另一个终端通过密钥管理器注入 CONTROL_PLANE_TUNNEL_ID 和 CONTROL_PLANE_API_KEY，运行 ./start-tunnel.sh。若使用了非默认端口，两个终端均设置同一个 DOTLINK_PORT。脚本前台运行，Ctrl+C 只停止隧道。
4. ChatGPT 添加自定义 MCP，选择 Tunnel 和相同隧道 ID，保留 OAuth。不要将回环 URL 填到公网服务器栏。

## Docker

在 Compose 的 .env 中另外配置 CONTROL_PLANE_TUNNEL_ID 和 CONTROL_PLANE_API_KEY。执行 docker compose --profile tunnel up --build -d。客户端共享 DotLink 网络命名空间，通过 127.0.0.1 访问同一 /mcp，不挂载数据卷。镜像版本可用 TUNNEL_CLIENT_TAG 覆盖。用 docker compose --profile tunnel stop tunnel 单独停止客户端。

## 验收边界

- HTTP 回环地址供本机联调。浏览器必须能直达授权页。官方 OAuth Shim 只代理符合条件的已注册端点。纯 HTTP issuer 的 ChatGPT 接受情况、注册、换票和刷新仍待真机确认。脚本未全局放宽明文 Harpoon 请求策略。
- 已有 HTTPS 授权源可保留 DOTLINK_PUBLIC_URL，客户端仍连本机 /mcp，浏览器从 HTTPS 域名登录。若发现阶段需要额外受信任源，仅将确切的 HTTPS 源传给客户端的 MCP_OAUTH_TRUSTED_ORIGINS。无法完成授权时保留原连接。
- 使用隔离数据验证 tools/list、events/list、事件订阅和回调校验。微信事件通过出站 webhook 发送。确认 WeDot 唤醒、回复、重连和去重后再切换。生产库只允许一个有效订阅，不用测试连接覆盖它。

[官方配置说明](https://github.com/openai/tunnel-client/blob/master/docs/configuration.md)
