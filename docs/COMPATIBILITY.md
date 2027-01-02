# 兼容性与共享前端

新主机可用[初始引导](GUIDE.md)。既有主机请先核对适配器和[定时接管说明](DAILY.md)。引导生成的独立管理入口仅监听回环地址。启用主机建池前须另行配置完整网关与重载方式。

[可选组件维护与账号重置](MAINTENANCE.md)

[English](COMPATIBILITY_EN.md) · [中文首页](../README.zh-CN.md)

## 支持范围

| 组件 | 0.15.5 接入条件 |
| --- | --- |
| Deck | Python 3.11–3.14，systemd，独立模式单进程、SQLite 格式 1。托管模式依赖 [主机布局和额外组件](MANAGED.md)。服务端仅支持 Linux |
| [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/docs/management-api-v8.md) | 内置管理接口使用 v8。写入客户端 Key 要求强 ETag、`If-Match` 和写后回读。Billing 限制、同步 Key、账号测试和托管价格任务需要 CPA 自 8.1.29 起提供的插件专属路由和运行代次校验。调度写入另需正式版 CPA 8.1.31 或更新的兼容 8.x |
| [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center) | 独立模式为 HTTPS 链接，由目标面板鉴权。托管模式可选按池代理，只允许总管理员打开 |
| [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) | 独立周期和统一周期的美元预算均需 Billing 1.4.13 或以上的 `amount`、`currency` 格式。并发、同步、解绑按实际路由核对。另可只读 SQLite `request_events` |
| [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) | 按本地 `usage_identities` 中的有效 Codex OAuth 身份读取额度缓存。需要密码登录、会话 Cookie 和登出。需要交互式二次验证的登录不受支持 |
| 浏览器 | 现代 Chromium 的桌面与移动视口。移动视口验证不等同于实体设备或 Safari 验证 |

最小安装只依赖可用的 CPA 管理接口和 Cloudflare Access。生产服务单实例运行在回环地址，禁止用多个 worker 或多个 Deck 实例共写一套 CPA。API Key 的生成和撤销走原生 CPA 接口。服务不提供模型代理，不能保证撤销前已经开始的连接立即停止。

**组件更新规则**　Deck 随版本淘汰上游已停止维护的旧接口。升级前逐池核对实际使用的功能，缺少所需接口时先升级相应组件。Deck 不用试写探测能力，也不在失败后改走旧接口重发。旧版 Deck 本身的[升级和回滚](UPGRADE.md)另按配置、数据和目标版本核对。

## CPA v8 接口

根据[上游公告](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/README_CN.md#L6)，CPA 计划于 2027 年 1 月 1 日 00:00 UTC 停用内置 v0 管理接口，插件自行注册的管理接口和资源路径不受影响。Deck 通过 `/v8/management/config/plugins/configs/cpa-key-billing` 读取 Billing 配置。价格刷新从 `/v8/management/config/access/api-keys` 取得客户端 Key 数组。`/v8/management/config/api-keys` 是上游供应商配置，不能用作客户端 Key 列表。

**接入已有实例**　独立部署沿用各池实际的回环地址和端口。托管引导的[固定安装材料](../cpa_deck/managed/seed.py)为 CPA 8.1.31、Billing 1.5.6、Keeper 2.2.3 和 CPAMC 1.29.8。这些是引导时的组合，既有实例按下列操作逐项核验能力。Deck 升级不会强制替换已安装的组件。

**请求调度**　在「上游管理」里按权限选择账号、供应商 Key、请求调度或保护与转发。调度写入要求 `config-version=8`、可识别的 `X-CPA-Version`、强 ETag 和独立实例。按 [CPA 的原生配置](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/config.example.yaml#L199-L258)选择轮询、按权重分配或优先填满。仅向 `PATCH /v8/management/config` 发送修改过的调度字段。OAuth 账号的优先级和权重走凭据接口，直接配置的供应商 Key 按类别更新并回读。多把 Key 共用的组优先级、严格会话规则和自定义配置请在 CPA 核对。Deck 不代理请求，也不另存会话绑定。

**Billing 路由**　管理预算、并发和同步 Key 时，Deck 从 `GET /v8/management/plugins` 确认本池插件已注册、启用且未熔断，核对 `management_routes` 中的方法和完整路径，并用 `X-CPA-Plugin-Generation` 传递当前 `runtime_generation`。例如，Billing [注册的路径](https://github.com/haowang02/cpa-plugin-key-billing/blob/v1.5.6/internal/plugin/management.go#L14)是 `/v0/management/plugins/cpa-key-billing/keys`，Deck 通过 [CPA 的插件专属路由](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.29/internal/pluginhost/management.go#L519-L524)请求 `/v8/management/plugin-routes/cpa-key-billing/plugins/cpa-key-billing/keys`。

- 读取限制需要 `GET /keys` 和 `GET /plans`。按操作另需 `POST /keys/sync`、`POST /keys/concurrency`、`POST /keys/unbind`、`POST /plans` 或 `PATCH /plans`。插件换代或回执不明时先核对原操作结果。
- 托管新池初始化只同步本次引导创建的首把 Key，既有池的启动检查不会同步。账号原生测试需要 `GET /credentials/test-model` 和 `POST /credentials/test`，确认测试和可能的费用后才发起。托管参考价需要 `GET /prices/reference/status` 和刷新时的 `POST /prices/reference/refresh`。覆盖检查读取 `GET /prices`。需同步自定义美元价时另需 `GET /prices/reference` 和 `PUT /prices`。这些调用按本池本次操作绑定插件代次，注册信息提供制品摘要时同时传递 `X-CPA-Plugin-SHA256`。缺少所需能力时停止对应操作。
- [Billing 1.4.12](https://github.com/haowang02/cpa-plugin-key-billing/blob/v1.4.12/internal/billing/plan.go#L12-L28) 等旧版虽支持周期锚点，仍使用 `amount_usd`。设置美元预算或按含预算的模板发放前，请升级至 [1.4.13](https://github.com/haowang02/cpa-plugin-key-billing/blob/v1.4.13/internal/billing/plan.go#L13-L29) 或更高兼容版本。Billing 1.5.6 无法把一把 Key 的消费和在途并发转给另一把。轮换和重发仅在确认没有需要转移的限制时继续。

升级时请同时检查独立运行的维护脚本和第三方面板。托管代理只转换已核对的等价操作。Billing 的 `credentials/sync` 支持仅发送 `config_ref` 的格式。

## Keeper 额度接口

在 Keeper 的部署前缀下使用 `/api/v1`。普通读取通过 `POST /auth/login` 登录，向 [`POST /quota/cache`](https://github.com/Willxup/cpa-usage-keeper/blob/v2.3.1/internal/api/quota.go#L151-L177) 提交本池的 `auth_indexes`，读取 `items`，再通过 `POST /auth/logout` 登出。另行启用主动刷新时，需要 [`POST /quota/refresh` 和 `GET /quota/refresh/<auth_index>`](https://github.com/Willxup/cpa-usage-keeper/blob/v2.3.1/internal/api/quota.go#L212-L267) 提交任务并逐账号查询。受理不代表已完成。托管代理仅开放明确允许的接口，不转发 `usage/sessions`。

## 统计口径

- 使用账本中记录的币种、金额和价格来源，不按当前价格重算。24 小时与 72 小时窗口均含起点、不含采样时刻。时间戳按纳秒读取。只能部分计价时标明不完整，未知金额和已确认的零值分开。
- 按 `billing_model` 分组，空值回退到 `upstream_model`。数据库缺表、字段不符、查询超时、记录异常或超过分组上限时，用量可能不可用。覆盖状态取决于配置的接入日期与保留期，不证明采集过程中从未中断。
- Keeper 按套餐显示实际缓存窗口。按 [OpenAI 共享用量规则](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits)，Pro 各档和 Business Premium 的通用额度只展示周窗口。Plus 和 Business Standard 可同时展示 5 小时与周窗口。独立模型或功能限制不折入通用额度。同一账号同一窗口的重复项只计一次，互相冲突的窗口不作有效读数。普通页面刷新只读取已有数据。两种模式都可另行开启主动刷新和账号自动启停。网络错误、上游服务错误事件与账本失败记录代表不同的指标。
- 预算周期按 Billing 处理，30 天不是自然月。独占单一美元窗口以外的复杂限制在原生插件处理。修改同一周期的金额需保留窗口 ID 和已有周期锚点。并发 0 表示不设上限。
- 两端按 [Deck 时区](CONFIGURATION.md#deck-时区)显示，浏览器无法识别时使用标有 UTC 的时间。统计窗口按绝对时刻计算。

## 导出共享页面

有兼容管理后端时，可以只使用同一发行包内的页面。普通独立安装无需导出。使用 Python 3.11+。指定时区时系统需有 IANA 时区数据。

```bash
python3 tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com \
  --timezone Etc/UTC --timezone-label UTC \
  --access-group "Example Team"
```

`--output` 必填，选择不存在或为空的目录。其余均可省略。`--public-origin` 是公开站点的 HTTPS 根地址，供管理页链接和预览使用。`--timezone` 为静态页提供初始 IANA 时区。成功读取状态后以 Deck 时区为准。`--timezone-label` 仅保留给旧资源。`--access-group` 只替换帮助文案，不向 Cloudflare 写策略。不要传入密码或令牌。

导出结果包含 `internal/` 下 14 个文件、`public/` 下 3 个文件。版本参数按整体内容摘要生成，标准输出逐一列出 SHA-256 与相对路径。同一提交和同一组选项可重复导出。使用真实主机名、时区或分组导出的资源只供该部署使用，不要回传到公共仓库。

升级时先在隔离目录导出新版本，校验两个站点的资源、接口协议与权限后整体替换，保留上一套完整目录供回滚。不要混用新旧 JS 和 HTML。不要把 `internal/` 作为允许匿名浏览的静态目录发布。源站和入口均须保护 HTML、静态资源、每次 API 访问及原生代理路径。

入口会根据浏览器保存的 `cpa-deck-language`（`zh` 或 `en`）选择语言。页面 URL 中有效的 `lang` 参数优先。语言与权限、站点时区相互独立。主页面脚本由 `cpa_deck/assets.py` 在服务端或导出时组装，公开页只使用通用和公开文案。保留原始文件名即可，无需代理新的翻译接口。

## 接口约定

应用版本与两套界面协议分别维护。0.15.5 管理界面和公开页均使用 `3.0.0-portal`。以 [路由](../cpa_deck/http.py)、[服务](../cpa_deck/service.py)、[公开投影](../cpa_deck/publication.py) 和 [只读示例](../cpa_deck/demo.py) 为可执行参考。

**Fast 兼容性**　0.12.0 新增 `fast`，在 CPA 8.1.38 上核对过 `PUT /v8/management/config/requests/payload/filter` 的强版本条件、冲突保护和写后读回。前端根据后端返回的能力和本池授权显示操作。

| 路由 | 用途 |
| --- | --- |
| `/`、`/admin/`、`/pools/`、`/pools/<slug>/` | 管理域统一入口、全站管理、选择号池、按实时权限显示的工作区。托管网关须完成[管理入口迁移](MANAGED.md#迁移管理入口)。工作区用内部标识，公开页用公开代号 |
| `/account/` | 由「登录安全」同源打开。只跳转到已核实的团队门户根地址，不带查询参数。旧入口 `/ops-api/account-security` 仍受核权和来源检查 |
| `/ops/`、`/ops/pools/`、`/ops/pools/<slug>/` | 独立版升级后、托管站点切换管理网关后，旧管理页面返回 404，无跳转。只收藏管理域首页 `/` |
| `GET /ops-pool-api/<slug>/workspace/` | 旧网关在迁移前仍使用该页面。新网关对此页面返回 404，无跳转。本前缀下仅保留按需加载的 `upstream.js` 和 `upstream.css` |
| `GET /ops-access` | `role`、`sessionActor`、`accessMode`、`pools[]`、`canManagePools`、个人 `permissions` 和 `accessRevision`。池对象含字符串 `id`、`slug`、`name`、`role` |
| `/ops-api/`、`/ops-pool-api/<slug>/` | 总管理员与按池授权的两个 API 前缀。每次访问都由后端检查当前权限和实际目标 |
| `GET status?compact=2`、`GET operations` | 当前授权范围的 `cliproxyStacks`、采样时间和事件，单池响应同时返回 `scope.pool` |
| `GET latency?pool=…&hours=24` | 仅按需查询一个已授权号池的 24 或 72 小时数据。`latency` 返回可用状态、计数与首字和完成耗时百分位，不含单条事件 |
| `GET keys?pool=…`、`GET keys/limits?pool=…` | 本池成员、脱敏 Key 和版本。预算、并发另查，分别按权限返回。批量操作还需 `batchVersion` |
| `POST members/link`、`members/update`、`members/delete`、`keys/create`、`keys/delete`、`keys/rotate`、`keys/limits` | 按操作核对当前对象和版本。写入使用请求编号。独立版同时要求 HTTPS 同源、JSON 和 `X-Deck-Request: 1` |
| 独立版 `POST members/update` | 0.13.0 起，新编辑须携带 `expectedVersion` 和打开表单时本池的 `expectedProfile`，含原 `alias`、`fullname`、`inactiveSince`（在用时为 `null`）、`generatedName`、`linkRequired`（缺省均为 `false`）。资料或恢复意图变化会被拒绝。已确认的原请求仍可查回执。托管模式不发送 `expectedProfile`。 |
| `GET/POST keys/template`、`POST operations` | 核对发放模板版本。发放或轮换响应丢失时按原编号查回执，不再写入，不返回密钥明文 |
| `POST upstream`、`POST keys/reveal` | 本池固定上游操作和按需查看一把下游 Key。每次核权，测试先预览再确认。独立模式分别要求 `upstream` 和 `keys_write` |
| `POST upstream` 的 `fast`、`fastSet` | 需要 `fast` 权限。`GET /ops-access` 返回 `capabilities.fastControl` 后，先用 `fast` 查询本池。`fastSet` 只接收 `pool`、`action`、查询返回的 `version` 和布尔值 `enabled`。自定义策略不返回可编辑版本。未收到回执时重新读取，不重提修改。 |
| `GET/POST admins`、`GET/POST pools` | 仅全局前缀。`admins` 的 `Batch` 以同一版本对现有人员批量授予或收回操作。独立版允许管理员分配和已登记号池启停，启停在页面先预览再确认 |
| `POST profile` | 托管模式按池前缀，需支持 `poolEdit`。以 `phase=read` 读本池资料及版本，`preview` 提交 `pool`、`version`、`displayName` 和 `summary`，`apply` 加回 `ticket`、`expires`。收到 202 后用 `read` 和返回的 `jobId` 核实结果 |
| `POST diagnostics` | 托管模式的池管理员须同时有 `diagnostics` 和 `diagnosticRun`。单有前者只能看本池脱敏历史。执行会调用模型，可能计费 |
| `POST quota/reset` | 仅按池前缀。两个模式都支持，需启用 `banked_reset`。查询次数需 `resetCheck` 或 `reset`，确认消耗须有 `reset` |
| `POST quota/refresh` | 主动向 Keeper 请求本池 Codex 额度。独立模式要求 `keeper_refresh`。受理不能证明已完成 |
| `POST quota/guard` | 独立模式要求 `quota_guard`，使用本池前缀。开启需 `guard`，关闭需 `guardDisable`。关闭时立即恢复还需 `accountEnable` 和 `resumePaused` |
| `GET/POST /ops-api/maintenance` | 仅总管理员。两种模式绑定本机更新服务后均可更新 Deck。托管模式另可启用 CPA、Keeper、Billing 维护 |
| `/<code>/`、`/ops-public-api/<code>/status?compact=1` | 仅独立公开域名，GET。`public=true`、单个 `stacks[]`。0.15.0 起按池选择是否提供 `poolStatus`。池关闭精确周额度后不返回 `weeklyQuota`，客户端应清空旧值。可选 `plans`、`accountCount`、`weeklyQuota`、`usageSummary`、`modelUsage`、`keyUsage24h` 与 `keyUsage72h`。兼容既有 `keyUsage` 数据 |

独立后端返回 `capabilities.standalone=true`，以每池 `links`、`billing`、`limits`、`writable`、`bankedReset`、`codexLogin`、`upstream`、`keeperRefresh`、`quotaGuard` 和操作者的当前权限控制显示。池管理员进入工作区时必须确认独立模式或获知 `deckWorkspace` 能力。不能确认时返回首页重读权限。托管后端还可提供主机指标、网关与上游事件、价格检查、建池任务、诊断和同源原生代理。独立版没有这些特权接口，不会因修改页面字段得到主机权限。

`portal-native-scope.js` 仅供已有受保护代理集成，处理浏览器路径与存储前缀。脚本中的会话标记是公开常量，不能作为认证依据。代理必须自己验证 Access、实际身份、池权限和上游目标，并在服务端处理凭据。独立后端不提供该代理，不会用此标记登录。

**0.15.5 调度与排序。** 先读 `routeView`，沿用本次行序。切入加权时先填写完整的 `weights` 数组，经 `routePrepare` 逐项确认有变化的权重。轮询和加权均要求将可独立排序的上游设为同级。使用 `routeLevel` 提交目标 `mode`、当前 `version` 和首个待调整行的 `index`，由服务端将该行原生优先级设为 0。停止接受直接指定数值的 `routePriority` 操作，保留同名排序权限。完成后以 `routeMode` 确认策略，加权时一并提交完整权重。

优先填满时，先用 `routeMode` 切换至 `fill-first`，再由 Deck 将拖动顺序转换为 `routeOrder` 的 `priorities` 数组。每次调整只更新一行。回读确认行序、凭据和配置后，使用新的 `version` 继续。冲突或结果不明时重新读取，禁止自动重投。

0.15.0 起，池管理员从 `GET /ops-access` 的 `poolPermissions` 按当前池内部标识读取权限。顶层 `permissions` 仅为本人各生效池的权限交集。切池时须重新选取本池权限，不能用并集。只有总管理员能通过 `GET /ops-api/admins` 读取 `profiles`、`basicPermissions`、`permissionOptions` 和实际分配。见[授权说明](ACCESS.md#4-分配和验收池权限)。

以 `scopedPermissions: true` 确认分池协议。名单中每人的 `poolPolicies` 按本次返回的 `pools[].id` 索引。独立模式用端口字符串，托管模式用内部标识。不同池等级不同时，个人 `profile` 汇总为 `mixed`。各池详情中的 `permissions` 含基础项，写入时仅提交可调项。

日常、高级、负责人预设分别选中 2、19、37 项，另有 7 项基础权限。按 `excludedDailyPermissions` 和 `leadOnlyPermissions` 限定可选范围。首次升级时，原有效池管理员统一按日常生效。独立模式写入新版分配，托管模式在显式保存前按日常解释旧名单。两种模式均将策略代次计入名单版本。旧表单发生版本冲突（HTTP 409）后请重新读取和预览。

托管模式下，总管理员只有在收到 `canDeleteRevoked: true` 时才可清理已撤销的记录。向 `POST /ops-api/admins` 仅提交 `action: "Delete"`、`email` 和最新名单的 `version`。服务端再次核对总管理员身份、名单版本和明确的撤销状态。旧版未声明此能力时不显示「删除」。独立模式撤权已移除记录。两种模式都不会代改 Cloudflare。

- 新客户端用当前名单版本提交 `Add` 或 `Set`，`poolPolicies` 的键与 `pools` 中选择的启用池一一对应。每个值只含 `profile` 和 `permissions`，例如 `{"profile":"daily","permissions":["issue","resetCheck"]}`。等级可选 `daily`、`advanced` 或 `lead`。权限标识不可重复，空数组仅保留基础权限。不得同时传入顶层 `profile` 或 `permissions`。无需重发停用池。
- `Batch` 的 `poolTargets` 必须列出 `emails` 中每个人及本次操作的具体启用池 ID 列表。用 `profile=adjust` 逐项调整，`add` 和 `remove` 至少一项非空，两者不能包含同一操作。替换整个预设时，指定 `profile` 为 `daily`、`advanced` 或 `lead`，并将两个数组都留空。未选池保持原样。版本或目标改变后须重新预览。

### 重复读取与模型排行

管理页再次请求同一接口时，可用 `since` 传回上一次的 `snapshotId`。只有收到 `unchanged=true`、编号一致且当前身份、角色、号池范围仍然相符时，才复用原号池数据。另行更新随响应返回的操作记录。权限变化时清除旧视图。主动刷新请求完整结果。即使快照未变，若 `accessRevision` 变化也要重新核对权限。服务端继续逐请求鉴权。

两种模式的管理响应以 `keyUsage.byMember` 表示按人合并。只在同一个池的同份快照中，用 `keyId` 从主目录找到 `memberId`，分别合并当前模型、当前窗口有请求的 Key。未确认归属的用量只计入总量。旧版按 Key 的数据可用 `keyUsage.modelIdle` 补齐空行，账本不可用时不得补零。公开响应在服务端按人合并，不公开成员 ID 或单把 Key。

托管内页使用 `compact=2&modelRows=summary` 精简模型排行。每行保留 Key 标识、显示名、历史标记和两个窗口。完整的美元记账窗口可用 `recordedUsd` 表示金额，附请求数和成功统计。其余窗口及旧版服务仍使用 `money` 对象。

## 验证边界

- **0.15.0 静态核对**　对照了 CPA 8.1.29、8.1.41 和 8.1.43 的插件路由、8.1.31 和 8.1.43 的调度配置、Billing 1.4.12、1.4.13 和 1.5.6 的计划格式，以及 Keeper 2.3.1 的登录与额度接口。0.15.0 的 Linux CI 在隔离环境使用 CPA 8.1.31 和 Billing 1.5.6 验证了插件路由与统一周期。其他组合仍需分别核实。
- **0.14.0 隔离实测**　以 CPA 8.1.31 和 Billing 1.5.6 的真实程序、虚构账号与数据核对了 Key 同步、预算和并发，也核对了 Keeper 额度缓存。Keeper 登录、缓存、登出的既有实测参考版本为 2.2.3。

0.13.0 的管理入口已在隔离环境中用签名测试身份和 Nginx 核对，覆盖旧网关、新网关和向导专用网关。供应商选模和成员界面使用模拟数据核对。上线前还需在目标环境检查浏览器跳转、Access 登录和授权范围。

0.12.0 以虚构凭据和账本测试授权、重置、人工开关及故障恢复。初始化页已检查官方发行文件摘要、服务模拟和回退。未在真实空白主机完成端到端安装、真实重置、生产程序回退或整机冷启动。[离线核验](OFFLINE.md)无法代替目标环境的健康检查。

0.3.0 使用合成数据验证两种语言的页面、权限与写入流程，检查窄屏、语言记忆、筛选、公开排行和访问拒绝。依赖与部署格式沿用 0.2.0。下列系统级安装与冷启动记录来自此前版本，未对本版重复整机冷启动。

此前在隔离 Debian 13 x86-64、Python 3.13、systemd 上使用合成身份、临时凭据与虚构数据。独立模式覆盖干净安装、中断重试、首次激活失败恢复、从已发布 0.1.0 升级、回滚、服务重启及关机后冷启动。托管模式覆盖同一 wheel 的独立安装目录、严格预检、兼容脚本、systemd 启动及诊断中断恢复。UI 按 320–1440 像素的多个视口检查，包括键盘切换与减少动态效果。

使用真实组件二进制验证了空账本读取、生成和撤销原生 Key、同步、并发、设定与修改预算、解除绑定、Keeper 缓存接口。计费事件、套餐与大量用量在本地使用合成数据验证。未通过真实付费推理验证扣费、超限、并发拦截或供应商额度。Cloudflare 测试使用临时 RSA 签名和本地模拟公钥，部署者仍需在自己的域名测试 Access、Tunnel 和面板登录。其他架构或第三方版本需单独验证。
