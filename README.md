# DotLink · 微点

在微信里和自己的 Dot 对话。DotLink 通过微信 iLink 接收消息，用 MCP Events 通知 Dot 领取任务，再将回复送回原会话。每个实例只绑定一个人的一个微信账号。

[Dot / WeDot 接入教程](docs/dot-instructions.md) · [快速部署](docs/cloud.md) · [Mac 安装](docs/deployment.md) · [使用指南](docs/guide.md) · [常见问题](docs/faq.md) · [English](docs/english.md)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/pushan01/dotlink)

Render 模板使用付费 Web 服务和 1 GB 持久化磁盘。确认费用后再部署。若按钮未识别仓库，在 Render 的 Blueprint 页面选择本仓库和根目录的 `render.yaml`。

## 可以做什么

- **微信对话**　同一轮可先发进展再发结果。独立任务并发处理，有依赖的任务可等待前序结果。
- **附件与会话**　按 ID 跨轮次读取图片和文件。使用 `/new` 开始新会话，历史记录仍可切回查看。
- **待办提醒**　由 WeDot 理解需求并创建待办，到期后由 DotLink 直接向本人微信发送提醒。
- **运行管理**　在网页扫码绑定微信，查看订阅、消息时间线、任务依赖和异常。

![DotLink 运行概览，未绑定微信的空白测试实例](docs/images/overview.png)

## 选择部署方式

| 环境 | 入口 | 验证情况 |
|---|---|---|
| Mac + 公网 HTTPS | [Mac 部署](docs/deployment.md) | 已验证微信收发和事件订阅 |
| Docker Compose | [容器部署](docs/cloud.md) | 提供独立测试脚本，待容器实测 |
| Render | [Blueprint](docs/cloud.md) | 待平台实测 |
| ChatGPT Secure MCP Tunnel | [可选客户端](docs/chatgpt-tunnel.md) | 实验性，纯本地 OAuth 和事件唤醒待实测 |

## 快速开始

已有 GHCR 镜像时，可直接使用[免源码部署](docs/cloud.md#使用预构建镜像)。[版本与标签规则](CONTRIBUTING.md#git-tag-与-ghcr-镜像)说明了如何选择版本和发布渠道。

以下步骤适用于首次使用 Docker Compose。已有实例请先阅读[升级与备份](docs/configuration.md)，保留原卷和密钥。

1. 在项目根目录复制 `.env.example` 为 `.env`，把 `DOTLINK_ADMIN_KEY` 设为密码管理器生成的 32 位随机值。准备通过公网接入时，同时填写 `DOTLINK_PUBLIC_URL=https://你的域名` 并配置 HTTPS 反向代理，保留 Host 和 Origin。
2. 运行 `docker compose up --build -d`。默认只向宿主机发布回环端口，数据保存在命名卷中。
3. 未配置域名时打开 [本机管理页](http://127.0.0.1:8767/)，已配置域名时打开相应 HTTPS 地址。输入管理员密钥，进入「微信登录」扫码确认。
4. 在 ChatGPT 添加自定义 MCP，填写公网 HTTPS 地址加 `/mcp`，在 DotLink 授权页确认权限。回环地址仅供本机访问。若走 Tunnel，请按[专用说明](docs/chatgpt-tunnel.md)选择隧道。
5. 按 [Dot / WeDot 接入教程](docs/dot-instructions.md)把「现行版」初始化指令交给主 Dot。确认订阅有效，先做一次模拟投递，再用微信验证真实回复。

**接入前提**　微信账号须可用 iLink，目标客户端须具备相应 MCP 工具、事件订阅和执行能力。只看到工具列表并不能确认微信消息会唤醒 WeDot。

## 数据与安全

事件只携带轮次引用和消息数。领取时授权的 Agent 可读取消息及必要历史。消息正文保存在 SQLite，未逐条加密。图片和文件保留加密的 CDN 引用，在线引用保留 7 天，源文件可能提前过期。请保护数据卷、密钥、备份与日志。

[变量与恢复](docs/configuration.md) · [安全说明](SECURITY.md) · [贡献与发布](CONTRIBUTING.md) · [MIT 许可证](LICENSE)
