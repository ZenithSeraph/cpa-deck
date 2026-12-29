# 配置参考

[English](CONFIGURATION_EN.md) · [中文首页](../README.zh-CN.md)

本页适用于独立模式。托管模式有独立的 [配置和权限说明](MANAGED.md)，两种配置文件不可混用。

从 [examples/deck.toml](../examples/deck.toml) 开始。正式服务默认读取 `/etc/cpa-deck/deck.toml`。所有路径使用绝对路径，配置、密码和状态文件都放在发布目录之外。不要将实际配置提交到 Git。

## 站点

| `[site]` 字段 | 要求 |
| --- | --- |
| `admin_host` | 必填，小写 DNS 名称。只允许这一 Host 进入管理路由 |
| `public_host` | 选填，必须与管理域名不同，只有匿名只读路由 |
| `team` | Access 团队短名，如 `example-team`。公钥和「登录安全」使用本团队的 `cloudflareaccess.com` 域名。先[配置团队门户、共用邮箱组和两种 Deck 登录方式](ACCESS.md#2-用-cloudflare-access-保护整个管理域名) |
| `audience` | 单一管理应用的 64 位小写十六进制 AUD |
| `state` | 专用用户拥有的 `0700` 目录。systemd 安装保留 `/var/lib/cpa-deck` |
| `port` | 默认为 `8740`。仅监听 IPv4 回环地址。更换端口时同步更新入口 |
| `timezone` | 可选 IANA 时区名，如 `Asia/Shanghai`，省略时为 UTC。已绑定自动维护的站点优先使用维护计划确认的时区 |
| `tibosay` | 可选布尔值，默认关闭。允许 Deck 按需查询 Codex 额外重置预告，各池可单独控制显示 |

### Deck 时区

管理端、公开用量页和预告共用一个时区。两种安装向导都能选择，未启用更新服务也能设置。已有维护计划时，总管理员到「更新与维护 → 自动任务 → 调整时间」修改 **Deck 时区**，同时核对每项任务的下次运行时间。选择其他时区会改变任务的实际执行时刻。

没有绑定维护计划时，在 `[site]` 下设置 `timezone = "Asia/Shanghai"`，校验配置并重启 Deck 服务。使用安装器的站点还要按原流程同步配置摘要。浏览器切换语言不会改变时区。遇到夏令时，预告按**预计重置当天**的偏移显示。最近 24 / 72 小时的用量、预算周期和历史账单保持原来的起止时刻。

### Codex 额外重置预告

**首次部署时**，可在新版[初始引导](GUIDE.md)里选择**允许查询 TiboSay**。新装和接入已有 CPA 均默认不勾选。v0.13.0 及更早版本不支持此项。

**已经部署的站点**可在当前配置的 `[site]` 段内添加 `tibosay = true`。移除该行可关闭全站查询。开启和关闭都须校验配置并重启对应的 Deck 服务。若安装器登记了配置摘要，按其流程同步并复验。该选项不会开通公开站或改变访问权限。

站点允许查询后，预告**按池显示**，各池初始都开启。进入**号池概览**或**用量统计**，切换 **Codex 额外重置预告**。所有管理本池的管理员都能操作，总管理员可管所有池，无需另授权限。管理端和该池已开放的公开用量页会在下次正常刷新时同步。公开访客只能查看。各池选择会保留，关闭站点许可期间一律不显示。

**多个池共用一次查询**，例如甲、乙池开启，丙池关闭。有人查看甲、乙池状态时，两池的管理端和公开页共用一次 [TiboSay 公开查询](https://tibosay.com/zh/cli)。丙池不显示，也不会触发查询。同一 Deck 服务进程同时最多查询一次，完成后至少间隔 10 分钟。进程重启会清空预告缓存。首次读取不等待第三方，有效预告会随以后正常刷新出现。

服务器需能访问 `https://tibosay.com/api/codex/v1/status`。对方可看到服务器出口 IP。Deck 不发送账号、Key、池名、用量或访客信息。页面不提供来源链接，访客的浏览器不会向预告站点发请求。

示例显示为 **Codex 额外重置预告　预计 12 月 31 日 20:00 GMT+8 前**。“预计…前”表示预告的最晚时间，按 Deck 时区显示。账号的自然重置时间单独显示，实际可用时间以服务商为准。没有有效预告、查询失败或预告到期时隐藏。Deck 不采用预测分数，也不会据此刷新额度、启停账号或更改计费。

## 号池

每个池用一个 `[[pools]]` 表。允许 1 至 32 个池，至少配置一个启用池。所有本地端口须在 1024 到 65535 之间且互不冲突。每池使用独立管理密钥、独立文件和独立账本。不要复用其他池的 ID、数据库、链接或密钥。

| 字段 | 用途 |
| --- | --- |
| `id` | 必填，以小写字母开头，后续只用小写字母、数字和短横线，最多 36 个字符。这个标识关联授权、成员、操作和默认预算命名空间。上线后保持稳定 |
| `name` | 必填，管理端显示名称，最多 48 字符 |
| `port` | 必填，本机 CPA 管理端口。兼容协议中用其十进制字符串指代该池 |
| `management_file` | 必填，保存原有 CPA 管理密钥明文的文件。每个池单独设置 |
| `enabled` | 默认 true。首次登记时的初始开关。页面操作后，数据库中的启停状态优先 |
| `api_url` | 选填，提供给新 Key 持有人的 HTTPS Base URL。路径必须以 `/v1` 结尾，不带用户信息、查询参数或片段 |
| `keys_write` | 默认 false。按个人授权开启发放、撤销、轮换和查看已有下游 Key 明文。成员资料编辑不依赖此项 |
| `codex_login` | 默认 false。允许获授权者通过 CPA OAuth 添加 Codex 账号。同时启用 `upstream` 后，还可选择[其他登录服务](MANAGED.md#登录上游账号)。含授权码的回调地址仅供本次登录，不要转发或记录 |
| `upstream` | 默认 false。开启本池上游账号、[Fast 放行](MAINTENANCE.md#允许-fast)、供应商 Key、模型列表和短测等固定操作。短测可能收费。启用前先核对 CPA、Billing 版本和池管理员权限 |
| `banked_reset` | 默认 false。管理员可按账号查询和确认消耗一次 Codex 重置。直接使用 CPA v8，无需 Billing、Keeper 或 `keys_write`。详见[账号重置](MAINTENANCE.md) |
| `billing` | 默认 false。开启后读取本池 Billing 插件中的预算和并发配置 |
| `billing_write` | 默认 false，依赖 `billing`。单 Key 预算为 0.01 至 1,000,000 美元，最多两位小数。并发为 0 至 10000 的整数。Key 变动时同步当前非空集合并复核保留项的原有策略 |
| `billing_namespace` | 迁移时可指定既有预算命名空间，例 `"8317"`。默认按 `id`。只识别对应的独占计划，不重命名或接管其他计划 |
| `ledger` | 可选，Billing SQLite 账本的只读路径。用量统计独立于插件写开关 |
| `history_start`、`retention_days` | 一起指定，需要 `ledger`。前者为带时区的 RFC 3339 起始时间，后者为 1–3650 天。仅描述可用覆盖范围，不会删除数据。未配置时窗口覆盖标为未确认 |
| `keeper_port`、`keeper_file`、`keeper_db` | 三项一起配置。本机 Usage Keeper 端口、已有登录密码文件和只读 SQLite 数据库。默认只读缓存 |
| `keeper_refresh` | 默认 false，依赖以上三项。允许有刷新权限的人手动提交 Codex 额度查询。受理后等 Keeper 更新缓存，不会开启定时刷新 |
| `quota_guard` | 默认 false。要求 `upstream` 和 `keeper_refresh` 都为 true。在「号池概览 → 上游设置」开启[账号自动启停](MAINTENANCE.md#账号自动启停)后，Deck 才会定时核对 Codex 额度 |
| `keeper_base_path` | 仅当 Keeper 设置了 `APP_BASE_PATH` 时填写，如 `"/usage"`。默认根路径。只填写路径，不含主机、`/api/v1` 后缀或查询参数。没有可查询的 Codex 账号时只核对数据库，不会登录 Keeper |

**停用池** 只影响 Deck 的访问与展示，现有 CPA 客户端、面板服务和插件继续运行。暂停期间保留授权，恢复后原授权再次生效。若需永久下线，先撤销该池的授权，核对未决操作，再移除配置。不要把旧 ID 分配给其他池。

### 已有凭据

新部署建议使用密码管理器生成的独立随机凭据。默认要求单行 16–4096 个可见 ASCII 字符，无空格且至少含八种字符。可用 `sudo python3 -I deploy/credential.py spruce.keeper` 创建 Keeper 密码文件。已有文件不会被覆盖。

仅当原系统密码确实不符合默认格式时，才在对应的 `[[pools]]` 中设置 `legacy_credentials = true`。该项只放宽本池已有 CPA 和 Keeper 凭据的格式校验，接受非空的单行可打印 ASCII，最多 4096 字节。它不改变原系统密码，也不放宽 Access、文件权限或管理授权。完成轮换后关闭。

## 独立面板

把链接表放在对应池的普通字段之后、下一个 `[[pools]]` 之前。任意项都可省略。链接不用于代理登录。

```toml
[pools.links]
CPAMC = "https://panel.example.com/management.html"
Billing = "https://panel.example.com/management.html#/plugin-pages/cpa-key-billing/0"
Keeper = "https://keeper.example.com/"
```

只接受 HTTPS DNS 地址和简单路径，禁止 URL 用户信息、查询串、任意片段或路径穿越。唯一的片段例外是上面的 Billing 插件路由。每个目标必须独立验证身份和池权限。撤销 Deck 授权时检查原生面板和 Access 的授权与会话。不得把凭据放进 URL 路径。

## 公开范围

默认没有公开页。添加 `[site]` 下的 `public_host = "usage.example.com"`，再在需要公开的池内选择字段。以下片段需放在 `[pools.links]` 之前。

```toml
ledger = "/var/lib/example-billing/ledger.db"
public_slug = "demo"
public_name = "示例用量"
public_models = ["example-lite", "example-pro"]
public_quota = false
public_ranking = false
```

- `public_slug` 是公开路径，格式和池 ID 相同，允许与管理 ID 不同。`public_name` 为独立公开名称。两项均须显式设置，且至少有账本，或启用了带 Keeper 的周额度。
- 配置账本即会展示该池全部模型的汇总，包括历史请求、请求量、失败数、Token 数量和美元记账信息。`public_models` 控制可分组展示的模型名，不过滤汇总。不要把模型名、池名或路径当作私密信息。
- `public_quota = true` 才展示周额度，按套餐分组，要求同组至少三个有效账号样本。仅纳入缓存时间在最近一小时内、尚未重置的支持窗口。公开的是平均剩余比例和覆盖数量。
- `public_ranking = true` 才发布排行。每个池、时间窗和模型单独按人合并。只有一人也会显示。撤销 Key 后，窗口内可归属的用量仍计入该成员，标注历史。无法归属的记录仅计入总量。
- `public_aliases = true` 要求开启排行，允许展示成员填写的公开简称，含历史记录。默认关闭，此时显示当期临时编号。
- 不发布成员全名、账号身份、原生 Key 与其标识、面板链接或管理错误详情。公开前检查简称本身是否包含隐私。即使匿名，人数少时也可能推断个人用量。

公开访问 `https://usage.example.com/demo/`。数据来自后台定期生成的快照，访客请求不会触发上游查询。首次生成之前或超过 120 秒仍无有效快照，状态接口返回 503。确认公开域名访问 `/ops-access` 和 `/admin/app.js` 均为 404。公开域的 `/<团队名>/` 只能展示已启用的用量查询页。

## 只读数据库

Deck 对 Billing 和 Keeper 的 SQLite 使用只读连接。只给专用用户必要的目录遍历和文件读取权限。WAL 模式还涉及已有的 `-wal` 和 `-shm` 文件，文件轮换后需要再次核对权限。不要给服务写权限，也不要复制正在写入的单个主文件当作完整快照。若无法提供稳定的只读访问，可由原服务按 SQLite 备份方式生成一致的受限副本，明确同步频率和有效期。Keeper 账号库可能包含其他敏感列，授权读取整个文件前评估风险。

## 修改配置

先保留当前可用配置与凭据备份，按最小范围编辑。检查通过后再重启 Deck。变动域名、Access 策略或公开范围时，先关闭受影响入口。

```bash
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck check
sudo systemctl restart cpa-deck
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

systemd 可能在端口开始监听之前就报告运行中。若刚启动时连接被拒绝，先确认服务状态，稍候再运行仅访问本机的 `verify`。配置改动不会自动同步到 Cloudflare。

## 上游异常

- 429 后对相应客户端退避约 60 秒。401 或 403 后停止当前进程对该上游的认证尝试。检查防护策略、凭据和剩余尝试次数，消除原因后再重启 Deck。禁止用循环调用 `probe` 的方式排查。
- 发放、撤销 Key 和设置 Billing 限额都需要 CPA 提供强 ETag，即使只启用了 `billing_write`。版本冲突时请刷新目录。Billing 没有与 CPA 共用的事务，应避免同时从多个管理面板编辑相同对象。
- `probe` 显示 Keeper 数据库可读、缓存登录未验证时，池中还没有可查询的账号。添加首个账号后，再在概览核对缓存连接。
- 同一周期内只调整金额会保留已用量。取消预算后再启用，新的滚动周期从首次放行的请求开始，原账本保留。若只想增加当期额度，请直接改金额。
- 写操作已发出但无法确认结果时，页面会显示待核实。先按 [未决操作处理步骤](UPGRADE.md#未决操作) 核实，避免重复创建或误删。
