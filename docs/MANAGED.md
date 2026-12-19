# 托管模式

新主机可用[初始引导](GUIDE.md)。既有主机请先核对适配器和[定时接管说明](DAILY.md)。引导生成的独立管理入口仅监听回环地址。启用主机建池前须另行配置完整网关与重载方式。

[可选组件维护与账号重置](MAINTENANCE.md)

[English](MANAGED_EN.md) · [中文首页](../README.md)

**新主机请先走[首池安装向导](SETUP.md)**，不要手工创建注册表。已接入 CPA、Billing 和 Keeper 的主机从下方第 1 节开始。只需连接现有 CPA、发 Key 或展示用量时，优先选[独立模式](INSTALL.md)。

托管模式与独立模式共用发行包和前端。托管服务**以 root 运行**，使用独立的配置和状态。所有附加功能默认关闭，开启前先核对权限、上游版本和备份。一个池只能由一套管理服务写入。下列操作以 0.6.1 和 [示例配置](../examples/managed.toml) 为准。

## 1. 先确认主机布局

需要 Python 3.11–3.14、glibc、systemd、Nginx 和受 Cloudflare Access 保护的管理域名。示例网关需要 HTTP/2、SSL、`auth_request`、`sub_filter` 和 `gzip_static`。部署者维护证书、入口限制、日志轮换、备份及第三方组件。已有环境先完成 [升级与回滚](#升级与回滚) 中的备份。常规服务需要至少一个可用池，可通过[首池向导](SETUP.md)创建。

| 对象 | 约定 |
| --- | --- |
| `site` | 管理域 `portal_host`、API 域 `api_host`、可选的公开域 `public_host` 必须相互独立。无需公开站点时留空 `public_host` |
| Access | `issuer` 填团队的 HTTPS 根地址，`audience` 填管理应用的 64 位小写十六进制 AUD。使用可返回邮箱的用户身份，整个管理域不设绕过规则 |
| `paths.config_root/<slug>/config.yaml` | CPA v8，`config-version: 8`，`server.host` 为 `127.0.0.1`，`server.port` 对应注册表，`access.api-keys` 非空 |
| `paths.data_root/<slug>/` | 账号目录 `auths/`、Billing 账本 `billing/key-billing-v1.db` 和已安装插件 `plugins/cpa-key-billing.so` |
| `paths.keeper_root/cpa-usage-keeper-<port>/` | 已运行 Keeper 的 `.env`、`data/app.db` 和 `compose.yaml`。从受保护的 `.env` 读取 `CPA_MANAGEMENT_KEY` 和 `LOGIN_PASSWORD`，基础路径为 `/cpa-usage-<port>` |
| 原生面板 | 启用 `native` 时，由部署者提供可信的 `paths.native_root/<slug>/management.html`。确认所选版本与同源代理兼容 |
| 路径与权限 | 配置、凭据、管理员、成员、操作库和入口证明归 root，文件用 0600，私有目录用 0700。受检文件及父目录禁用符号链接和组或其他人写权限。日志路径允许按 Web 服务的正常权限管理 |

使用已有目录时，在 `[paths]` 中指定绝对路径。无需改原有服务名、密钥和账号，`site.unit` 要与实际管理服务名一致。`paths.cpa_binary` 保留更新器管理的稳定可执行入口，可指向版本软链接。`paths.jobs` 在首次提交池任务时按需建立。监控网卡可通过 `site.interface` 指定。

### 注册表示例

在 `[site]` 里将 `existing_ports = { spruce = 8317 }` 用于既有端口。把下面的 JSON 保存到 `paths.registry`，替换成实际池与账本起始时间。注册表不包含凭据。保留已有顺序、停用项和标识。

```json
{
  "version": 1,
  "pools": [
    {
      "slug": "spruce",
      "name": "SPRUCE",
      "enabled": true,
      "port": 8317,
      "externalPort": 8787,
      "containerPort": 8327,
      "relayPort": 18317,
      "billingIntroducedAt": "2024-01-01T00:00:00Z",
      "summary": "演示池"
    }
  ]
}
```

`slug` 是 2–20 位小写字母和数字，以字母开头，避开 [保留词](../cpa_deck/managed/pool_registry.py)。名称为其大写形式。对本机 CPA 端口 P，三个派生端口依次为 P+470、P+10、P+10000，不能与任何池和 Deck 的端口冲突。默认新端口范围为 8400–8499，可用 `site.new_port_first` 和 `site.new_port_last` 调整。池的内部 ID 沿用十进制端口字符串，关系到历史预算、操作和暂停记录，请勿重排或复用。

## 2. 安装版本并只读预检

在空目录获取同版源码包、wheel 和 `SHA256SUMS`。先核对发布来源与摘要。仅使用受信任的源码和 wheel 目录执行有权限的操作。每步成功后再继续。

```bash
sha256sum --check SHA256SUMS
tar -xzf cpa-deck-0.6.1.tar.gz
cd cpa-deck-0.6.1
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-managed.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel ../cpa_deck-0.6.1-py3-none-any.whl --managed &&
sudo bash deploy/stage.sh ../cpa_deck-0.6.1-py3-none-any.whl wheelhouse --managed
VENV=/opt/cpa-deck/managed-releases/0.6.1
CONFIG=/etc/cpa-deck/managed.toml
deck_managed() { sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" "$@"; }
```

以上只准备新版本目录。不要对托管服务运行独立模式的 `activate.sh`。自定义配置路径时，请同时调整命令中的 `CONFIG`、服务单元中的 `ConditionPathExists`、`ExecStart` 和兼容入口。

**只在新装且目标目录尚未使用时**，创建 `/etc/cpa-deck` 和 `/var/lib/cpa-deck-managed`，以 root 权限 0600 放置配置和注册表。填写自己的站点、路径、Access 信息和已有端口。仅在管理员、两份证明、操作库和成员文件全都不存在时初始化一次。

```bash
read -r -p 'Access owner email: ' DECK_OWNER
deck_managed init "$DECK_OWNER"
unset DECK_OWNER
deck_managed render-includes /etc/cpa-deck/new-private-includes
```

`init` 创建初始所有者及两份不同的随机证明。`render-includes` 在一个全新的私有目录生成两个 Nginx 片段，文件名对应 `proxy_include` 和 `portal_include`。将新文件分别安装到配置的两个路径，保持 root 0600。两个片段分别覆盖 `X-Ops-Proxy-Proof` 和 `X-Ops-Portal-Proof`，严禁向浏览器发送。避免在日志中收集请求头或 Nginx 的完整展开配置。已有材料直接复用，切勿重新初始化。

```bash
deck_managed pools
deck_managed check
```

`check` 检查注册表、唯一所有者、角色、证明、操作库结构、未决操作、暂停记录和启用池的本地文件。它不登录上游，不执行停启。成功应显示 `Managed checks passed 0.6.1`。已有暂停记录时先保留 `quota_guard` 和 `quota_refresh`，不能为通过检查而清空记录。

旧版离线包及自选配套文件的核验见 [离线安装材料](OFFLINE.md)。

## 3. 配置页面和网关

在普通用户目录导出 [同版页面](COMPATIBILITY.md#导出共享页面)。参数与站点一致，无公开站点时省略 `--public-origin`。内外目录分别部署至 `paths.internal_root` 和 `paths.public_root`，只允许 Web 服务读取。静态目录不放配置、密钥或源包。

```bash
.venv/bin/python tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com --timezone Etc/UTC --timezone-label UTC
deck_managed render-gateway /etc/cpa-deck/new-gateway
```

- `render-gateway` 只写新目录。逐一核对 API、管理和可选的公开域配置。默认只监听回环地址，`gateway.wildcard=true` 才允许 API 和公开站点使用通配监听。启用之前配置防火墙、源站限制和 TLS。管理入口始终只监听 `127.0.0.1:18742`，使用 [安装指南](INSTALL.md) 的 Access 设置，将管理 Tunnel 指向这个 Nginx 入口并固定管理域 Host。
- 后端 `127.0.0.1:18741` 仅供本机网关和授权的维护程序使用。不要将它接入 Tunnel 或映射到公网。入口必须覆盖访客传入的证明与身份头，禁止为管理请求开启缓存。
- 检查 `paths.cert_root/<host>/fullchain.pem`、`privkey.pem`、`acme_root`、可选的 `origin_policy`、两个私有片段和 `gzip_config`。后者是可在 location 内使用的 Nginx 配置片段，无压缩需求时可使用只含注释的文件。`gateway.extra_api_routes` 只接受 [允许的路由](../cpa_deck/managed/settings.py)。
- 逐项审核后才将网关文件安装到各自的 `gateway_api`、`gateway_portal`、`gateway_public`。已有网关不要直接覆盖。`deck_managed verify-gateway` 逐字节验证受管文件，启用 `lifecycle` 时 `check` 也执行此项。自定义网关若不一致，先保持生命周期功能关闭。使用 `sudo nginx -t` 检查完整配置，仅在确认需要变更时重载 Nginx。

## 4. 启动与验收

以下仅适用于首次安装且使用默认路径。已在用的服务请直接看 [升级与回滚](#升级与回滚)。确认访问策略、预检及备份后启用。

```bash
deck_managed check
sudo ln -sT "$VENV" /opt/cpa-deck/managed-current
sudo install -m 0644 "$VENV/cpa-deck-managed.service" /etc/systemd/system/cpa-deck-managed.service
sudo systemctl daemon-reload
sudo systemctl enable --now cpa-deck-managed.service
sudo systemctl is-active cpa-deck-managed.service
curl -fsS http://127.0.0.1:18741/healthz
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18741/ops-access
```

健康检查应返回 `ok=true`，无身份的管理访问应为 403。测试真实入口时，退出登录的浏览器应被 Access 拦截。使用一个全局管理员和只获一个池的测试管理员，分别核对总览、成员、原生入口、越权拒绝及撤权后的下一次请求。已开启公开站点时，从访客窗口检查可见字段。写操作先在隔离测试池验证。

## 5. 按需开启功能

修改 `[features]` 后重新预检并重启 Deck。涉及公开范围、原生入口、地址或静态目录时，还要重新审核网关和导出页面。

| 开关 | 作用与条件 |
| --- | --- |
| `members`、`administrators` | 编辑成员资料、维护管理员。后者限全局管理员。所有者必须唯一且有效，其他管理员不能替换或停用所有者 |
| `monitor`、`billing_sync` | 周期性采集与 Billing 成员同步。同步会修改上游数据，依赖监控。未核对历史成员和预算前不要开启 |
| `keys`、`billing` | 发放与撤销原生 Key、管理预算与并发。`keys` 需要 `billing_sync`。现有预算沿用原 ID、窗口与锚点，复杂共享计划仍在原系统处理 |
| `native`、`native_write` | 开放 CPAMC、Billing、Keeper 的同源受保护入口。原生写入还要求同时开启 `native`、`keys` 和 `billing`。只允许受支持的路由，不保证所有版本的插件页面均可用 |
| `host`、`actions` | 主机指标、预定义服务操作。操作依赖主机指标，只有全局管理员能执行。核对 Docker、systemd、服务名和环境后再开放 |
| `diagnostics` | 允许获授权的管理员发起真实模型检查。需填写 `site.diagnostic_model`，**可能产生费用** |
| `quota_refresh`、`quota_guard` | 定时及手动刷新、按已确认通用窗口暂停或恢复账号。保护依赖刷新。沿用已有策略，开启保护后无自定义策略的池默认受保护。总管理员及本池管理员均可切换保护和确认立即恢复。CPA 原生手动启停优先 |
| `banked_reset` | 允许管理员通过 CPA 查询并使用本池单个账号的 Banked Reset，独立于额度保护 |
| `maintenance` | 总管理员维护三个组件，须设置 `paths.maintenance_adapter`，见[权限与适配器](MAINTENANCE.md) |
| `maintenance_checks` | 为本机维护工具开放有限健康信息，见下节 |
| `prices` | 允许通过 `deck_managed prices` 更新价格。需指定受信的 HTTPS `site.price_source`。先核对计价与未定价模型策略，外部定时器由部署者维护 |
| `lifecycle` | 建池、启用或停用池。依赖 `host`、`prices` 和私有 Docker 网桥 `site.bridge`，会变更系统服务、Docker、网关和本机数据。确认可回退后再开 |

池管理员只能操作已获授权、仍启用的池。一个身份可以管理多个池。一个成员跨池共享时，受限管理员不能借修改其公共资料影响未授权池。配置中的功能开关决定服务器能接受的请求，浏览器隐藏按钮只是为了简化操作。

**生命周期的额外要求**　已有至少一个验收过的参考池，插件与原生页面是本机可信文件，Keeper 的 `compose.yaml` 使用 JSON 格式且 `services.keeper.image` 为已安装的 `sha256` 镜像 ID。需要 Docker Compose、`systemd-run`、`socat`、Nginx 以及可用的端口和受保护的工作目录。检查 `<slug>.service`、`<slug>-relay.service` 和 `cpa-usage-keeper-<port>` 命名。新池使用独立凭据。`gateway.disable_fast` 与 `filter_image_tools` 用于新池配置，既有池保留各自的设置。池变更会检查目录版本、网关漂移与并行任务，应用后可能重载 Nginx。没有完整测试主机时保持关闭。

### 公开数据

`[public]` 中选择 `pools = ["spruce"]` 或 `all_pools = true`，只能使用一种。后者会自动包含将来启用的池。`models` 公开模型名称及用量，`weekly` 公开周额度，`ranking` 公开排名。`aliases` 还会公开别名，只有在已取得相应同意且确认名称不含个人信息时才开启。技术过滤不能代替人工检查。

`minimum` 默认 3。排名在 24 小时、72 小时和各模型下分别检查参与者数，周额度按套餐检查有效样本数。门槛不隐藏总量、池名或已开启的模型汇总。人数很少时，即使只发布汇总也可能推断出个人活动。

### 重新启用号池

开启 `lifecycle` 需要 `/usr/bin/python3` 3.11 或更高版本、`nobody:nogroup`，以及允许执行临时 CPA 副本的 `/var/cache`。`check` 会检查系统解释器。重新启用前，Deck 将账本复制到私有临时目录，在隔离网络中用同版插件检查副本。请预留足够的磁盘空间。检查失败时池保持停用。

探针用 `-I -S -B` 从临时只读包启动，系统 Python 只需标准库。无需为 `nobody` 开放版本目录或安装第三方模块。遇到 `probe-error`，请检查系统 Python、systemd 隔离策略、临时目录挂载选项和插件兼容性，保留原账本。

## 维护接口

已有定时器可把 [目录脚本](../deploy/compat/pool_registry.py) 和 [检查脚本](../deploy/compat/management_check.py) 一起安装在原受保护目录。放置同目录的 `deck-runtime.json`，root 所有、0600，包含两个绝对路径。`venv` 指向真实的版本目录，不能用 `managed-current` 软链接。

```json
{
  "venv": "/opt/cpa-deck/managed-releases/0.6.1",
  "config": "/etc/cpa-deck/managed.toml"
}
```

- `/usr/bin/python3 -B pool_registry.py [path]` 按原顺序逐行输出启用池的 `slug port`。支持导入 `REGISTRY_PATH`、`load_registry`、`validate_registry`、`runtime_registry`、`active_pools`、`plan_change`、`registry_version`。系统解释器需为 Python 3.11+，不依赖 shell 激活环境。
- `/usr/bin/python3 -B management_check.py cpa|billing|keeper [slug]` 调用已固定版本的 `probe`。会接触上游管理接口，仅在凭据核实后使用。无需兼容入口时也可直接使用 `deck_managed pools` 或 `deck_managed probe cpa spruce`。
- 仅回环直连、正确 Host 和私有 `X-Ops-Proxy-Proof` 的维护请求可读 `GET /ops-api/status?refresh=1`、`GET /ops-api/keys/limits?pool=8317` 及 `GET /ops-public-api/pools`。Host 使用 `site.maintenance_host`，省略时取公开域，再回退 API 域。维护数据仅供检查，不含 Key 列表。不得携带 Cookie、转发头或浏览器身份。
- `POST /_ops/reload-pools` 仅供启用生命周期的本机任务。要求回环 Host 带端口、相同证明和 `X-Ops-Registry-Version`。这些入口不应由外网网关转发。

## 升级与回滚

1. 记录旧版本、提交号、wheel 摘要、服务单元与 drop-in、当前软链接、前端文件摘要和兼容指针。停止新的写请求和相关定时写任务，等待诊断、建池和刷新完成。关闭入口时保留 SSH 等独立管理通道。
2. 以私有权限备份配置、两份证明、网关、注册表、管理员、成员文件、凭据和操作库。SQLite 使用一致性在线备份或停服后完整快照，保留未决操作和自动暂停记录。把版本目录或核验过的 wheel、依赖清单、兼容脚本和指针一起纳入恢复范围。
3. 依第 2 节准备新版本，保留旧服务名和原路径。禁止重新 `init`。先在隔离环境验证，再用新版本 `check` 核对现有状态，并验证 `pools`、`verify-gateway` 和同版页面。旧格式缺字段、所有者异常、角色悬挂、有未决写入或网关漂移时先处理差异。
4. 暂停管理服务，确认旧进程退出。切换同版页面和兼容指针。已有默认软链接时可用下面的命令在同一文件系统切换。仅在单元变化时执行 `systemctl daemon-reload`。自定义单元沿用已有启动方式与隔离限制。
5. 启动 Deck，按第 4 节验收。比较池顺序、预算、并发、套餐样本、自动暂停、登录拒绝和跨池访问。核验一轮刷新后再恢复写入和维护任务。常规同版迁移无需重启 CPA、Keeper、数据库或整台主机。

```bash
ACTIVE=/opt/cpa-deck/managed-current
OLD=$(sudo readlink -e "$ACTIVE")
printf 'Previous release %s\n' "$OLD"
# 只在已记录旧目标、服务已停止、新版本已通过检查时继续
sudo ln -sT "$VENV" "$ACTIVE.next" && sudo mv -T "$ACTIVE.next" "$ACTIVE"
```

**回滚**　验收异常先限制写入并停止新服务。确认同格式旧版本仍可读取当前状态后，用上面的切换命令将目标换为已核实的 `"$OLD"`，同时恢复原单元、原页面和兼容指针，再启动并复验。首次接管已有管理系统则恢复原启动命令与配套文件。不要直接用旧快照覆盖切换后产生的有效数据，程序回滚也不会撤销已执行的上游写入。

### 故障处理

- `outstanding diagnostics` 或 `outstanding key writes` 会阻止部署预检。运行中意外退出后，原版本 `serve` 可以启动，标记中断的诊断，不重放写操作。待核对的 Key 或限额会限制本池写入。对照 CPA、Billing、成员记录和操作状态逐项核实，保留备份，无法判定时保持限制。
- 管理域返回 403 时先查 Access 策略与 AUD、时间同步、两份入口证明、Host、授权和已启用功能。不要用免认证路径排障。
- 上游 401/403 会暂停相应受保护客户端的重试。先查凭据与上游状态，确认消除风险后重启 Deck。429 会参考 `Retry-After` 暂退，缺失时默认 60 秒。高负载时 503 请稍后重试，勿盲目重放写入。
- 冷启动失败先看服务状态和本机日志，避免贴出完整日志。`gateway mismatch` 时比对受管文件与新渲染结果，检查监听范围、路由、路径和开关，禁止直接覆盖独立配置。
