# 部署 DotLink

## Render

1. 使用 Render 可以读取的源码仓库。点击仓库首页的 Deploy to Render，或在 Render 选择 New → Blueprint 并指定该仓库。配置文件是根目录的 `render.yaml`。
2. 核对单个新加坡 Web 服务、0.5 CPU / 512 MB、1 GB 持久卷和费用。模板关闭自动发布。只运行一个实例。
3. 在提示中填写 DOTLINK_ADMIN_KEY（密码管理器生成的 32 位以上随机 ASCII 密钥）。首次启动在磁盘中生成 master.key。旧实例必须保留原 DOTLINK_MASTER_KEY 和磁盘，切勿替换。
4. 打开服务 HTTPS 地址，用管理员密钥登录，在「微信登录」生成二维码并用本人微信确认。
5. 在 ChatGPT 手动连接后台显示的 HTTPS MCP 地址，核对地址和授权范围，用管理员授权码授权。打开「指令管理」，按[角色指引](dot-instructions.md)初始化 Dot，核对「事件订阅」及「链路诊断」。部署不会代替你扫码或授权。
6. 更换环境管理的授权码后重启，既有 Web 会话失效。已有 OAuth 授权需要时另行撤销。

默认使用 RENDER_EXTERNAL_URL。使用自定义域名时设置 DOTLINK_PUBLIC_URL 为同一 HTTPS 源，不能带路径。仅启用一个对外域名，避免 Host 校验失败。地址变更后重新核对 OAuth 和订阅。Render 挂载磁盘的实例更新时会短暂停机。初次试用请使用独立测试账号，不要让两台机器同时轮询同一个微信。

维护者在仓库地址确定后建议将部署按钮链接改为 `https://render.com/deploy?repo=https://github.com/OWNER/REPO`，避免依赖浏览器的 Referer。私有仓库需预先授予 Render 读取权。

参考 [部署按钮](https://render.com/docs/deploy-to-render)、[Blueprint](https://render.com/docs/blueprint-spec)、[磁盘](https://render.com/docs/disks)。

## Docker Compose

使用 Docker Compose v2.17+。在项目根目录首次执行以下命令。已有 .env 请保留原配置。

```bash
umask 077
test -e .env || (set -C; printf 'DOTLINK_ADMIN_KEY=%s\n' "$(openssl rand -hex 24)" > .env)
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

访问 http://127.0.0.1:8767，用 .env 中的管理员密钥登录。默认使用命名卷 dotlink-data。首次部署可在 .env 设置 DOTLINK_VOLUME=./data，映射宿主机目录到 /var/data，实际库位于 dotlink 子目录。勿在已有实例直接切换空卷。容器以 UID 10001 运行。设置 DOTLINK_LOCAL_PORT 更换端口。可用 docker compose run --rm --no-deps dotlink doctor 检查当前密钥来源和挂载。

公网部署另设 DOTLINK_PUBLIC_URL 为完整 HTTPS 源，代理保留 Host 和 Origin。使用 [ChatGPT Tunnel](chatgpt-tunnel.md) 时可选 tunnel profile。不要直接发布到所有网卡。旧的 DOTLINK_SETUP_KEY 仅保留兼容，首次接管旧库时 DOTLINK_ADMIN_KEY 必须匹配现有管理员授权码。

### 更新、恢复与验证

- 备份前后确认当前没有正在处理的轮次。把加密快照另存到独立存储，密钥单独备份。按 README 的云端恢复步骤操作。在容器里恢复到 /var/data 下的新目录。切换前停止旧进程，确认授权、队列和游标。不要同时运行旧版和新版。
- 更新 Compose 用 `docker compose up --build -d`。停止用 `docker compose down`，不要加删卷参数。Render 手动部署选定提交，保留原卷和密钥。失败时恢复上个兼容版本。新字段优先增量兼容，破坏性变更前先验证备份可恢复。
- 检查 /health、未登录访问跳转、后台登录、数据持久性和事件订阅。按本人意愿在绑定后进行微信真机收发。Mac 桌面告警仅在 macOS 生效。
- `bash deploy/test-container.sh` 在独立随机 Compose 项目中使用临时密钥，验证启动、初始化、备份及重建后登录，退出时清除测试卷。无需微信登录。GitHub Actions 配置见 .github/workflows/deployment.yml。
- 公开分发前请审查仓库和历史，勿上传 .local、.env、快照、授权文件和私人插件。优先使用独立干净源码仓库，按实际授权决定许可证。

### 生成独立部署源码

在已提交的开发仓库运行 `python deploy/export.py`，生成 dist 下的 ZIP，内容来自 HEAD 的部署文件白名单，不带 Git 历史、私人插件、计划、数据库或运行日志。若已确定新仓库地址，可加 `--repo https://github.com/OWNER/REPO` 指定按钮的来源仓库。请替换示例地址。解压、检查并在独立仓库发布，确保隐藏文件 .dockerignore 和 .github 一并保留。原开发仓库及其历史不应直接公开。

## 使用预构建镜像

首次发布镜像并开放读取后可用。先在 GitHub Packages 的 dotlink 包中确认目标版本可拉取。版本号不带 v，示例中的 0.1.0 仅用于说明。没有已发布版本时使用上面的源码部署。

1. 下载仓库根目录的 [compose.image.yaml](../compose.image.yaml) 和 [.env.example](../.env.example)。新安装将后者复制为 .env，设置自己的 DOTLINK_ADMIN_KEY，并添加 DOTLINK_VERSION=0.1.0，换成实际发布的版本。
2. 在文件所在目录执行以下命令。默认发布到本机 127.0.0.1:8767。需要 Tunnel 时在 compose 后加 --profile tunnel，并提供客户端的两个环境变量。

```sh
docker compose -f compose.image.yaml pull
docker compose -f compose.image.yaml up -d
docker compose -f compose.image.yaml ps
```

升级前先[备份并确认能恢复](configuration.md)。只修改 .env 中的 DOTLINK_VERSION，再执行上述命令。切换源码与镜像部署时保留相同的 Compose 项目名、工作目录、卷和原密钥，并确认只有一个服务在轮询。确认数据兼容后，可改回旧版本并重新拉取和启动。若数据结构不兼容，先恢复匹配版本的快照。

推荐固定完整版本号。latest 只跟随最高正式版，beta 和 rc 分开更新。运行中的容器不会自动升级。需要严格锁定内容时，可把 Compose 的 image 改为带 sha256 摘要的完整镜像引用。
