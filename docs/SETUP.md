# 在新主机上安装第一个池

首次安装 Deck 可直接使用[初始引导](GUIDE.md)。选择只读接入现有 CPA，或在新主机上安装整套组件。以下保留手动安装步骤。

[English](SETUP_EN.md) · [托管指南](MANAGED.md) · [已有 CPA](INSTALL.md)

如果主机上已有 CPA、注册表、成员、任务或运行数据，请走接入或[升级流程](UPGRADE.md)。下面是全新的托管模式安装。总管理员在临时 Deck 页面确认一次后，向导会下载并验证以下固定版本，创建首池并检查服务。

这条手动建池流程沿用已校验的站点配置，不会开启或覆盖 [TiboSay 查询](CONFIGURATION.md#codex-额外重置预告)。如需在首次部署时选择此项，请使用[初始引导](GUIDE.md)。

[CLIProxyAPI 8.1.31](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.31) · [Key Billing 1.5.6](https://github.com/haowang02/cpa-plugin-key-billing/releases/tag/v1.5.6) · [CPAMC 1.29.8](https://github.com/router-for-me/Cli-Proxy-API-Management-Center/releases/tag/v1.29.8) · [Usage Keeper 2.2.3](https://github.com/Willxup/cpa-usage-keeper/pkgs/container/cpa-usage-keeper)

## 1. 准备环境

使用独立的 Linux x86-64 主机，安装 Python 3.11–3.14、venv、systemd、Docker Engine、Compose 2.30+、socat、Nginx、CA 证书和时区数据库。需要 root、本地 Docker 引擎及 GitHub 和 GHCR 的 HTTPS 访问。确认默认 Docker 网桥为私有 IPv4，隔离不受信任的容器。允许 Keeper 经本机中继访问 CPA，禁止从公网访问中继、Docker 和管理端口。

```bash
sudo /usr/bin/docker compose version
sudo /usr/bin/docker network inspect --format '{{(index .IPAM.Config 0).Gateway}}' bridge
```

先按[推荐登录配置](ACCESS.md#2-用-cloudflare-access-保护整个管理域名)开通团队门户，并创建覆盖整个管理域的 Cloudflare Access 应用。共用一个邮箱组，进入 Deck 时用通行密钥或邮箱验证码加动态码。在[托管指南第 2 节](MANAGED.md#2-安装版本并只读预检)只执行第一个命令块，校验和安装同版 wheel，保留当前终端里的 `deck_managed` 函数。**不要创建注册表。** 仅在以下两个目录均未使用时执行。

```bash
sudo install -d -m 0700 /etc/cpa-deck /var/lib/cpa-deck-managed
sudo install -m 0600 examples/managed.toml /etc/cpa-deck/managed.toml
sudoedit /etc/cpa-deck/managed.toml
```

填写管理域、API 域、Access issuer 和 audience。在 `[site]` 中取消 `bridge` 注释并填入上面的实际网桥地址。不设置 `existing_ports`。保留功能开关关闭，部署完成后再按需开启。确认首个 CPA 端口和其余派生端口可用。默认首池使用 8400、8410、8870 和 18400。

## 2. 在 Deck 确认安装

将管理域 Tunnel 指向 `http://127.0.0.1:18742`，保留原始 Host、`X-Forwarded-Proto: https` 和 Access JWT。安装期间这个回环端口由临时向导独占，常规 Nginx 管理入口稍后再启用。不要公开端口，也不要将 Tunnel 指向常规后端 18741。下方 `spruce` 是可替换的首池代号，使用 2–20 位小写字母和数字，以字母开头。初始化仅执行一次。

```bash
read -r -p 'Access owner email: ' DECK_OWNER
deck_managed init "$DECK_OWNER"
unset DECK_OWNER
deck_managed setup spruce
```

1. 在 15 分钟内访问管理域下的 `/ops/setup/`，用刚才设置的总管理员登录。可点 English 切换语言。未授权身份、池管理员和未登录访客都不能安装。
2. 确认目标主机、池名、端口和版本。勾选安装与开机启动确认，点击**下载并安装**。确认页有效期两分钟，过期可刷新。完整性检查使用[发行程序内的摘要](../cpa_deck/managed/seed.py)，只选择指定的程序文件并按摘要拉取 Keeper 镜像。
3. 保持命令运行。关闭网页不会发起第二次安装。页面显示下载、安装和健康检查进度。向导会创建独立凭据、CPA 与中继的 systemd 单元、Billing 数据库和 Keeper 容器，核对首个 Key 和服务就绪状态后再写注册表。
4. 安装结束后临时入口自动退出。此流程不写 Nginx 配置、不申请证书、不导入账号，也不调用付费模型。

## 3. 接入正式管理页

```bash
deck_managed pools
deck_managed check
deck_managed render-includes /etc/cpa-deck/new-private-includes
```

按[托管指南](MANAGED.md)安装两个私有代理片段，继续第 3、4 节的网关、静态页面、正式服务和验收。检查 CPA 与 Keeper 状态。用已授权的原生管理入口添加账号。使用 Billing 前核对价格与未定价模型策略。需要新增池时，按第 5 节准备价格源并开启建池能力。后续建池复用本机文件与镜像，不重跑首池向导。

## 失败恢复

先确认失败阶段。检查架构、端口、受保护目录、网络、磁盘、Docker 网桥和 Access 会话。向导拒绝覆盖现有程序、服务、注册表或状态。安装阶段失败会尝试撤回本次创建的服务，失败材料可能留在 `paths.backups/failed-pools`，空目录及本机镜像缓存可能保留。断电、命令被杀、文件跨盘或回退失败都可能需要人工核对。保留这些文件并限制访问，不要清空现有状态或重复初始化管理员。仅在确认无残留冲突后重新执行 `deck_managed setup spruce`。

部署者应核对下载文件和镜像清单，在隔离环境演练安装与回退，并在目标环境单独验证服务启动、重启后自启动和入口权限。
