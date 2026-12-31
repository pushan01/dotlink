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

## 微信、DotLink 与 Dot 的调用关系

下图展示分工模式。默认单 Agent 模式由 Dot 同时负责订阅和执行，省略 WeDot 委派。

实线表示主动请求或内部调用，虚线表示轮询返回和异步事件推送。箭头标明方向，图中各条路径可以独立运行。

```mermaid
flowchart TB
    subgraph GPT["ChatGPT"]
        D["主 Dot · 订阅与分发"]
        A["WeDot · 理解与执行"]
        D -->|转交已验证事件| A
    end
    subgraph DL["DotLink"]
        E["事件订阅与投递"]
        M["MCP 工具入口"]
        Q["消息聚合与轮次管理"]
        T["待办与定时调度"]
        S["微信发送"]
        Q -->|生成就绪事件| E
        M -->|领取轮次、读取历史| Q
        M -->|创建、修改、查询| T
        M -->|进展、回复、主动消息| S
        T -->|到期直接发送| S
    end
    W["微信 iLink"]
    D -->|MCP Events 订阅| E
    E -.->|Webhook 推送 dotlink.turn.ready| D
    A -->|MCP 工具调用| M
    Q -->|getupdates 长轮询| W
    W -.->|返回新消息| Q
    S -->|sendmessage| W
    classDef agent fill:#eaf1ff,stroke:#5275ac,color:#193861
    classDef local fill:#e4f6f0,stroke:#14846e,color:#103e34
    classDef wx fill:#ecf9e9,stroke:#419457,color:#1e5029
    class D,A agent
    class E,M,Q,T,S local
    class W wx
```

| 路径 | 谁发起 | 做什么 |
|---|---|---|
| 微信收信 | DotLink → 微信 iLink | 持续调用 `getupdates`，收到消息后去重、聚合并生成轮次 |
| 事件订阅 | 主 Dot 经客户端 → DotLink | 订阅 `dotlink.turn.ready`，提供事件回调地址 |
| 事件推送 | DotLink → ChatGPT 订阅回调 | 用 Webhook 通知有新轮次。主 Dot 按 `eventId` 去重并转交 WeDot |
| 领取与回复 | WeDot → DotLink | 用 `wechat_turn_start` 领取消息，按需调用 `wechat_progress`，最后用 `wechat_reply` 回复 |
| 主动发信 | WeDot → DotLink → 微信 | 获得授权后调用 `wechat_send`，不依赖正在处理的轮次 |
| 待办管理 | WeDot → DotLink | 理解用户意图后调用 `todo_add`、`todo_query`、`todo_update` 或 `todo_state` |
| 到期提醒 | DotLink 定时调度 → 微信 | 直接走微信发送通道，无需再次唤醒 Dot 或调用大模型 |

**例如「明早九点提醒我交报告」**，WeDot 在收到消息时创建带提醒时间的待办。第二天九点由 DotLink 检查到期任务并发信。只设置截止时间不会触发提醒。到期发送依赖 DotLink 持续运行和有效的微信连接。

### 一条微信消息如何得到回复

DotLink 先通知主 Dot 有新任务，WeDot 领取后才读取消息和必要历史。**通知已接收**和**任务已领取**是两个不同的时间点。想知道回复慢在哪一步，可以对照[事件处理时序与耗时示例](docs/dot-instructions.md#事件处理时序与耗时示例)查看后台的「链路追踪」。

## 选择部署方式

| 环境 | 入口 | 验证情况 |
|---|---|---|
| Mac + 公网 HTTPS | [Mac 部署](docs/deployment.md) | 已验证微信收发和事件订阅 |
| Docker Compose | [容器部署](docs/cloud.md) | 已通过 CI 容器重建测试 |
| Render | [Blueprint](docs/cloud.md) | 待平台实测 |
| ChatGPT Secure MCP Tunnel | [可选客户端](docs/chatgpt-tunnel.md) | 实验性，纯本地 OAuth 和事件唤醒待实测 |

## 快速开始

已有 GHCR 镜像时，可直接使用[免源码部署](docs/cloud.md#使用预构建镜像)。[版本与标签规则](CONTRIBUTING.md#git-tag-与-ghcr-镜像)说明了如何选择版本和发布渠道。

以下步骤适用于首次使用 Docker Compose。已有实例请先阅读[升级与备份](docs/configuration.md)，保留原卷和密钥。

1. 在项目根目录复制 `.env.example` 为 `.env`，把 `DOTLINK_ADMIN_KEY` 设为密码管理器生成的 32 位随机值。准备通过公网接入时，同时填写 `DOTLINK_PUBLIC_URL=https://你的域名` 并配置 HTTPS 反向代理，保留 Host 和 Origin。
2. 运行 `docker compose up --build -d`。默认只向宿主机发布回环端口，数据保存在命名卷中。
3. 未配置域名时打开 [本机管理页](http://127.0.0.1:8767/)，已配置域名时打开相应 HTTPS 地址。输入管理员密钥，进入「微信登录」扫码确认。
4. 在 ChatGPT 添加自定义 MCP，填写公网 HTTPS 地址加 `/mcp`，在 DotLink 授权页确认权限。回环地址仅供本机访问。若走 Tunnel，请按[专用说明](docs/chatgpt-tunnel.md)选择隧道。
5. 按 [Dot / WeDot 接入教程](docs/dot-instructions.md)在「指令管理」复制单 Agent 指令给 Dot。分工时先初始化 WeDot，再初始化主 Dot。确认订阅有效，先做一次模拟投递，再用微信验证真实回复。

**接入前提**　微信账号须可用 iLink，目标客户端须具备相应 MCP 工具、事件订阅和执行能力。只看到工具列表并不能确认微信消息会唤醒 WeDot。

## 一句话初始化

> 请调用 DotLink MCP 的 wechat_bootstrap，role="all"，按返回指令初始化，订阅微信事件并自行处理，报告实际状态。

工具只读，订阅由客户端发起。分工模式使用 `worker` 和 `coordinator`。后台保存规则后，按需让原 Agent 手动重新加载。旧版 `0.1.0-beta.1` 镜像仍使用原指令，详见[接入教程](docs/dot-instructions.md)。

## 数据与安全

事件只携带轮次引用和消息数。领取时授权的 Agent 可读取消息及必要历史。消息正文保存在 SQLite，未逐条加密。图片和文件保留加密的 CDN 引用，在线引用保留 7 天，源文件可能提前过期。请保护数据卷、密钥、备份与日志。

[变量与恢复](docs/configuration.md) · [安全说明](SECURITY.md) · [贡献与发布](CONTRIBUTING.md) · [MIT 许可证](LICENSE)
