# 参与开发

使用 Python 3.13 和独立虚拟环境。从仓库根目录执行以下命令。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests deploy
.venv/bin/python -m build --wheel
```

提交修改时说明变化、验证方法和兼容性影响。测试使用临时目录和模拟数据，请勿携带生产环境变量、真实微信消息、可用的密钥或个人域名。安全问题按 [SECURITY.md](SECURITY.md) 私下报告。

有 Docker 的开发机可运行 `bash deploy/test-container.sh`。脚本使用随机项目和独立测试卷，结束后删除该测试卷。真实收发和事件唤醒需要另外验证。

## 发布

- 从已提交且已审查的版本执行 `.venv/bin/python deploy/export.py`，然后用 `.venv/bin/python deploy/check_release.py dist/生成的文件名.zip` 检查源码包。可给导出命令传 `--repo https://github.com/OWNER/REPO`，将 Render 按钮指向目标仓库。
- 从私有开发仓库首次公开时，只用审查过的源码包建立干净仓库。不要公开原 Git 历史。GitHub 自动生成的源码包包含标签上的全部文件。
- 在干净的发布仓库中推送 v 开头的版本标签。部署检查通过后，工作流构建 ZIP、wheel 和 SHA-256 校验值，创建草稿。检查版本、变更、升级说明和待验证项后，再手动发布。

### Git Tag 与 GHCR 镜像

推送版本标签会触发真实镜像发布，Release 草稿只控制发布说明与附件。请先确认标签所指提交已通过检查，并确认 GitHub Actions 有权写入对应 GHCR 包。初次发布后检查包的可见性，再从未登录的环境验证是否可拉取。

| 推送的 Git Tag 示例 | GHCR 镜像标签 |
|---|---|
| v0.1.0-beta.1 | 0.1.0-beta.1、beta、sha-前12位提交哈希 |
| v0.1.0-rc.1 | 0.1.0-rc.1、rc、sha-前12位提交哈希 |
| v1.2.3 | 1.2.3、1.2、1、latest、sha-前12位提交哈希 |

- 仅接受上述三种格式，数字无前导零。推送 main 和 PR 只检查。不要创建名为 latest 的 Git 标签。
- linux/amd64 与 linux/arm64 共享一个多架构索引。完整版本号禁止换提交覆盖。同一提交打多个版本时，sha 标签保留该提交的首次构建。
- 发布任务排队串行执行。各浮动标签仅向更高版本移动。已有 0.2.0 后发布 0.1.2 可更新 0.1，不会覆盖 0 或 latest。beta 和 rc 分别比较版本号和预发布序号。
- 如果部分标签写入失败，修复原因后重跑原工作流。检查构建摘要和两个架构，核实所有标签后再发布草稿。不要删除或强移现有版本标签。
- 在公开发布仓库的 main 上，确认工作区干净并核对提交后，按需执行以下示例。此操作会发布镜像。

```sh
git tag -a v0.1.0-beta.1 -m "DotLink v0.1.0-beta.1"
git push origin v0.1.0-beta.1
```
