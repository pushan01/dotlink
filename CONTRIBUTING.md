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
