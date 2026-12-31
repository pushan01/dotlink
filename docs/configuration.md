# 配置、升级与恢复

## 新实例

全新实例只需指定管理员密钥。建议由密码管理器生成至少 32 位随机字符。Mac 启动脚本读取进程环境，Docker Compose 从项目 .env 或进程环境读取，Render 使用服务设置。修改后重启服务，Compose 用 `docker compose up -d` 重建。

| 变量 | 用途与默认值 |
|---|---|
| `DOTLINK_ADMIN_KEY` | Web 登录和 OAuth 确认共用，24–128 位可打印 ASCII，首尾无空格。请与主密钥分开。 |
| `DOTLINK_MASTER_KEY` | 可选，外部提供 32 字节随机值的 Base64 编码，保留填充。默认在数据目录生成 master.key。 |
| `DOTLINK_DATA_DIR` | 直接运行时指定私有目录，优先于旧变量 DOTLINK_HOME。新 Mac 默认 ~/.dotlink，已有安装见 [Mac 部署](deployment.md)。 |
| `DOTLINK_VOLUME` | Compose 默认使用 dotlink-data 命名卷。全新部署可填 ./data，挂到 /var/data，实际数据在 dotlink 子目录。 |
| `DOTLINK_MOUNT` | 容器默认检查 /var/data 确实已挂载。数据目录须位于挂载点内，权限 0700。 |
| `DOTLINK_PUBLIC_URL` | HTTPS 源，不含路径或端口。优先于 Render 的 RENDER_EXTERNAL_URL。留空时本机使用回环 HTTP。 |
| `DOTLINK_HOST` | 本机默认 127.0.0.1。容器内部监听所有接口，Compose 仅发布到宿主机回环。 |
| `DOTLINK_PORT` | 直接运行时优先于 PORT，默认 8767。Compose 用 DOTLINK_LOCAL_PORT 同步配置服务和客户端。 |
| `DOTLINK_MAX_ACTIVE_TURNS` | 直接运行时初始并发数 1–5，默认 3。已有实例可在设置页调整。 |
| `CONTROL_PLANE_TUNNEL_ID`、`CONTROL_PLANE_API_KEY` | 仅 [Tunnel 客户端](chatgpt-tunnel.md) 需要。 |

## 密钥变更

- 原有管理员仍可登录。首次改用环境变量接管旧库时，先填写现有授权码。成功启动一次后才可换为新值。旧 DOTLINK_SETUP_KEY 仅用于兼容旧版首次初始化。
- 环境管理的实例修改 DOTLINK_ADMIN_KEY 后重启，旧 Web 会话失效。未注入该变量的 Mac 实例可在可信终端执行 `./deploy/macos/dotlink key`。此命令会立即换码。
- 管理员换码不会撤销已签发的 OAuth 令牌。`revoke` 会清除授权、订阅和管理员记录，操作前备份并准备重新设置管理员及订阅。
- 已有库必须保留原主密钥和原密钥来源。缺失或冲突时停止排查，勿删除库、标记或重新生成密钥。文件密钥与数据库一起泄露时无法提供有效隔离。

## 升级和回退

1. 检查活跃轮次、等待依赖和发送结果不明的消息。记录当前版本、实际数据目录及密钥来源。
2. 先备份并演练恢复，再更新代码或容器。保留原卷，避免使用 `docker compose down -v`。一次只运行一个实例。
3. 核对 /health、管理登录、微信轮询和事件订阅。若需回退，先停止新版，使用与旧版本匹配的备份和密钥。旧容器可能强制要求外部主密钥。
4. 核对快照时间之后的授权撤销、微信游标和已发送消息，再恢复处理。不要自动重放结果不明的任务。

## 本地加密快照

服务启动一分钟后检查备份，每 24 小时保存一次，保留最近 7 份自动快照，手工快照独立保留。目录为 数据目录下的 backups。必须单独安全保管原密钥（本地 master.key 或环境变量 DOTLINK_MASTER_KEY），只有快照无法重建密钥。快照包含历史授权和当时保留的消息，需按敏感数据管理，备份并不防止整机丢失。

在项目目录执行 ./deploy/macos/dotlink backup 获取文件名。恢复演练用 ./deploy/macos/dotlink restore --file 文件名.dlb --to .local/recovery-test ，目标必须不存在。程序解密并验证两库，复制必要密钥，不启动或替换在线实例。正式切换前停止服务并保留现有数据，核对恢复点之后的授权撤销、发送记录、游标与未完成队列，避免重新启用旧权限或重复投递。不要同时运行两个实例。

使用 dotlink backup 创建快照，另存加密的 .dlb 到独立存储，密钥分开备份。文件主密钥模式按文件名恢复时会复制 master.key，外部密钥模式不复制。原库不可用或从 Mac 迁移时，可将备份文件放到可读目录，把原密钥通过安全渠道注入 DOTLINK_MASTER_KEY，直接使用绝对路径恢复，无需先初始化空库。

```sh
dotlink restore --file /var/data/import/snapshot.dlb --to /var/data/restored
```

目标必须不存在。恢复只写入新目录，保持原实例不变。停用原实例、核对备份后的授权和消息状态，再将 DOTLINK_DATA_DIR（旧配置为 DOTLINK_HOME） 指向恢复目录并重启。恢复时保留原密钥，自动生成的新密钥无法解密旧快照。环境密钥保护凭证与加密快照，在线 SQLite 消息正文仍需磁盘和账号访问控制。
