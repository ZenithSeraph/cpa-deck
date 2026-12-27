# 兼容性与共享前端

新主机可用[初始引导](GUIDE.md)。既有主机请先核对适配器和[定时接管说明](DAILY.md)。引导生成的独立管理入口仅监听回环地址。启用主机建池前须另行配置完整网关与重载方式。

[可选组件维护与账号重置](MAINTENANCE.md)

[English](COMPATIBILITY_EN.md) · [中文首页](../README.zh-CN.md)

## 0.10.2 的范围

| 组件 | 接入方式和已验证范围 |
| --- | --- |
| Deck | Python 3.11–3.14，systemd，独立模式单进程、SQLite 格式 1。托管模式依赖 [主机布局和额外组件](MANAGED.md)。服务端仅支持 Linux |
| [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI/blob/main/docs/management-api-v8.md) | 以 8.1.31 验证 `/v8/management/config/access/api-keys`。写入要求强 ETag、If-Match 和写后回读。不自动降级到其他写协议 |
| [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center) | 独立模式为 HTTPS 链接，由目标面板鉴权。托管模式可选按池代理，只允许总管理员打开 |
| [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) | 以 1.5.6 验证插件自有路径 `/v0/management/plugins/cpa-key-billing/*` 下的 keys、sync、concurrency、plans 和 unbind。支持 `credentials/sync` 仅发送 `config_ref` 的格式。另可选只读 SQLite `request_events` |
| [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) | 以 2.2.3 验证登录、缓存、登出。按本地 `usage_identities` 中的有效 Codex OAuth 身份选择缓存。只使用登录密码，不支持需要交互式二次验证的 Keeper 登录 |
| 浏览器 | 现代 Chromium 的桌面与移动视口。移动视口验证不等同于实体设备或 Safari 验证 |

最小安装只依赖可用的 CPA 管理接口和 Cloudflare Access。生产服务单实例运行在回环地址，禁止用多个 worker 或多个 Deck 实例共写一套 CPA。API Key 的生成和撤销走原生 CPA 接口。服务不提供模型代理，不能保证撤销前已经开始的连接立即停止。

## CPA v8 接口

[上游公告](https://github.com/router-for-me/CLIProxyAPI/blob/main/README_CN.md)计划于 2027 年 1 月 1 日 00:00 UTC 停用内置 v0 管理接口。Deck 使用 `/v8/management/plugins` 识别运行中的插件，通过 `/v8/management/config/plugins/configs/cpa-key-billing` 读取 Billing 配置。价格刷新从 `/v8/management/config/access/api-keys` 取得客户端 Key 数组。`/v8/management/config/api-keys` 是上游供应商配置，不能用作客户端 Key 列表。

保留插件自己注册的业务接口和资源路径。升级时请同时检查独立运行的维护脚本和第三方面板。托管代理只转换已核对的等价操作，不保证依赖旧内置接口的任意客户端可用。

## 统计口径

- 使用账本中记录的币种、金额和价格来源，不按当前价格重算。24 小时与 72 小时窗口均含起点、不含采样时刻。时间戳按纳秒读取。只能部分计价时标明不完整，未知金额和已确认的零值分开。
- 按 `billing_model` 分组，空值回退到 `upstream_model`。数据库缺表、字段不符、查询超时、记录异常或超过分组上限时，用量可能不可用。覆盖状态取决于配置的接入日期与保留期，不证明采集过程中从未中断。
- Keeper 按套餐显示实际缓存窗口。按 [OpenAI 共享用量规则](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits)，Pro 各档和 Business Premium 的通用额度只展示周窗口。Plus 和 Business Standard 可同时展示 5 小时与周窗口。独立模型或功能限制不折入通用额度。同一账号同一窗口的重复项只计一次，互相冲突的窗口不作有效读数。普通页面刷新只读取已有数据。托管模式可另行开启主动刷新和账号自动启停。网络错误、上游服务错误事件与账本失败记录代表不同的指标。
- 预算周期按 Billing 处理，30 天不是自然月。独占单一美元窗口以外的复杂限制在原生插件处理。修改同一周期的金额需保留窗口 ID 和已有周期锚点。并发 0 表示不设上限。
- 默认通过浏览器本地时区显示时间。统计窗口按绝对时刻计算，不随显示时区变化。

## 导出共享页面

有兼容管理后端时，可以只使用同一发行包内的页面。普通独立安装无需导出。使用 Python 3.11+。指定时区时系统需有 IANA 时区数据。

```bash
python3 tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com \
  --timezone Etc/UTC --timezone-label UTC \
  --access-group "Example Team"
```

`--output` 必填，选择不存在或为空的目录。其余均可省略。`--public-origin` 是公开站点的 HTTPS 根地址，供管理页链接和预览使用。`--timezone` 使用 IANA 名称，`--timezone-label` 只改变文字。`--access-group` 只替换帮助文案，不向 Cloudflare 写策略。不要传入密码或令牌。

导出结果包含 `internal/` 下 14 个文件、`public/` 下 3 个文件。版本参数按整体内容摘要生成，标准输出逐一列出 SHA-256 与相对路径。同一提交和同一组选项可重复导出。使用真实主机名、时区或分组导出的资源只供该部署使用，不要回传到公共仓库。

升级时先在隔离目录导出新版本，校验两个站点的资源、接口协议与权限后整体替换，保留上一套完整目录供回滚。不要混用新旧 JS 和 HTML。不要把 `internal/` 作为允许匿名浏览的静态目录发布。源站和入口均须保护 HTML、静态资源、每次 API 访问及原生代理路径。

入口会根据浏览器保存的 `cpa-deck-language`（`zh` 或 `en`）选择语言。页面 URL 中有效的 `lang` 参数优先。语言与权限、站点时区相互独立。主页面脚本由 `cpa_deck/assets.py` 在服务端或导出时组装，公开页只使用通用和公开文案。保留原始文件名即可，无需代理新的翻译接口。

## 接口约定

应用版本 `0.10.2` 与界面协议 `2.0.0-portal` 相互独立。以 [路由](../cpa_deck/http.py)、[服务](../cpa_deck/service.py)、[公开投影](../cpa_deck/metrics.py) 和 [只读示例](../cpa_deck/demo.py) 为可执行参考。

| 路由 | 用途 |
| --- | --- |
| `/ops/`、`/ops/pools/`、`/ops/pools/<slug>/` | 全局管理、选池、原单池页面。托管模式下原单池页面只限总管理员 |
| `GET /ops-pool-api/<slug>/workspace/` | 托管模式下，`capabilities.deckWorkspace` 启用时，选池页为池管理员打开此工作区 |
| `GET /ops-access` | `role`、`sessionActor`、`accessMode`、`pools[]`、`canManagePools`、个人 `permissions` 和 `accessRevision`。池对象含字符串 `id`、`slug`、`name`、`role` |
| `/ops-api/`、`/ops-pool-api/<slug>/` | 总管理员与按池授权的两个 API 前缀。每次访问都由后端检查当前权限和实际目标 |
| `GET status?compact=2`、`GET operations` | 当前授权范围的 `cliproxyStacks`、采样时间和事件，单池响应同时返回 `scope.pool` |
| `GET latency?pool=…&hours=24` | 仅按需查询一个已授权号池的 24 或 72 小时数据。`latency` 返回可用状态、计数与首字和完成耗时百分位，不含单条事件 |
| `GET keys?pool=…`、`GET keys/limits?pool=…` | 受限的成员与原生 Key 标识、版本、预算和并发 |
| `POST members/update`、`keys/create`、`keys/delete`、`keys/limits` | 变更使用请求编号和当前版本。独立版同时要求 HTTPS 同源、JSON 和 `X-Deck-Request: 1` |
| `POST upstream`、`POST keys/reveal` | 托管模式下本池固定操作和按需查看单个下游 Key。每次复核权限。测试先预览，确认后仅提交一次 |
| `GET/POST admins`、`GET/POST pools` | 仅全局前缀。`admins` 的 `Batch` 以同一版本对现有人员批量授予或收回操作。独立版允许管理员分配和已登记号池启停，启停在页面先预览再确认 |
| `POST quota/reset` | 仅按池前缀。两个模式都支持，需启用 `banked_reset` |
| `POST quota/guard` | 托管模式。总管理员和获 Credit 保护授权的本池管理员可切换账号自动启停或确认恢复 |
| `GET/POST /ops-api/maintenance` | 仅总管理员。两种模式绑定本机更新服务后均可更新 Deck。托管模式另可启用 CPA、Keeper、Billing 维护 |
| `/<slug>/`、`/ops-public-api/<slug>/status?compact=1` | 仅独立公开域名，GET。`public=true`、单个 `stacks[]`，可选 `weeklyQuota`、`usageSummary`、`modelUsage`、`keyUsage24h` 与 `keyUsage72h`。兼容既有 `keyUsage` 数据 |

独立后端返回 `capabilities.standalone=true`，以每池 `links`、`billing`、`limits`、`writable`、`bankedReset` 控制显示。省略 `capabilities` 时保留原有兼容后端的入口与交互。托管后端还可提供主机指标、网关与上游事件、价格检查、账号自动启停、建池任务、诊断和同源原生代理。独立版没有这些特权接口，不会因修改页面字段得到主机权限。

`portal-native-scope.js` 仅供已有受保护代理集成，处理浏览器路径与存储前缀。脚本中的会话标记是公开常量，不能作为认证依据。代理必须自己验证 Access、实际身份、池权限和上游目标，并在服务端处理凭据。独立后端不提供该代理，不会用此标记登录。

登录者的 `permissions` 适用于本人获分配的全部池。`GET /ops-api/admins` 仅向所有者提供 `permissionOptions` 和每人的 `permissions`。Add 或 Set 随当前版本提交选项中的不重复标识列表。空列表为只读。编辑时省略该字段会保留现有权限。新建时省略会使用日常管理预设，托管模式为 13 项，独立模式为全部 6 项。已撤权人员重新分配时请明确选择，勿把重新分配当作新建。新客户端应始终明确提交所选权限。编辑所有者或撤权时不要发送此字段。详见[授权说明](ACCESS.md#4-分配和验收池权限)。

### 重复读取与模型排行

管理页再次请求同一接口时，可用 `since` 传回上一次的 `snapshotId`。只有收到 `unchanged=true`、编号一致且当前身份、角色、号池范围仍然相符时，才复用原号池数据。另行更新随响应返回的操作记录。权限变化时清除旧视图。主动刷新请求完整结果。即使快照未变，若 `accessRevision` 变化也要重新核对权限。服务端继续逐请求鉴权。

托管版 `compact=2` 仅在密钥列表完整时才可能返回 `keyUsage.modelIdle`。按 `keyId` 对照 `keyUsage.items`，只为当前所选模型补齐缺少的在用密钥，每把一次。用模板覆盖该行用量和最近活动字段。没有模板时直接使用返回的行，账本不可用时不得补零。旧管理页仍可用 `compact=1` 或默认格式。公开响应继续使用独立的字段白名单。

托管内页在 `compact=2` 后加 `modelRows=summary` 精简各模型的排行。每行保留密钥标识、显示名、历史标记与两个时间窗口。完整的美元记账窗口可用 `recordedUsd` 表示金额，同时返回 `requests` 和 `successRate`。其余窗口及旧版服务仍使用 `money` 对象。总计与主密钥列表保持原样。

## 验证边界

0.10.2 以虚构凭据和账本测试授权、重置、人工开关及故障恢复。初始化页已检查官方发行文件摘要、服务模拟和回退。未在真实空白主机完成端到端安装、真实重置、生产程序回退或整机冷启动。[离线核验](OFFLINE.md)无法代替目标环境的健康检查。

0.3.0 使用合成数据验证两种语言的页面、权限与写入流程，检查窄屏、语言记忆、筛选、公开排行和访问拒绝。依赖与部署格式沿用 0.2.0。下列系统级安装与冷启动记录来自此前版本，未对本版重复整机冷启动。

此前在隔离 Debian 13 x86-64、Python 3.13、systemd 上使用合成身份、临时凭据与虚构数据。独立模式覆盖干净安装、中断重试、首次激活失败恢复、从已发布 0.1.0 升级、回滚、服务重启及关机后冷启动。托管模式覆盖同一 wheel 的独立安装目录、严格预检、兼容脚本、systemd 启动及诊断中断恢复。UI 按 320–1440 像素的多个视口检查，包括键盘切换与减少动态效果。

使用真实组件二进制验证了空账本读取、生成和撤销原生 Key、同步、并发、设定与修改预算、解除绑定、Keeper 缓存接口。计费事件、套餐与大量用量在本地使用合成数据验证。未通过真实付费推理验证扣费、超限、并发拦截或供应商额度。Cloudflare 测试使用临时 RSA 签名和本地模拟公钥，部署者仍需在自己的域名测试 Access、Tunnel 和面板登录。其他架构或第三方版本需单独验证。
