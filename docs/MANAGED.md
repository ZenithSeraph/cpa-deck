# 托管模式

新主机可用[初始引导](GUIDE.md)。既有主机请先核对适配器和[定时接管说明](DAILY.md)。引导生成的独立管理入口仅监听回环地址。启用主机建池前须另行配置完整网关与重载方式。

[可选组件维护与账号重置](MAINTENANCE.md)

[English](MANAGED_EN.md) · [中文首页](../README.zh-CN.md)

**新主机请先走[首池安装向导](SETUP.md)**，不要手工创建注册表。已接入 CPA、Billing 和 Keeper 的主机从下方第 1 节开始。只需连接现有 CPA、发 Key 或展示用量时，优先选[独立模式](INSTALL.md)。

托管模式与独立模式共用发行包和前端。托管服务**以 root 运行**，使用独立的配置和状态。所有附加功能默认关闭，开启前先核对权限、上游版本和备份。一个池只能由一套管理服务写入。下列操作以 0.15.3 和 [示例配置](../examples/managed.toml) 为准。

## 1. 先确认主机布局

需要 Python 3.11–3.14、glibc、systemd、Nginx 和受 Cloudflare Access 保护的管理域名。示例网关需要 HTTP/2、SSL、`auth_request`、`sub_filter` 和 `gzip_static`。部署者维护证书、入口限制、日志轮换、备份及第三方组件。已有环境先完成 [升级与回滚](#升级与回滚) 中的备份。常规服务需要至少一个可用池，可通过[首池向导](SETUP.md)创建。

| 对象 | 约定 |
| --- | --- |
| `site` | 管理域 `portal_host`、API 域 `api_host`、可选的公开域 `public_host` 必须相互独立。无需公开站点时留空 `public_host` |
| Access | [推荐配置](ACCESS.md#2-用-cloudflare-access-保护整个管理域名)使用同一个邮箱组，团队门户可登记验证器，整个管理域要求通行密钥或邮箱验证码加动态码。`issuer` 填团队 HTTPS 地址，末尾不加 `/`。`audience` 填管理应用的 64 位小写十六进制 AUD。使用可返回邮箱的身份 |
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

`slug` 是 2–20 位小写字母和数字，以字母开头，避开 [保留词](../cpa_deck/managed/pool_registry.py)。名称为其大写形式。接入已有 CPA 时保留原端口 P。P+10 用于 Keeper，P+10000 用于 Keeper 到 CPA 的本机中继。P+470 为目录中的预留端口，创建时检查冲突，无需对外开放。各端口均不能与其他池及 Deck 冲突。默认新端口范围为 8400–8499，可用 `site.new_port_first` 和 `site.new_port_last` 调整。池的内部 ID 沿用十进制端口字符串，关系到历史预算、操作和暂停记录，请勿重排或复用。

## 2. 安装版本并只读预检

在空目录获取同版源码包、wheel 和 `SHA256SUMS`。先核对发布来源与摘要。仅使用受信任的源码和 wheel 目录执行有权限的操作。每步成功后再继续。

```bash
sha256sum --check SHA256SUMS
tar -xzf cpa-deck-0.15.3.tar.gz
cd cpa-deck-0.15.3
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-managed.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel ../cpa_deck-0.15.3-py3-none-any.whl --managed &&
sudo bash deploy/stage.sh ../cpa_deck-0.15.3-py3-none-any.whl wheelhouse --managed
VENV=/opt/cpa-deck/managed-releases/0.15.3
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

`check` 检查注册表、唯一所有者、角色、证明、操作库结构、未决操作、暂停记录和启用池的本地文件。它不登录上游，不执行停启。成功应显示 `Managed checks passed 0.15.3`。已有暂停记录时先保留 `quota_guard` 和 `quota_refresh`，不能为通过检查而清空记录。

旧版离线包及自选配套文件的核验见 [离线安装材料](OFFLINE.md)。

## 3. 配置页面和网关

在普通用户目录导出 [同版页面](COMPATIBILITY.md#导出共享页面)。参数与站点一致，无公开站点时省略 `--public-origin`。内外目录分别部署至 `paths.internal_root` 和 `paths.public_root`，只允许 Web 服务读取。静态目录不放配置、密钥或源包。

```bash
.venv/bin/python tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com --timezone Etc/UTC --timezone-label UTC
deck_managed render-gateway /etc/cpa-deck/new-gateway
```

- `render-gateway` 只写新目录。逐一核对 API、管理和可选的公开域配置。默认只监听回环地址，`gateway.wildcard=true` 才允许 API 和公开站点使用通配监听。启用之前配置防火墙、源站限制和 TLS。完整网关的管理入口默认监听 `127.0.0.1:18742`，使用 [安装指南](INSTALL.md) 的 Access 设置，将管理 Tunnel 指向这个 Nginx 入口并固定管理域 Host。向导安装的[专用入口](#向导安装的专用入口)使用 `127.0.0.1:18743`。
- 后端 `127.0.0.1:18741` 仅供本机网关和授权的维护程序使用。不要将它接入 Tunnel 或映射到公网。入口必须覆盖访客传入的证明与身份头，禁止为管理请求开启缓存。
- 检查 `paths.cert_root/<host>/fullchain.pem`、`privkey.pem`、`acme_root`、可选的 `origin_policy`、两个私有片段和 `gzip_config`。后者是可在 location 内使用的 Nginx 配置片段，无压缩需求时可使用只含注释的文件。`gateway.extra_api_routes` 只接受 [允许的路由](../cpa_deck/managed/settings.py)。
- 逐项审核后才将网关文件安装到各自的 `gateway_api`、`gateway_portal`、`gateway_public`。已有网关不要直接覆盖。`deck_managed verify-gateway` 逐字节验证受管文件，启用 `lifecycle` 时 `check` 也执行此项。自定义网关若不一致，先保持生命周期功能关闭。使用 `sudo nginx -t` 检查完整配置，仅在确认需要变更时重载 Nginx。

### 迁移管理入口

**新装**直接使用新模板。**已有站点**先升级 Deck 和同版的 17 项导出，再单独迁移管理网关。程序更新不会改 Nginx。过渡期间原入口继续工作，编辑号池也不会顺带切换模板。旧页面请从管理域根地址 `/` 重新打开。

下列步骤适用于完整托管网关。使用首池向导且由 `cpa-deck-portal.service` 独立服务管理域时，直接按[向导安装的专用入口](#向导安装的专用入口)操作。

1. 暂停改池，核对 `deck_managed verify-gateway` 与现用安装器的固定文件摘要。备份管理配置、池目录、权限、相关清单和回退所需的旧程序。确认部署者有独立的主机管理通道。
2. 使用新版本和**当前池目录**运行 `deck_managed render-gateway /etc/cpa-deck/preview-portal portal`。输出目录必须不存在。命令先逐字节检查所有在用模板，再只生成 `gateway_portal` 对应的候选文件。它不会安装或重载。若与在用文件相同，跳过替换和重载。
3. 对比文件，确认监听地址、证明、管理域和原生面板限制未变。重核目录与原文件摘要，经授权只替换管理文件，保留属主和权限。依次执行 `deck_managed verify-gateway` 和 `sudo nginx -t`，两者通过后才平滑重载。若安装器固定了文件摘要，按站点流程核准这一项并复验全表。API 与公开站文件保持原样。
4. 从管理域 `/` 验收。总管理员进入 `/admin/`，单池管理员直接进入 `/pools/<slug>/`，多池管理员先到 `/pools/`。这里用内部池标识。用管理域的 Host 从回环发起不带凭据的 GET 请求。新旧网关的 `/` 都应返回 401。确认旧管理页和旧工作区页面均返回 404，且不含 `Location`。监控脚本如仍探测 `/ops/`，请改为探测管理根入口。核对工作区按需加载的 `upstream.js` 和 `upstream.css` 仍需本池授权。原生面板、接口和资源拒绝访问时不应跳到其他页面。另查「登录安全」、访客用量链接与模型接入地址。
5. 任一步失败先停止。核对无后续变更再恢复匹配的管理文件和清单，重新校验，按需平滑重载。**退回 0.12.0 或更早版本前**，先用目标版本的 `render-gateway` 按最新池目录在空路径生成全套候选，只取管理文件，按上述步骤恢复、验证和回读。保持 API、名单和池数据不变。保留现用公开站规则，除非目标版本为 0.10.2 或更早且已启用新版抓取规则，此时还需按[公开站的抓取规则](#公开站的抓取规则)第 5 步单独恢复匹配的公开模板。等目标版本的 `verify-gateway` 全部通过，再回退程序和页面。

### 向导安装的专用入口

先确认 `cpa-deck-portal.service` 使用 `/etc/cpa-deck/nginx.conf`，管理入口监听 `127.0.0.1:18743`，没有启用公开站或号池增删。只核对 `/etc/cpa-deck/portal.conf`，无需生成模型 API 或公开站的虚拟主机。曾扩展为完整网关的站点按上一节操作。

1. 暂停管理写入，保留独立访问主机的方式。按第 2 节将 `deck_managed` 指向新程序和现用配置。运行 `deck_managed verify-gateway private`，保存现有配置、权限、池目录和摘要的受限备份。
2. 运行 `deck_managed render-gateway /etc/cpa-deck/preview-private private`，选择尚不存在的目录。只比较候选和现有的 `portal.conf`。核实监听地址、证明、日志关闭和原生面板权限。文件逐字节相同时直接验收入口，跳过替换和重载。
3. 在程序与同版页面已就绪、目录与摘要未变后，经授权只替换该文件，保留属主和权限。再次运行 `deck_managed verify-gateway private` 和 `sudo /usr/sbin/nginx -t -e stderr -c /etc/cpa-deck/nginx.conf`。均通过后，用 `sudo /usr/sbin/nginx -e stderr -c /etc/cpa-deck/nginx.conf -s reload` 只通知专用主进程平滑重载。用专用监听端口和管理域的 Host 执行上一节第 4 步的路由验收，跳过未启用的站点。按第 4 节核对服务状态及安装器登记的摘要，跳过首次安装命令。共享 Nginx 保持原样。
4. 如需回退，先核实目录和授权没有后续变更。如果旧文件已不匹配，停止回退并按最新目录准备匹配的旧模板。恢复核准的旧文件及相应摘要，用新版的 `verify-gateway private` 和上述语法检查复核后再重载。确认旧入口正常，最后成套回退程序和页面。

### 公开站的抓取规则

配置公开站后，新模板在主域和 `www` 的 HTTP、HTTPS 入口提供 `/robots.txt`。仅接受 GET 和 HEAD。GET 返回 `200 text/plain`，以下两行以换行结束，不列出任何用量页地址。

```text
User-agent: *
Disallow: /
```

**公开站规则与管理入口分开迁移。** `verify-gateway` 使用当前池目录核对整份文件并显示已安装文件的摘要。两处规则只装一处、手改其他内容都会被拒绝。未开公开站无需添加文件。

1. 单独安排公开站变更。暂停改池，备份当前网关、目录和权限。运行 `deck_managed render-gateway /etc/cpa-deck/preview-public public`，使用不存在的目录。只应生成公开站候选，与在用文件相同则无需变更。否则只允许新增两处相同的 `location = /robots.txt`。如有其他差异，先停止并核对。
2. 核实刚才的目录和网关摘要仍相同。经站点授权，只替换 `gateway_public`，保持属主和权限。再执行 `deck_managed verify-gateway` 和 `sudo nginx -t`，均通过才平滑重载。失败时恢复此次变更前的匹配配置，重新验证后再重载，避免覆盖后续改动。
3. 分别检查源站与访客入口、主域与 `www`。核对正文、HEAD 和 HTTPS 上的 `X-Robots-Tag` 与 `Cache-Control`，再核对原有公开页、状态查询和证书验证路径。边缘服务可能[附加规则或注释](https://developers.cloudflare.com/bots/additional-configurations/managed-robots-txt/)，需检查访客实际收到的规则。
4. 如果站点安装器固定了网关文件摘要，核实只有已批准的公开站文件发生变化，按站点流程更新这一项并复验整份清单。保留变更前后的摘要，回退时使用与实际网关匹配的一份。
5. 退回 0.10.2 等旧版前，先用**最新目录**和相应旧版模板生成候选，核实只移除本次两处规则。按相同流程恢复并验证，待旧版的网关检查通过再切程序。若已改过号池，不要照搬旧备份。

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

健康检查应返回 `ok=true`，无身份的管理访问应为 403。测试真实入口时，退出登录的浏览器应被 Access 拦截。使用一个总管理员和只获一个池的测试管理员，分别核对总览、成员、原生入口、越权拒绝及撤权后的下一次请求。已开启公开站点时，从访客窗口检查可见字段。写操作先在隔离测试池验证。

## 5. 按需开启功能

修改 `[features]` 后重新预检并重启 Deck。涉及公开范围、原生入口、地址或静态目录时，还要重新审核网关和导出页面。

| 开关 | 作用与条件 |
| --- | --- |
| `members`、`administrators` | 编辑成员资料、分配池管理员权限。仅总管理员可逐人逐池分配角色、调整权限。网页不能添加、替换或停用总管理员。升级前请[核对旧权限](UPGRADE.md#升级时核对权限和配置) |
| `monitor`、`billing_sync` | 周期性采集与 Billing 成员同步。同步会修改上游数据，依赖监控。未核对历史成员和预算前不要开启 |
| `keys`、`billing` | 发放与撤销原生 Key、管理预算与并发。`keys` 需要 `billing_sync`。只调金额时保留原预算窗口与重置时间，复杂共享计划仍在原系统处理 |
| `native`、`native_write` | `native` 只让总管理员从 Deck 打开 CPA、Billing 和 Keeper 面板。Deck 上游操作还需开启 `native_write`，依赖 `native`、`keys` 和 `billing` |
| `host`、`actions` | 主机指标、预定义服务操作。操作依赖主机指标，只有总管理员能执行。核对 Docker、systemd、服务名和环境后再开放 |
| `diagnostics` | 启用接口检查，需填写 `site.diagnostic_model`。本池查看与执行分别授权，**执行可能产生费用** |
| `quota_refresh`、`quota_guard` | 定时及手动刷新 Codex 额度。「账号自动启停」依赖自动刷新，沿用已有策略。开启此功能后，未单独设置的池默认启用。CPA 原生手动启停优先 |
| `banked_reset` | 开放本池单个账号的 Banked Reset。日常默认只能查询次数，手动重置需另授权，与账号自动启停分开 |
| `maintenance` | 总管理员维护三个组件，须设置 `paths.maintenance_adapter`，见[权限与适配器](MAINTENANCE.md) |
| `maintenance_checks` | 为本机维护工具开放有限健康信息，见下节 |
| `prices` | 需指定可信的 HTTPS `site.price_source`。未绑定时可用 `deck_managed prices`。接管[独立刷价](SCHEDULES.md)后只保留 `price-daily` 入口，旧命令会拒绝执行 |
| `lifecycle` | 建池、编辑、启用或停用池。依赖 `host`、`prices` 和私有 Docker 网桥 `site.bridge`。先核实网关、服务和恢复材料 |

在**号池概览 → 接口检查**查看本池脱敏结果。高级管理员预设可查看，号池负责人预设还可执行。查看历史不调用模型。执行须由总管理员或同时获授「查看检查结果」「执行接口检查」的人确认。Deck 使用本池第一把下游 Key 读取目录，只有目录有效且包含指定模型时才会继续。普通回答、流式回答和工具调用各最多发送一次，可能消耗该 Key 的预算和上游额度。若结果不明，先核对用量。旧记录保留当时的结果。

池管理员只能操作已获授权、仍启用的池。一个身份可有多份[独立的池授权](ACCESS.md#4-分配和验收池权限)。0.15 系列按新版日常处理旧有效分配，托管名单由所有者[单独预览和固化](UPGRADE.md#升级时核对权限和配置)。功能开关、池范围和具体操作都由服务端核实。

**生命周期的额外要求**　已有至少一个验收过的参考池，插件与原生页面是本机可信文件，Keeper 的 `compose.yaml` 使用 JSON 格式且 `services.keeper.image` 为已安装的 `sha256` 镜像 ID。需要 Docker Compose、`systemd-run`、`socat`、Nginx 以及可用的端口和受保护的工作目录。检查 `<slug>.service`、`<slug>-relay.service` 和 `cpa-usage-keeper-<port>` 命名。新池使用独立凭据。`gateway.disable_fast` 与 `filter_image_tools` 用于新池配置，既有池保留各自的设置。池变更会检查目录版本、网关漂移与并行任务，应用后可能重载 Nginx。没有完整测试主机时保持关闭。

### Key 预算周期

在「成员与密钥」设置[预算周期](CONFIGURATION.md#key-预算周期)。默认从每把 Key 的首次请求获准时起算。选「统一周期」时，按 Deck 时区指定一个周期内的下次重置时间。每把 Key 单独记账。只调金额保留本期用量，切换方式、改变周期长度或重置时刻会清零本期已用金额，历史账单保留。

预算和并发分别授权。批量调整、改变已有周期、统一重置和解除上限另需对应权限。模板只用于本池首次发放。启用 `members` 后，有权者也可以把未归属的原生 Key 绑定到本池成员。每人每池最多一把。轮换或撤销后重发需同时获准发放和撤销，不能证明旧额度和并发连续时停止。详见[成员与发放](ACCESS.md#4-分配和验收池权限)。

### 简介变更记录（可选）

只有使用自定义整文件校验的部署才可能需要这项记录。默认不创建文件。若要启用，先封存经核验的目录和管理员名单，在 `paths.jobs` 指向的私有目录预置 `summary-receipts.json`。目录归任务进程的有效用户所有，仅属主可写。文件须为同一属主、0600、单链接的普通文件，路径不能经过符号链接。初始 JSON 只含 `schema`（整数 1）、`baseSha256` 和 `head`（都填写已封存目录原始字节的 SHA-256 小写十六进制值）以及空数组 `records`。

只有总管理员成功编辑单池简介、可逐字节重建目录且网关未变时才可追加。委派的池资料编辑、改名等需单独人工核对。记录包含事务号、时间和校验值，不含简介原文、邮箱或密钥。上限为 1024 条、1 MiB。记录不可用时，已完成的目录变更仍有效，不要重复提交。

部署者须独立保管可信起点、最新记录摘要和逐笔重建所需的中间文件。记录可校验连续性，无法单独证明来源或时效。缺失、断链、改名、其他字段变化或任何证据不符时都应人工复核。此功能不修改安装登记，也不放宽升级校验。

### Codex 额外重置预告

页面与预告沿用已确认的[自动维护时区](SCHEDULES.md)。没有绑定计划时，使用本模式原有的 `[site].timezone`。变更计划前核对所有任务的下次执行时刻。

[初始引导](GUIDE.md)中的**允许查询 TiboSay** 默认关闭。已有站点可按[配置与隐私说明](CONFIGURATION.md#codex-额外重置预告)设置托管配置，无需创建独立模式配置。允许后，各池管理员可从侧栏打开**公开页设置**，切换 **Codex 额外重置预告**。同一池的管理端和已开放的公开页共用这个设置。

### 添加账号与设置

每个新池由服务器分别生成随机的 CPA 管理密钥和 Keeper 登录密码。只有总管理员可从 Deck 进入 CPA、Billing、Keeper 原面板和对应代理。池管理员从管理域根地址 `/` 进入获准的池，在 Deck 内操作。不要公开原生管理端口。独立模式的外部链接仍需目标站点自行鉴权。

- 在**号池概览**的池名旁复制 Base URL。从侧栏进入**上游管理 → 保护与转发**。开启和关闭「账号自动启停」分别授权。关闭时默认等待额度恢复。立即恢复还需「重新启用账号」和「立即恢复自动暂停的账号」，后者仅可授予号池负责人。手动停用的账号保持停用。
- [允许 Fast](MAINTENANCE.md#允许-fast) 也在**保护与转发**里。`[gateway]` 的 `disable_fast` 只决定新建池的初始规则。修改现有池不会改变建池默认值和 Billing。
- 中继是 Keeper 容器访问本机 CPA 的桥梁。重启它可能暂时中断同步。正常模型请求直接访问对应池的 CPA。

### 登录上游账号

从侧栏进入**上游管理 → 上游账号**，确认池名，点**添加上游账号**并选择服务。需启用 `native` 和 `native_write` 及其依赖。功能开启后，总管理员和本池所有在任管理员都可添加上游账号。独立模式按池配置。只开启 `codex_login` 时，按钮显示为**添加 Codex 账号**，同时开启 [`upstream`](CONFIGURATION.md#号池) 后可选择下表中的服务。

| 登录方式 | CPA 支持的服务 | 如何完成 |
| --- | --- | --- |
| 浏览器回调 | Codex、Claude、Antigravity、Devin、Google AI Ultra | 在新窗口登录。即使本机页面打不开，也可将地址栏里的完整回调粘回原窗口。一般为 5 分钟，Google AI Ultra 最长 10 分钟。 |
| 设备码 | Kimi、Kimi.ai、xAI、GitHub Copilot、Meta | 只在官方页面核对或输入设备码，批准后立即返回 Deck 核对状态。无需粘贴回调。 |

服务范围依据 [CPA 8.1.38 的内置入口](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.38/internal/api/handlers/management/auth_files_v8.go)。可用性取决于所装 CPA、网络和账号。Kimi 与 Kimi.ai 请按账号所属站点选择。设备码有时限，最长 30 分钟。请勿分享登录链接、设备码或回调。

**Google AI Ultra** 需要总管理员先按 [CPA 配置示例](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.38/config.example.yaml#L1440-L1445)，在本池 CPA 的 `oauth.providers.google-ultra` 下设置 `client-id`、`client-secret` 和 `client-version`。缺少任何一项，CPA 都不会生成登录链接。池管理员只需提交本次回调地址，切勿粘贴客户端配置。

同一池同时只能有一次 Deck 登录。页面重载或断线后，原发起人可重选同一服务核对状态，或取消尚未提交的申请。原链接和设备码不会再次显示。关闭页面不能证明登录已取消。CPA 只报告完成或结果不明确时，先核对本池账号，勿重复授权。登录不会自动测试模型。

### 上游密钥

1. 选好目标池，从侧栏进入**上游管理 → 供应商 Key → 添加供应商**。选好供应商后核对接口地址。若有组名，可沿用默认值。切换供应商会清空已填的 Key 和模型。
2. 填写**上游 Key**，点**获取模型**。在**下游可用模型**里勾选要提供的模型，再点一次可取消。获取目录只读，不会发起推理或自动选中。目录为空或不可读时，可展开**手动填写**输入模型 ID。
3. 可选的**测试手填 Key**需要单独确认。选**仅填入测试框**再点模型，或直接填写测试模型。点**测试 → 确认测试**才会发一笔可能计费的短请求，测试不会增加下游模型。
4. 点**保存**，核对接口、组名和模型增删，再点**确认保存**。

管理已有 Key 时，点供应商所在行展开操作。先核对通道、组号和可见的 Key 尾号。列表中的模型数只表示已配置的数量。展开不会请求供应商。

**两把 Key 怎么选组？** 假设 DeepSeek 组已有 A。若 B 也用同一接口和组默认模型，展开该组第一条可用记录，点**同组加 Key**，填写 B 并确认。A 会保留，A 单独指定的模型不会复制给 B。若 A、B 需要分别配置模型，点**添加供应商**另建一组。分组不会把 Key 分配给指定下游用户。

**下游可用模型**指本池通过这组凭据配置的范围。其他组可提供同名模型。目录可能不完整，未列出也不会删除原配置。实际调用仍受供应商权限、额度和定价保护限制。多把 Key 共用的模型列表请由总管理员在 CPA 原生面板维护。

DeepSeek 的 Chat Completions 和 Codex（Responses）是两个入口。新增两者或修改模型时至少指定一个模型。DeepSeek 走 Codex 且未指定模型时，CPA 可能沿用 Codex 默认目录。旧空配置仅换 Key 或同组追加时保持不变，应先核对。智谱通用、Z.ai 和 Coding，以及 Moonshot 国内、国际和 Kimi Code 都要按实际的凭据通道选择。

| 入口 | 模型列表来源 | 可选测试 |
| --- | --- | --- |
| DeepSeek、GLM（智谱或 Z.ai）、OpenAI、Kimi（含 Moonshot）、xAI · Chat Completions | 所选供应商 | Chat Completions |
| Codex、DeepSeek · Codex | OpenAI、DeepSeek | Responses |
| Claude、Gemini | 所选供应商 | Messages、GenerateContent |
| 上游账号 | CPA 为该账号登记的模型 | Billing 使用该账号当前的测试模型 |

已有组按 CPA 类型和官方接口地址识别。DeepSeek 的两种接口分别保留，换 Key 不会改变类型。Deck 保留原生连接池、模型别名和已有的单独设置。已有的 Gemini Interactions、Vertex AI、Meta 和受支持的 GLM Coding、Kimi Code 组可按权限管理 Key，不提供直接取模型和测试。自定义地址或特殊传输设置见下方说明。

三个预设都能在支持的接口上获取模型、测试手填 Key 和测试已保存凭据。旧版只读人员转为日常后也有这些能力。获取模型不会生成内容。测试前核对池、凭据和模型，确认后会发起一次可能收费的请求。保存无需测试，是否可用要以实际响应为准。

- 所有在任管理员都能在支持此功能的所管池内新增供应商 Key，建组时可设置初始模型，也可向已有组追加 Key。更换、查看明文、删除和修改已有模型分别需要[相应权限](ACCESS.md#4-分配和验收池权限)。
- Deck 只接受预设供应商和固定 HTTPS 地址。自定义地址、代理、特殊请求头或共享路由可能需要原面板。总管理员可从提示进入本池的 CPA 供应商页。未接入原面板时请检查本池 CPA 配置。供应商检查不会跟随重定向、使用环境代理或自动重试。
- 在**上游管理 → 上游账号**可以查看所选账号的模型，按权限测试、改备注、启停或删除。只处理能唯一匹配的 OAuth 文件账号。自动暂停的账号需另获保护权限才能手动启停，不能直接删除或测试。调整优先级和分配方式请切换到同一对话框的[请求调度](MAINTENANCE.md#上游与请求调度)。
- 若提示配置已变化，重新加载后核对。保存或测试结果未确认时，先查现状，不要直接重发。以上范围按 CPA v8 和兼容插件设计，使用模拟上游验证，不承诺具体供应商或模型可用。

### 编辑号池

启用 `lifecycle` 后，获授「编辑号池信息」的管理员可在**号池概览**点击池名旁的编辑按钮，只改本池显示名和简介。先预览再确认。切池、改动草稿或授权变化后重新核对。该入口拒绝网关变化。若固定文件校验覆盖池目录，完成后还要按主机流程核实和登记变更。

只有总管理员能在**号池管理 → 编辑**修改公开代号，也可改显示名和简介。系统按已验证的域名生成地址，端口、内部 `slug`、服务、授权、数据和恢复点归属保持不变。编辑不会更换 Key。若提交后结果不明，先刷新并核对任务与号池现状，勿重复提交。

修改代号前通知使用者。确认后，原 `/api/<旧代号>/v1` 和原公开用量地址不再接受新请求，**没有转发期**。通知使用者替换 Base URL。使用新地址验证模型目录、原生入口和已授权的公开用量。历史代号仅原池可以再次使用。已有自定义网关检查、部署脚本或备份还原工具须在首次编辑前支持 `code`、`displayName` 和 `retiredCodes`。管理路由与权限仍按内部 `slug`。降级先看[兼容要求](UPGRADE.md)。

### 公开数据

`[public]` 仅选择 `pools = ["spruce"]` 或 `all_pools = true` 之一。后者允许将来新增的池开放公开页，新池仍需逐池确认开放。`models`、`weekly`、`ranking` 和 `aliases` 分别允许公开模型用量、周额度相关信息、排行和成员简称。允许公开简称前，请核实内容和用户同意。

**号池状态**在管理端和公开页采用同一规则。已有模型目录检查返回可用模型时显示「服务在线」，确认空池时显示「暂无上游」。模型接口返回 5xx，或 CPA 服务已停止且确认端口未监听，显示「服务异常」。全部 Codex 账号确认受限或因额度暂停时，显示「Codex 额度受限」。缺少服务检查时，有有效可用样本可显示「Codex 预计可用」，证据不足则显示「状态未知」。这些状态不保证每次请求都能成功。

公开页复用最近两分钟内的服务检查和已有额度数据，不主动测试模型。原生管理页、WebSocket 配置、统计页、Keeper 和中继的单独故障由管理端诊断，升级与维护仍执行各自的检查。公开页不披露端口、错误详情或账号身份。

有设置权限的管理员从侧栏进入**公开页设置**，在站点允许的范围内分别选择号池状态、精确周额度、账号数量、套餐类型和各项用量。新池默认不公开精确周额度、数量和套餐。首次开放前先看访客预览，开放后点**打开公开页**，在未登录窗口核对实际内容。无设置权限时从侧栏点**查看公开页**。关闭排行榜会隐藏成员明细，汇总、按模型统计和统计金额仍按各自设置显示。关闭公开页或排行榜都会取消成员限额公开。

`minimum` 默认 1。明确配置时按各套餐的有效样本数筛选周额度，也限制账号数及可显示的套餐。未明确配置时，已公开的旧池在首次改变精确周额度选择前沿用 3 个样本的下限。排行按同池同人合并，每个模型、24 小时和 72 小时分别统计。撤销 Key 或移除成员后，窗口内已归属的用量仍标注为历史。启用简称时，历史行也会显示公开简称。人数少时仍会展示排行，请在公开前确认范围。

### 重新启用号池

开启 `lifecycle` 需要 `/usr/bin/python3` 3.11 或更高版本、`nobody:nogroup`，以及允许执行临时 CPA 副本的 `/var/cache`。`check` 会检查系统解释器。重新启用前，Deck 将账本复制到私有临时目录，在隔离网络中用同版插件检查副本。请预留足够的磁盘空间。检查失败时池保持停用。

探针用 `-I -S -B` 从临时只读包启动，系统 Python 只需标准库。无需为 `nobody` 开放版本目录或安装第三方模块。遇到 `probe-error`，请检查系统 Python、systemd 隔离策略、临时目录挂载选项和插件兼容性，保留原账本。

## 请求异常记录

打开**号池概览 → 查看运行明细**。开启 `host` 和 `monitor` 后，原有监控会读取登记在本池的 CPA 服务日志，无人打开页面也会采集。只识别 responses、compact responses、chat completions、completions 和 messages 的最终 POST 记录，不发送测试请求。保留原有日志权限即可。格式不支持、来源不可读或样本不完整时，Deck 能验证的范围有限。

- 5 分钟内 3 次 5xx 记为一起异常。请求数从首次异常算到末次异常，包括中间的成功、429 和 499。5xx 占比低于 10% 时显示较轻的提醒。连续 3 次 2xx 才确认恢复。若距末次异常 5 分钟内再发生一簇错误，合并为反复异常，新的连续成功记录须延伸至末次异常 5 分钟后。没有请求或等待期结束都不能确认恢复。
- 近 24 小时保留最近 24 起异常。跨窗口事件展示整起计数并标注。首次补读历史不会为旧事件补发告警。
- “已处理到约”表示分页进度，“已核对至”表示本次读完的时间上界。无流量时也会推进。补齐、追赶或读取失败期间，恢复状态待核实。
- 若连续多轮读速跟不上日志增长，Deck 优先处理最新一页。与上次位置衔接不上时会标出缺口，不跨缺口合并异常或判定恢复。
- 上游事件可能包括重试。采样达到上限或时间不全时，只能确认错误数的下限。即使时间重合，也不能把它与网关最近 100 次以内的 POST 或 CPA 响应数相加，或据此认定故障原因。返回 200 后仍可能发生流式中断。

每轮每池最多处理 1,024 行、读取 1 MiB。日志游标、计数和告警变化在原有私有操作库内一起提交，不保存日志里的请求正文、地址、请求头或账号标识。操作库应当保密，回退时保留。0.6.10 会忽略新增的 `observations` 表。公开页不接收异常记录和耗时数据。

**流式耗时**只在打开时查询，最多统计最近 50,000 条带下游 Key 标识的 Billing 记录，达到截断条件会标明。两种模式均按索引只读查询，同一号池、同一时段可在 20 秒内复用结果。旧账本或缺少索引时可能无法统计。每项指标对有效样本排序，取达到对应百分位的第一项。见[用量说明](GUIDE.md#3-检查与使用)。

**价格覆盖**按校验时的模型目录计算。暂停上游可能缩小目录，已受保护的待定价模型单独提示。最近有效目录超过 27 小时才算过期，跳过或失败不会续期。旧版可能只有批次回执时间。价格检查不测试实际推理。

## 维护接口

已有定时器可把 [目录脚本](../deploy/compat/pool_registry.py) 和 [检查脚本](../deploy/compat/management_check.py) 一起安装在原受保护目录。放置同目录的 `deck-runtime.json`，root 所有、0600，包含两个绝对路径。`venv` 指向真实的版本目录，不能用 `managed-current` 软链接。

```json
{
  "venv": "/opt/cpa-deck/managed-releases/0.15.3",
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
3. 依第 2 节准备新版本，保留旧服务名和原路径。禁止重新 `init`。先在隔离环境验证，再用新版本 `check` 核对现有状态，并验证 `pools`、`verify-gateway`（向导专用入口加 `private`）和同版页面。旧格式缺字段、所有者异常、角色悬挂、有未决写入或网关漂移时先处理差异。
4. 暂停管理服务，确认旧进程退出。切换同版页面和兼容指针。已有默认软链接时可用下面的命令在同一文件系统切换。仅在单元变化时执行 `systemctl daemon-reload`。自定义单元沿用已有启动方式与隔离限制。
5. 启动 Deck，按第 4 节验收。比较池顺序、预算、并发、套餐样本、自动暂停、登录拒绝和跨池访问。核验一轮刷新后再恢复写入和维护任务。常规同版迁移无需重启 CPA、Keeper、数据库或整台主机。
6. 如仍使用旧管理入口，按[迁移管理入口](#迁移管理入口)完成网关切换及验证。单独升级程序只能完成第一阶段。

```bash
ACTIVE=/opt/cpa-deck/managed-current
OLD=$(sudo readlink -e "$ACTIVE")
printf 'Previous release %s\n' "$OLD"
# 只在已记录旧目标、服务已停止、新版本已通过检查时继续
sudo ln -sT "$VENV" "$ACTIVE.next" && sudo mv -T "$ACTIVE.next" "$ACTIVE"
```

**回滚**　验收异常先限制写入。回到 0.14.0 或更早版本前，按[回退检查](UPGRADE.md#这次升级要做什么)保护已隐藏的公开周额度明细，并在新版逐池把统一周期发放模板改为独立周期或预算不限，保存后重新读取核对。已发 Key 的限制保持原样。

回到 0.13.0 或更早版本前，从 `[site]` 删除 `tibosay` 行，即使值为 `false` 也要删除。同步核验对应的配置摘要，用目标版本检查配置，保留池偏好。回到 0.12.0 或更早版本时，若已切换管理网关，先按[完整网关](#迁移管理入口)或[向导专用入口](#向导安装的专用入口)恢复兼容模板和对应摘要，确认旧入口可用。网关未变则跳过替换和重载。

停用新服务后，确认同格式旧版本仍可读取当前状态后，用上面的切换命令将目标换为已核实的 `"$OLD"`，同时恢复原单元、原页面和兼容指针，再启动并复验。首次接管已有管理系统则恢复原启动命令与配套文件。不要直接用旧快照覆盖切换后产生的有效数据，程序回滚也不会撤销已执行的上游写入。

### 故障处理

- `outstanding diagnostics` 或 `outstanding key writes` 会阻止部署预检。运行中意外退出后，原版本 `serve` 可以启动，标记中断的诊断，不重放写操作。待核对的 Key 或限额会限制本池写入。对照 CPA、Billing、成员记录和操作状态逐项核实，保留备份，无法判定时保持限制。
- 管理域返回 403 时先查 Access 策略与 AUD、时间同步、两份入口证明、Host、授权和已启用功能。不要用免认证路径排障。
- 上游 401/403 会暂停相应受保护客户端的重试。先查凭据与上游状态，确认消除风险后重启 Deck。429 会参考 `Retry-After` 暂退，缺失时默认 60 秒。高负载时 503 请稍后重试，勿盲目重放写入。
- 冷启动失败先看服务状态和本机日志，避免贴出完整日志。`gateway mismatch` 时比对受管文件与新渲染结果，检查监听范围、路由、路径和开关，禁止直接覆盖独立配置。
