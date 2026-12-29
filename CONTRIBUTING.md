# 参与 CPA Deck

[English](#contributing)

先用只读演示确认问题。提交 Issue 时写明版本、操作系统、浏览器、触发步骤、期望结果和实际结果。所有复现材料只用虚构数据。安全问题请按 [安全报告说明](SECURITY.md) 私下提交。

## 本地检查

在仓库根目录使用独立的 Python 3.11–3.14 虚拟环境。以下命令适用于 Bash，Windows 可使用同一虚拟环境的 `Scripts/python.exe`。浏览器测试需要 Chromium 或可用的本地 Chrome。Linux 需要安装相应系统库。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install PyYAML==6.0.5 bcrypt==5.1.0
python -m pip check
python -m unittest discover -v
ruff check cpa_deck tests tools deploy
ruff format --check cpa_deck tests tools deploy
for file in cpa_deck/web/*/*.js cpa_deck/locales/*.js; do node --check "$file"; done
bash -n deploy/stage.sh
bash -n deploy/activate.sh
python -m playwright install chromium
python tools/browser_check.py
python tools/audit.py
```

Linux 持续集成使用 `pip install --require-hashes --only-binary=:all: -r requirements-managed.txt` 安装两种模式的运行依赖。托管测试使用临时文件和虚构服务，部分 Linux 专用检查会在其他系统跳过。无需以 root 身份运行单测。

使用已安装的 Chrome 时可运行 `python tools/browser_check.py --channel chrome`。追加 `--screenshots` 会更新 `docs/images/` 中对应检查的演示截图。发布前逐张核对界面名称、入口和脱敏结果。测试启动临时回环服务、临时 RSA 密钥和模拟 CPA，浏览器写入场景使用拦截的示例域名。不要使用线上令牌或数据。

## 修改与评审

- 在 `cpa_deck/web` 修改页面，在 `cpa_deck/locales/en.json` 维护译文。文案使用 `deckT` 的数字占位符，避免用拼接翻译用户数据。保留管理与公开页面的字段隔离，新增接口需同时验证全局、池管理员、越权、失去授权和匿名访问。
- 新增展示字段要明确可见范围。默认关闭写入、外部面板和公开扩展数据。不要把真实上游响应、认证资料、数据库、日志、部署目录或整页测试录屏放进仓库。
- 修改 Key 或 Billing 时覆盖重复提交、回包丢失、并发修改、上游限流及回读失败。修改统计时测试边界、空值、未知金额和不同窗口的展示门槛。
- 变更状态格式需提供迁移工具、预检、可恢复备份、失败边界与前后版本测试。变更接口需说明对已有托管后端的影响。依赖变化需同时更新锁定清单、哈希和许可证说明。
- 在提交说明里列出用户可见变化、测试结果与未验证范围。PR 通过审查并合入后按发布流程交付，CI 不会部署任何服务。

## 版本号

正式版使用三段数字 `X.Y.Z`。Git 标签和 GitHub Release 标题均为 `vX.Y.Z`，发行说明使用英文，保留升级、校验和回退提示。已发布的版本号、标签和附件保持不变。

| 变更范围 | 从 0.6.12 起的示例 |
| --- | --- |
| 兼容的修复、性能或排版改进 | `0.6.13` |
| 兼容的新功能，含同时交付的修复 | `0.7.0` |
| 不兼容的接口、配置或数据变更 | `1.0.0`，先验证迁移和回退方案 |

按影响最大的变更选择主版本、次版本或补丁版本。对应数字加一，右侧数字归零。仅整理文档或发布说明无需发新版。更新器拒绝跨主版本安装。界面协议和数据库格式独立编号。

## 维护者发布检查

1. 同步 `pyproject.toml`、`cpa_deck/__init__.py` 和安装示例。在 `CHANGELOG.md` 顶部新增 `## X.Y.Z`，按版本从新到旧排列。核对依赖发行物、来源及适用许可证。
2. 运行上述检查。`python tools/audit.py` 检查当前非忽略文件，`--source index` 检查暂存内容，`--source head` 检查提交。脚本只能辅助检查，仍需人工审阅敏感信息、截图内容和 Git 作者。
3. 从干净的 Git 提交执行 `python tools/release.py`。脚本只从 HEAD 的已审核文件构建，核对源码归档、wheel 和许可文件，生成 `dist/SHA256SUMS`。不要手工打包工作目录。
4. 在干净主机按安装指南验证同一组附件。确认服务权限、拒绝匿名管理请求、有效登录、池隔离、公开投影、升级与回滚。记录提交、文件哈希及未测试项。
5. 使用同一提交创建版本标签，附上经核验的源码包、wheel 和校验文件。部署方自行选择已验证版本与回退点。

## Contributing

Start with the [offline demo](README.md#try-it-on-linux). Include the version, platform, browser, steps, expected result and observed behavior. Use fictional data. Report [security problems privately](SECURITY.md#security).

Run the commands in [local checks](#本地检查) in an isolated Python 3.11–3.14 environment. Use `python tools/browser_check.py --channel chrome` with an existing Chrome installation, or `--only language` to check the bilingual workflows. The optional `--screenshots` refreshes the corresponding demo images in `docs/images/`. Review each screenshot for current labels, routes and private information before publishing. Tests use local mock services and temporary signing keys. Never point them at a production environment.

- Keep the shared UI in `cpa_deck/web`. Use `deckT` with numbered placeholders and update `cpa_deck/locales/en.json`. Preserve user data and translate only system labels. Verify narrow screens, keyboard access, refresh and both languages.
- Document who can read every new field. Test global, scoped, cross-pool, revoked and anonymous access. Keep writes and publication opt-in.
- Cover duplicate and lost replies, concurrent changes, readback failures and rate limits. Check missing and zero costs, time boundaries and minimum group sizes.
- Include migration, backup and rollback tests for state changes. Document impact on existing clients and update locked dependencies and license notices when necessary.
- Describe visible changes, verification and remaining limits. CI never deploys pull requests. Release maintainers check a clean commit, privacy, archive contents, hashes, isolated installation and rollback before tagging that commit.

### Versioning

Use `X.Y.Z` in `pyproject.toml`, `cpa_deck/__init__.py` and installation examples. Add `## X.Y.Z` at the top of the changelog. The Git tag and GitHub release title both use `vX.Y.Z`. Write release notes in English and keep verification, upgrade and rollback guidance. Preserve published versions, tags and assets.

Choose the largest applicable change and reset the digits to its right. From 0.6.12, a compatible fix, performance improvement or layout change gives `0.6.13`. A compatible new feature gives `0.7.0`. Breaking API, configuration or data changes require a major release such as `1.0.0` and a tested migration and rollback plan. The updater blocks cross-major installs. The UI protocol and database schema have independent versions. Documentation and release note edits alone need no new release.
