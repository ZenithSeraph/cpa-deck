# 第一次使用 CPA Deck

[English](GUIDE_EN.md) · [域名与权限图解](ACCESS.md) · [已有 Deck，直接升级](UPGRADE.md)

**仅用于首装。** 安装向导需要全新的 root 私有目录。[本地演示](../README.zh-CN.md#在-linux-上试用)跳过身份验证，端口转发时也需保留 `127.0.0.1:8741` 作为 Host。

![选择接入已有 CPA 或安装整套服务](images/setup.png)

| 选择 | 安装内容 | 保留的边界 |
| --- | --- | --- |
| 已有 CPA，只接入 Deck | 非特权 Deck、一个默认只读的池和唯一总管理员 | 保留本机 CPA v8、原有 Key、账号、服务和网关。插件可选 |
| 新主机，从零安装 | 托管 Deck、CPA、CPAMC、Billing、Keeper、本机中继和独立管理入口 | 新建首池。管理写入与定时入口需单独勾选，不代办域名、证书或上游账号 |

## 1. 建立可信入口

1. **共同依赖**包括 Linux、Python 3.11–3.14 与 venv、CA 证书、时区数据、systemd、bash、flock、runuser 和用户管理工具。向导以 root 运行。接入已有 CPA v8 前先核对本机端口与管理密钥。
2. **新主机路线**还需要 Linux x86-64、Docker Engine、Compose 2.30+、socat、带 auth_request、gzip_static 和 sub 模块的 Nginx（含 `-e` 参数）及 www-data 用户。默认适配 Debian 系布局。确认本机 Docker 默认网桥地址为私有 IPv4，隔离不可信容器。需要能访问 PyPI、GitHub、GHCR 与 Access 公钥端点。首池端口及桥接限制见[首池细节](SETUP.md)。
3. 用 [Cloudflare Access](ACCESS.md#2-用-cloudflare-access-保护整个管理域名) 开通团队门户、登记验证器并保护整个管理域名，先只放行总管理员。将 Tunnel 临时指向 `http://127.0.0.1:18742`，保留 Host、HTTPS 转发标志和 Access JWT。源站端口保持私有，关闭绕过规则。
4. 在演示目录之外重新解压可信源码。向导拒绝链接，并检查目录树及上级路径的 root 所有权和写权限。`/tmp` 等共享目录无法通过检查。

**使用发行包（推荐）**

将[同一发行版](https://github.com/ZenithSeraph/cpa-deck/releases/latest)的源码包、wheel 和 `SHA256SUMS` 放在同一目录中校验。

```bash
sha256sum --check SHA256SUMS &&
tar -xzf cpa-deck-0.12.0.tar.gz &&
cd cpa-deck-0.12.0 &&
python3 -I -B tools/first_run.py
```

<details>
<summary>可选 · 从 GitHub 源码 ZIP 构建</summary>

以 root 运行前先核实提交。示例使用主分支 ZIP，正式部署建议固定到已审阅的版本。

```bash
umask 077 &&
unzip -q cpa-deck-main.zip &&
cd cpa-deck-main &&
python3 -I -B tools/first_run.py --source
```

源码模式使用锁定依赖构建，无需 Git 或发行附件。发行包校验失败时向导直接停止。

</details>

**打开引导页**

在终端指定管理域名、团队短名、应用 AUD 和唯一总管理员邮箱。使用该身份登录管理域的 `/ops/setup/?lang=zh`。保持向导进程运行。会话有效期 15 分钟，每步确认时限 2 分钟，过期后需重新核对。安装不会创建默认登录账号。

[Deck 自身更新](UPDATES.md)默认关闭。两条路线均可选仅手动、每日检查或自动安装。

## 2A. 已有 CPA

1. 选择**已有 CPA，只接入 Deck**，设置池代号（如 `spruce`）。取消勾选未安装的插件，此路线不会安装插件。
2. 按需允许总管理员和本池管理员添加 Codex 账号。Key 写入、重置和主机权限仍关闭。
3. 确认后在终端输入本机 CPA 端口和管理密钥。向导读取一次 v8 Key 列表，认证失败即停止。
4. Billing 插件需已启用。Keeper 需要端口、可选的 `APP_BASE_PATH`（如 `8080/usage`）和登录密码。输入 `SKIP` 可跳过相应插件。
5. 输入 SQLite 文件的绝对路径。Deck 以服务用户核对读权限和表结构。跳过账本仍可读取 Billing 限额，跳过 Keeper 数据库则不接入 Keeper。
6. 将 Tunnel 切到 `http://127.0.0.1:8740`，在「号池概览」核对连接。管理 Key 和 Banked Reset 分别需要 `keys_write` 和 `banked_reset` 授权。维护沿用原部署。需要自动保护时，按[账号自动启停](MAINTENANCE.md#账号自动启停)接入 Keeper 并在页面开启。

[可选组件配置](CONFIGURATION.md)

| 需要的功能 | 需要连接的组件 |
| --- | --- |
| 查看和设置每个 Key 的预算、并发限制 | Key Billing。设置时另开 `billing_write` |
| 查看 24/72 小时的请求数、Token、费用、成员和模型用量，按需开放匿名排行 | Billing 的只读账本 `ledger`。无需开启插件写入，公开排行另行授权，单人也可显示 |
| 批量查看账号额度、按套餐汇总和按需展示公开周额度 | Usage Keeper 的额度缓存。配置 `keeper_port`、`keeper_file` 和 `keeper_db` |

## 2B. 新主机

选择**新主机，从零安装**，填写池代号和独立的 API 域名，核对时区与端口。向导在写入安装文件前检查回环与网桥端口，为每池分别生成独立的 CPA 和 Keeper 凭据。

| 选项 | 作用 |
| --- | --- |
| 成员、Key 与预算 | 发放 Key、同步 Billing、设置预算。添加上游账号或管理供应商时，再勾选「添加账号与修改官方面板配置」。 |
| 管理员分配、主机状态 | 总管理员分配池权限、查看主机指标。启用主机状态还会读取 CPA 日志，生成[分池异常汇总](MANAGED.md#请求异常记录)。 |
| 额度 | 账号自动启停依赖 Deck 定时通过 Keeper 刷新额度。启用 Banked Reset 后，获授权的池管理员可确认消耗一次重置。 |
| [组件维护](SCHEDULES.md) | 各组件分别选择备份与升级。刷价和 Deck 自更相互独立。仅开启升级时，无新版不备份。 |

可选策略默认关闭。安装不消耗重置次数或发起付费模型请求，原网关保持不变。

将 Tunnel 切至 `http://127.0.0.1:18743`，保留 Access 和 Host，后端端口 `18741` 保持私有。网关路由与扩池见[托管指南](MANAGED.md)。

## 3. 检查与使用

1. 在 `/ops/?lang=zh#guide` 核对唯一总管理员与当前池。匿名访问应先进入 Access。点「登录安全」核对团队门户和本人验证方式，再从门户选择 CPA Deck 返回。
2. 空池启用账号接入后，托管版在**号池概览**里[添加上游账号](MANAGED.md#登录上游账号)或[供应商 Key](MANAGED.md#上游密钥)。独立版向导可选 Codex 登录。需要其他服务或供应商 Key 时，按[号池配置](CONFIGURATION.md#号池)开启 `upstream`。浏览器回调页打不开时，将完整的本机回调地址粘回原对话框。设备码登录只在服务商页面操作。
3. 开启所需写入权限后，[按池授权并发放 Key](ACCESS.md#4-分配和验收池权限)。交付前核对预算、并发和[客户端配置](ACCESS.md#5-测试客户端)。
4. 若已启用[日常维护](DAILY.md)或[公开用量](ACCESS.md#6-按需开放用量外页)，分别核对生效范围。

**成员与密钥**选择「全部号池」时，同名成员显示在一起，展开后按号池查看和操作 Key。操作前核对池名。分池授权、成员资料、每把 Key 的预算和并发限制保持原样。

**用量范围。** Deck 只统计 Billing 账本中带下游 Key 标识的请求。没有该标识的内部测试不会计入用量、耗时或排行。排行只在同一池内按人合并。撤销 Key 后，窗口内能确认归属的用量仍标为历史，无法归属的只计入总量。开启公开排行后，一人也会显示。已允许的公开简称也适用于历史记录。

**对照用量。** 超过 40 条时，可按显示名称搜索完整榜单，也可以直接跳到某一段名次。切换近 24 小时和近 72 小时会保留名称筛选。公开榜单的编号仅用于区分本次结果，切换时段会清除编号搜索。筛选只改变显示的名单，合计和占比仍按所选时段、模型的全部用量计算。所选模型暂时没有数据时，页面会保留选择和当前筛选。想看总量可手动选「全部模型」。

公开页可能只显示合计。看到「暂不展示使用者明细」时，该时段有请求。若提示记录尚不完整，请等下次数据更新再核对。

**耗时与异常。** 在「用量统计」选择号池、模型和近 24 或 72 小时，打开「流式耗时」。P50、P95 分别按成功流式请求中有效的服务端正值统计。时间窗口按 Billing 入账时间划分，响应可能早于记录提交。入账前的错误可查[托管池的请求异常记录](MANAGED.md#请求异常记录)。

## 安装中断

关闭页面不会取消任务。完成后向导约五分钟退出。后期失败可能留下已就绪的池和暂存文件。保留失败阶段、`/etc/cpa-deck` 与已有数据。先核对 `cpa-deck.service`，或 `cpa-deck-managed.service` 与 `cpa-deck-portal.service`，再按[恢复步骤](UPGRADE.md#失败时如何处理)处理。

存储不足时检查对应分区的空间和 inode。预检只核算已知最低需求，不预留下载、镜像和备份空间。认证失败先查明原因再重试。凭据、日志和数据库请勿公开。

[兼容性](COMPATIBILITY.md) · [独立安装](INSTALL.md) · [离线核验](OFFLINE.md) · [手机端首装](images/setup-mobile.png)
