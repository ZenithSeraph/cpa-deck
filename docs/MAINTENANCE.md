# 组件维护与账号重置

[English](MAINTENANCE_EN.md) · [托管安装](MANAGED.md)

两项开关独立，默认关闭。公开页无操作入口。独立模式可在需要的每个 `[[pools]]` 下设置 `banked_reset = true`，无需授权主机维护。托管模式按需合并以下配置，不要重复新增表头。

```toml
[features]
maintenance = true
banked_reset = true

[paths]
maintenance_adapter = "/usr/local/libexec/deck-components"
```

## 按账号使用 Banked Reset

启用 `banked_reset` 后，总管理员可以操作所有启用池，池管理员只能操作获授权池。到号池概览展开账号额度详情。「查询重置次数」只查该账号的实时余额，不授予核销权。「手动重置账号额度」可选择可用记录，确认所属池、账号、可用次数及到期时间后使用一次。没有整池操作。成功无法撤销。

使用 CPA v8 的文件型 Codex OAuth 凭据，须能唯一识别当前账号。Deck 从 CPA 读取账号目录，通过 `/v8/management/requests/api-call` 访问固定的 Codex 查询和消费接口，成功后才为该账号请求 `/v8/management/routing/cooldown/reset`。后者只清除本地冷却。此流程无需 Keeper 或 Billing。可用次数来自实时查询，有多次时可选择，默认按到期时间排序。具体资格由 [Codex 重置规则](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex) 决定。

`POST /ops-pool-api/<slug>/quota/reset` 区分 `check`、`preview` 和 `apply`。单查次数不返回核销票据。确认有效期 120 秒，绑定当前管理员、池、凭据版本、可用记录及选中的一次。提交前复查授权和账号。浏览器不接收令牌、原始凭据索引或券号。手动停用的账号不参与，自动暂停的账号只有在暂停标记仍匹配时才可申请。重置不会直接启用账号。

提交前在操作库的 `deck_resets` 记录不可重复的摘要、操作者标识及结果。遇到超时、结果不明或本地恢复失败，先查 Codex 使用记录，禁止自动重试或删除防重记录。关闭开关只关闭 Deck 的按钮和专用接口，原生工具另有权限策略。

## 上游与请求调度

在**号池概览 → 上游管理**选择上游账号、供应商 Key、请求调度或保护与转发。可见入口随本池功能和授权变化。总管理员与池管理员均应先确认当前池。使用真实上游测试可能计费，读模型目录和测试请求分开处理。查看供应商密钥明文需要独立授权与确认，更换时不展示旧值。

请求调度直接使用 [CPA v8 管理接口](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/docs/management-api-v8.md) 和 [原生配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/config.example.yaml)。进入页面只读现有配置及凭据目录，Deck 不代理分配请求或维持会话。仅在识别出受支持的稳定版 v8.1.31 及以上 v8 配置、有效版本标记和原生模式时提供修改。多个池共享同一实例时，Deck 限制写入。

- **分配方式**。在符合条件的同级候选之间轮询、按相对权重分配，或按 CPA 原有顺序优先使用前面的可用上游。切换影响实例内多个服务。模型支持、冷却和会话保持都会影响分配。
- **上游分配**。优先级越大通常越优先。权重只在加权模式中起作用，非正数会排除上游。排除、恢复以及切换模式产生同样影响时，均需额外授权。多把 Key 共用优先级的供应商组请在 CPA 核对。无法确认还有可用上游时，停用、删除、排除等操作另需中断最后一个上游的权限并再次确认。
- **同一会话尽量同号**。可调整保持时长、同模型子任务跟随和故障换号规则。修改时长使用正整数及 `s`、`m` 或 `h`。已有严格绑定或特定模型例外时保留原配置。实际命中取决于客户端提供的会话信息和 CPA 的可用性判断。

确认前后都要读取原生状态。配置有变、标记不匹配或写入结果待核时，请先重开本池核对，不要直接重试。

## 账号自动启停

在「号池概览 → 上游管理 → 保护与转发」切换「账号自动启停」。

- **独立模式**先接入本池 Keeper，在[号池配置](CONFIGURATION.md)中将 `upstream`、`keeper_refresh` 和 `quota_guard` 设为 true，再重启 Deck。首次配置后默认关闭。在页面开启后，Deck 使用已有调度器，约每 15 分钟通过 Keeper 核对一次。关闭后，若仍有自动暂停的账号，Deck 继续核对直到处理完毕。移除配置前先关闭开关并确认没有待恢复的账号。
- **托管模式**先开启 `quota_refresh` 和 `quota_guard`。未单独设置过的池默认启用，已有设置保持不变。

开启与关闭 Credit 保护分别授权。Deck 确认 Codex 账号的通用额度用尽后暂停该账号，确认额度恢复后再启用。关闭时可等待额度恢复。立即恢复仅供总管理员和同时获授关闭保护、重新启用账号、立即恢复权限的号池负责人使用。额度用尽后继续请求可能消耗 credit。策略或暂停名单发生变化时要重新核对。

同一账号对应多条身份记录、刷新结果自相矛盾、额度时间不明确或通用窗口数据冲突时，Deck 暂不根据这些数据启停账号。其他账号照常核对。只有 CPA 已确认停用、Deck 已读回并记录凭据版本，且恢复时版本仍匹配，账号才可自动启用。写入中断或结果待核时，请在「上游设置」核实当前状态。手动停用时间与自动检查接近，也不会被当作自动暂停的凭据。

手动停用和重新启用上游账号分别授权。单独恢复受保护账号也须满足立即恢复的条件。确认成功后，Deck 移除对应自动暂停标记，手动停用的账号不会被自动启用。自动启停仍开启时，若下次检查确认额度耗尽，账号可能再次暂停。该功能不消耗 Banked Reset 次数，也不修改成员预算。

## 允许 Fast

进入**号池概览 → 上游管理 → 保护与转发 → 允许 Fast**，核对池名和计费说明后确认。总管理员和拥有「管理 Fast」权限的人可操作。独立模式需要本池开启 `upstream`，托管模式需要 `native` 和 `native_write`。不依赖账号自动启停。

- **开启**允许客户端请求服务档位。是否加速还取决于模型和上游。
- **关闭**由 CPA 对所有模型过滤 `service_tier`，也会移除 Fast 之外的档位选择。分模型、分协议或互相冲突的规则显示为「自定义规则」，请由总管理员在 CPA 核对。
- **配置接近容量上限**表示 Deck 无法保证切换后还能核对或切回。过滤列表最多 4,096 条，写入上限为 8 MiB。Deck 还会保守估算添加规则后整份 CPA 配置的大小。单次读取上限为独立模式 2 MiB、托管模式 16 MiB。空间不足时保留原配置。
- 开关不修改 Billing 或历史账单。以 [Billing 1.5.6](https://github.com/haowang02/cpa-plugin-key-billing/blob/v1.5.6/internal/billing/account.go#L88-L94) 为例，开启 Fast 加价后，Codex OAuth 有定价的可计费用量以**实际发往上游**的档位为准。发出 `priority` 按普通费率的 2.5 倍记账，被过滤掉则不加价。未开启加价时按普通费率记账。这只说明本地账本的计算方式。

保存成功表示已读回 CPA 配置。Deck 不会自动发请求试用 Fast。预览后若配置、授权或号池目录变化，请重新核对。未收到确认时，请重新打开该池查看现状，不要重复提交。

## 总管理员维护

**组件更新**提供检查、升级和参考价刷新。**自动任务**集中管理执行时间和策略，Deck 可在仅手动、每日只检查、自动更新之间选择，其他组件按能力分别控制自动更新和每日备份。**备份与回退**用于手动备份、检查旧版候选及恢复条件。Deck 自身的成功升级后退版只提供[服务器端指引](UPGRADE.md)，先核对旧版会公开的数据和读取的权限。**任务记录**按需读取最多 50 条本地组件任务和能读取的最近 Deck 记录，可筛选组件、号池、结果、时间和来源。旧接口仅显示最近可读记录。

总管理员进入**更新与维护**。组件操作默认覆盖全部启用池。CPA 是一个共享程序。Keeper、Billing 先校验整批目标，再按池依次执行并回读，已到目标版本的池跳过。关闭页面不影响已受理的任务。任何池失败即停止后续切换，保留已完成的结果。查看明细，核对各池实际版本、健康和恢复点后再继续。程序回退保留当前数据。详见[全池确认、错峰时间和 Deck 更新](UPDATES.md)。

使用 root 持有的独立可执行适配器（0700，父目录不可由其他用户写入，禁用链接）。只允许访问这三个组件的专属资源。不能接入整机快照、通用命令执行器或会触发其他业务的服务。它处于受信任边界内，Deck 无法限制错误配置的特权脚本。启动前运行托管 `check`。在维护任务结束前不要变更服务或发布版本。

### 适配器协议

可执行文件无参数，从标准输入读一个 JSON，标准输出只写一个 JSON，退出码 0。下列示例每组为一问一答。尖括号需替换。限制为输入 16 KiB、输出 64 KiB。`status` 只读本地、无锁、6 秒内返回，列出实际接入的启用目标。`run` 由独立 systemd 任务在维护锁与价格锁下执行，最长 900 秒。不要重复获取这些锁。工作目录为 `/`，只有系统 PATH 和 LANG。

```jsonl
{"schema":1,"op":"status","pools":["spruce"]}
{"schema":1,"items":[{"component":"billing","scope":"spruce","current":"1.0.0","candidate":"1.1.0","healthy":true,"actions":["check","backup","upgrade"],"revision":"<64 lowercase hex>","reason":"no_backup","point":"","pointVersion":"","backupAt":0}]}

{"schema":1,"op":"run","pools":["spruce"],"component":"billing","scope":"spruce","action":"upgrade","expected":"<revision>","point":"","id":"<32 lowercase hex>"}
{"schema":1,"ok":true,"reason":""}
```

`cpa` 固定 `all`，`keeper` 和 `billing` 固定单池 slug。`revision` 应覆盖全部影响执行的状态。回退点 ID 为 32 位小写十六进制，备份时间为 Unix 秒，无回退点时使用示例空值。仅回退和手动验证传入点 ID。执行前必须复核目标、版本、摘要、操作 ID、备份及数据兼容性。失败返回 `ok=false`，原因限定为 `busy changed unavailable no_backup incompatible new_data unhealthy failed`。不可执行的动作应从 `actions` 移除。不得返回原始记录、路径、密钥或归档。

网页提交只接受 `scope: "all"`。下面一层的适配器仍用原有单池协议。平台在同一次确认里绑定全部启用池、目标版本和各池原始状态。若有 `candidateDigest`，使用小写 64 位十六进制描述已核对的发行制品，所有待升级池须一致。旧适配器仍可使用版本校验，不能据此保证同一标签下的二进制一致。适配器必须在执行前重新验证其自身的来源和摘要。

### 如何判断能否回退

备份、已登记的回退目标、旧程序能否使用当前数据，分别核对。内置恢复点在成功升级后指向刚替换的版本，连续升级只提供紧邻的上一版。成功回退会消耗这一指针。普通备份、已消费的指针和过期的验证都不能单独产生回退权限。

自定义适配器在 `status` 中可为缺少 `rollback` 动作的目标附加一个 `rollbackReason`。只报首个已确认的原因，不传差异原值。保留原版 `reason` 和 `actions`，方便旧端读取。已开放回退时省略该字段。

| 原因码 | 含义与处理 |
| --- | --- |
| `no_target` | 未登记可用目标。核实升级前的回退指针，普通备份不能代替。 |
| `identity`、`version`、`scope` | 核对当前程序与回退点的后继关系、版本顺序、启用池范围。 |
| `materials`、`image` | 补齐已核验的文件或镜像，并复核摘要。 |
| `configuration`、`credentials` | 当前配置或账号凭据已变。保留现值，重新验证旧程序。 |
| `schema`、`read_write` | 结构签名变化或读写验证失败。分别检查迁移、数据语义和恢复路径。 |
| `unverified`、`expired`、`unknown`、`incompatible` | 尚未验证、结果过期、原因不明或只知道兼容检查未通过。未核清前不回退。 |

若有对应的验证记录，可随动作或原因返回 `rollbackCheckedAt`，使用实际验证时的 Unix 秒。缺少记录时省略，勿使用本次查询时间、备份时间或备份校验时间。校验范围、程序、数据和结论的变化要反映在 `revision` 中。未知原因码、无效时间或原因与可执行动作矛盾时，Deck 拒收该状态。仅 `actions` 中的动作可进入确认流程。

管理接口用 `rollbackDetail` 呈现新原因。旧的 `rollbackReason` 只保留笼统的 `incompatible` 提示，避免旧页面把缺少目标或验证过期误报为检查失败。内置适配器的数据库签名包含 SQLite 的 `user_version` 和结构定义。即使只改了版本标记，签名也可能不同。

**验证旧版的读写能力**

1. 在独立、断网、无特权的临时环境中准备已核验的旧程序、当前程序和可丢弃的一致副本。SQLite 使用在线备份接口，包含已提交但仍在 WAL 中的记录。不得把生产文件挂成可写，也不要把真实凭据放入通用验证材料。
2. CPA 逐一核对所有启用池的当前配置、账号格式和插件组合。Keeper 逐池核对镜像及环境，Billing 逐池核对宿主、插件与账本。验证旧版启动、读取、一次隔离写入和新版重新打开。逐项核对结构、余额、历史、授权与增量，遇到非预期迁移、数据丢失或证据不足就停止。销毁副本。
3. 站点适配器将结果绑定到程序身份、池、保护点和相关数据状态。在维护锁内复核映射和兼容性，再检查当前保护点。新增记录必须保留，影响结论的变化要重新验证。只切程序或镜像，保留最新数据、授权、配置和凭据。失败时先检查原程序能否安全重新接管，结果不明则核对原任务，勿重投。

这些验证由适配器负责。打开维护页不启动旧程序或复制数据库。内置适配器仍执行各组件原有的保守检查。回退前后的结构签名相同，也不能单独证明读写语义一致。

### 可选历史恢复点

支持隔离验证的受信任适配器可在 schema 1 的 `status` 目标内增加 `restorePoints`。内置适配器不提供这项扩展。此时目标顶层 `actions` 须移除 `rollback`，选择历史版本仅使用逐点授权。每个目标最多 128 项，整份响应仍限 64 KiB。只列材料齐全且已核来源的较早数字版本，每版一个点，版本和点 ID 各自唯一。`created`、`verifiedAt` 是材料创建与核验的 Unix 秒。

```json
{"restorePoints":[{"version":"1.2.0","point":"11111111111111111111111111111111","created":1700000000,"verifiedAt":1700000010,"sourceVerified":true,"compatibility":"unverified","actions":["verify"]}]}
```

`compatibility` 使用上表中的原因码或 `passed`。有真实验证时填 `checkedAt`。`passed` 另需 `evidence`（独立证据的 64 位小写十六进制摘要）和 `preserves`（CPA 为 `configuration`、Keeper 为 `usage`、Billing 为 `ledger`）。适配器必须独立保存、核对并及时作废证据，Deck 只核对声明、授权及操作回执。已通过且原生允许保留当前数据时才可显式列出 `rollback`。若目标程序要求还原旧状态文件，不开放该动作。

页面按版本选择，仅在管理员确认后发送独立的 `verify` 或 `rollback`，逐池映射私有点 ID。已在目标版且健康的池跳过。两种操作成功时都须在 `ok=true`、`reason=""` 之外回送相同的 `id` 和 `point`。`verify` 另须回送实际 `compatibility`，只用隔离副本，不接触真实上游或改动线上程序与数据。Deck 复读同一目标及本次 `checkedAt`，要求当前程序未变。验证不自动发起回退。旧版读写失败与未验证分别记录。选择、刷新、普通备份和定时任务均不会触发额外验证。

### 本地软链接适配器

已预置多个受信任单文件版本时可使用内置适配器。以下脚本为 `maintenance_adapter`，使用发行版环境。目录、文件和配置均由 root 管理，清单 0600，独立状态目录 0700。目标链接须为指向清单内文件的绝对符号链接。

```sh
#!/bin/sh
exec /opt/example/deck/bin/python -I -B -m cpa_deck.managed.link_adapter /etc/example/components.toml
```

```toml
[[target]]
component = "billing"
scope = "spruce"
link = "/opt/example/billing/current"
state = "/var/lib/example/billing"
hook = "/usr/local/libexec/example-billing"
candidate = "1.1.0"
[target.versions."1.0.0"]
file = "/opt/example/billing/1.0.0/plugin"
sha256 = "<verified digest>"
[target.versions."1.1.0"]
file = "/opt/example/billing/1.1.0/plugin"
sha256 = "<verified digest>"
```

每个目标配备独立的 0700 `hook`。它从标准输入读 `phase, component, scope, pools, version, file, point`，成功返回 0。`health` 检查实际运行版本和健康，`compatible` 在切换前验证当前数据可被目标程序安全使用，有疑问即拒绝。两者须快速只读。`snapshot` 在指定专用目录建立一致性数据备份，`verify` 验证该备份，`activate` 仅重启目标服务并等待就绪。不要用空操作代替校验。

适配器校验 SHA-256，升级时先备份当前程序并验证数据快照，再原子切换软链接。激活失败时仅在兼容性复核通过后切回旧程序。不会写回历史数据库。原软链接配置仍由运营者管理保留。可单独启用[专属恢复点轮转](DAILY.md)。通过新引导安装的整套服务使用内置适配器，支持 Keeper 容器。自定义布局仍需接入适配器。

回退 Deck 时等任务结束，保留 `jobs/maintenance.sqlite3` 和操作库，恢复旧配置、wheel 与同版页面。旧版本不能读取新增的配置键。
