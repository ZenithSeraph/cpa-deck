# 从域名接入到发出第一把 Key

[中文首页](../README.zh-CN.md) · [English](ACCESS_EN.md) · [首次安装](GUIDE.md) · [已有 Deck](UPGRADE.md)

**第一次部署的总管理员**从第 1 步开始。**受邀的池管理员**直接看[新池管理员首次登录](#新池管理员首次登录)。**已经拿到 Key 的成员**从[第 5 步](#5-测试客户端)开始。以下域名、身份和配图都是示例。

## 1. 先分清三个入口

```mermaid
flowchart LR
  A["总管理员或池管理员"] --> B["deck.example.com · Access"]
  B --> C["Deck · 核对角色和号池"]
  C -->|管理操作| P["CPA 号池"]
  U["持有本人 Key 的客户端"] --> G["api.example.com · 网关"]
  G -->|模型请求| P
  V["访客"] --> H["usage.example.com · 可选"]
  H --> S["已公开的单池汇总"]
```

| 域名 | 谁在用 | 验收重点 |
| --- | --- | --- |
| `deck.example.com` | 全体管理员从 `/` 登录 | **整个域名**均须登录，包括页面、管理 API 和原生面板。Deck 再核对身份、号池和操作权限。 |
| `api.example.com` | 模型客户端 | 使用本池的个人 Key，网关不提供管理入口。已有可用地址可以保留。 |
| `usage.example.com` | 按需开放给访客 | 只有选中的公开用量页和对应数据，无需管理员登录。 |

准备自己控制的域名。新接入 Cloudflare 时，按[官方说明启用 DNS](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/)，切换前核对现有记录，保留在用客户端的解析。先打通管理内页。安装向导不会替你修改 DNS 或开通公网模型网关。

## 2. 用 Cloudflare Access 保护整个管理域名

**Deck 官方推荐**在托管和独立模式下共用一份管理员邮箱名单。Cloudflare 负责登录，Deck 负责分配号池和操作权限。配好以后，新增管理员只需在 Deck 分池，再把同一个邮箱加入一次 Cloudflare 规则组。池管理员无需 Cloudflare 控制台账号。

| 入口 | 用途 | 谁可以进入 |
| --- | --- | --- |
| 团队门户（App Launcher） | 首次登记验证器，管理登录方式，打开 Deck | 管理员组里的邮箱 |
| 管理域首页 `https://deck.example.com/` | 日常使用 Deck | 同一组的成员用通行密钥登录，或同时通过邮箱验证码和验证器动态码。进入后再按 Deck 的授权分流 |

下面以新团队为例。门户、管理应用和独立 MFA 的有效期分别设为 **8 小时**，三处单独设置。这是推荐示例值。已有团队先核对组织级设置的影响，保留更严格的要求。

### 先在 Zero Trust 配好团队门户

1. **记下团队域名**。以下用 `example.cloudflareaccess.com` 举例。用自己的团队短名替换 `example`。保留一个能用的管理会话，再用隐私窗口测试新设置。
2. 在 **Integrations → Identity providers** 启用[邮箱验证码（One-time PIN）](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)和[通行密钥（Passkeys）](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/passkeys/)。
3. 打开 **Access controls → Policies → Rule groups**，新建一个[规则组](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/groups/)，例如 `Deck admins`。在 **Include → Emails** 先加入总管理员邮箱并保存。后面的三条 Allow 都选这一个组。
4. 在 **Access controls → Access settings** 启用[独立 MFA](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/)，允许 **Authenticator app**（TOTP）。在下方管理应用的邮箱登录策略中要求这一步。
5. 在同页进入 **Manage your App Launcher → Manage**。在 **Authentication** 只选上面两种登录方式，关闭自动跳转。在 **Policies** 建一条 **Allow**，在 **Include → Rule groups** 选管理员组。[团队门户](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/app-launcher/)要能让新成员先用邮箱验证码登录，不能要求他们先有尚未登记的验证器。
6. 打开 `https://example.cloudflareaccess.com/`，用获准邮箱收取验证码并登录。点右上角 **Account**，若有同名菜单再点一次。打开 **MFA Devices → Add an MFA device**，选验证器应用，用本人设备扫码，输入应用生成的六位动态码[完成登记](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/#enroll-authenticators)。此时还没有 Deck 卡片也正常。

### 再为 CPA Deck 单独授权

在 **Access controls → Applications** 创建[自托管应用](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)，选择 **Self-hosted and private**。命名为 **CPA Deck**，添加 `deck.example.com`，**路径留空**。核对所有子路径均受保护。在 **Login methods** 只选 **Passkeys** 和 **One-time PIN**，关闭自动跳转。按下表添加两条独立的 **Allow** 策略。

| 登录方式 | Include → Rule groups | Require → Login Methods | 该条策略的独立 MFA |
| --- | --- | --- | --- |
| 通行密钥 | 管理员组 | Passkeys | 仅在这条策略中关闭额外的动态码验证 |
| 邮箱验证码和动态码 | 管理员组 | One-time PIN | 要求验证器应用（TOTP），有效期 8 小时 |

每条策略都要同时核对组和登录方式。两条中满足一条即可。**只检查组的 Allow 仅用于团队门户**，不要把它复制到管理应用。保留默认拒绝，检查 Everyone、Bypass 和重叠路径。在应用层禁用独立 MFA 会使策略的动态码要求失效。保存前核对[策略组合](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/)和 [MFA 生效顺序](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/mfa-requirements/)。

在应用的 **Experience settings** 勾选 **Show application in App Launcher**。在 **Application domains** 选择管理域根地址，例如 `https://deck.example.com/`，保存后核对卡片目标。不要把卡片指向某个后台页面或安装向导。团队门户控制谁能进入门户。点击 **CPA Deck** 时仍须满足管理应用策略，Deck 再核对管理员身份及分池。

### 接通管理域和核对登录

1. 核对 Zero Trust 的团队域和此应用的 [AUD](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。例如团队域是 `example.cloudflareaccess.com`，向导只填 `example`。AUD 用于识别这个 Access 应用。连接器令牌和签名材料不要填进向导或放进截图。
2. 在 **Networking → Tunnels** 选取或[创建隧道](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)，连接器运行在这台 Linux 主机。进入 **Routes → Add route → Published application** 添加管理域名路由。仅在向导期间指向 `http://127.0.0.1:18742`。[回源 Host](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) 应为 `deck.example.com`。保留原请求的 HTTPS 标记和 Access JWT，回源端口只限本机。
3. 在没有登录状态的浏览器打开 `https://deck.example.com/ops/setup/?lang=zh`。应先出现 Access 验证。向导还没启动时，通过验证后可能提示源站不可用。若匿名访问能直接打开向导，先撤下路由并修正 Access。

Deck 核验签名、签发方、目标应用和时间条件，仅转发邮箱头无法获得权限。安装时在终端指定的邮箱对应**唯一总管理员**，抢先访问页面不会获得总管理权限。

### 以后怎样登录和管理验证方式

- **首次登录**。还没有通行密钥时，先按上面的步骤登记验证器，再点击门户中的 **CPA Deck**。选择邮箱登录，按提示先填邮件里的验证码，再填验证器里的动态码。已登记通行密钥的人可以直接选择通行密钥登录。
- **添加通行密钥**。在 Access 登录页选 **Sign in with a passkey → Don't have a passkey? Set one up**。验证身份后，按设备提示保存。另开隐私窗口验证能否登录，保留可用的备用方式。
- **日常使用**。收藏管理域首页。要管理本人登录方式，在 Deck 左下角点**登录安全**，手机上先展开菜单。进入团队门户里的 **Account**，在 **MFA Devices** 管理验证器，在 **Passkeys** 管理通行密钥。选择 **CPA Deck** 返回。不要把验证器密钥、动态码或 Cloudflare 令牌交给 Deck。
- **登录到期**。选池页会显示「重新登录」。如果正在使用管理页，在提示框中点「在新标签页续签」，完成验证后返回原页，必要时点「重新确认权限」。后台轮询会暂停。不要重复提交结果未明的操作，先核对当前记录。
- **核对结果**。用独立浏览器验证两条登录路径及未授权身份被拒。若门户里找不到 Deck，检查应用展示选项和组成员。若能进门户却进不了 Deck，依次核对管理应用策略、本人邮箱、Deck 应用 AUD 及本地管理员分配。

## 3. 安装并切换正式入口

在服务器按[启动步骤](GUIDE.md#1-建立可信入口)操作，填入上一步准备的管理域名、团队短名、AUD 和总管理员邮箱。浏览器使用同一身份登录，保留终端以便私下输入凭据。

![向导让用户选择已有 CPA 或新主机](images/setup.png)

| 安装路径 | 向导中怎么选 | 安装后将临时管理路由改到 |
| --- | --- | --- |
| 本机已有 CPA v8 | 取消勾选未安装的插件，先按默认只读接入。可选步骤支持时可输入 `SKIP` 跳过。 | `http://127.0.0.1:8740` |
| 新 Linux x86-64 主机 | 要添加账号和发 Key，勾选「成员、Key 与预算」和「添加账号与修改官方面板配置」。需要分权时再开管理员分配。自动任务独立选择。 | `http://127.0.0.1:18743` |

安装成功后，**编辑原管理路由**并保留 Access 和 Host 设置。后端端口 `18741` 保持私有。自行搭建的入口以[托管指南](MANAGED.md)中实际配置为准，不要让两个服务监听同一端口。

打开 `https://deck.example.com/?lang=zh`。确认身份显示为「总管理员」，当前池与快捷入口正确。退出登录后重新打开，确认 Access 会要求验证，原向导地址已不能安装。

**只收藏管理域首页 `/`。** 新版按登录身份选择页面。旧托管站点未完成[管理网关迁移](MANAGED.md#迁移管理入口)时，也从同一首页进入。

| 登录后看到的页面 | 适用范围 |
| --- | --- |
| 全站管理 `/admin/` | 仅总管理员，可进入各启用池的工作区 |
| 选择号池 `/pools/` | 列出本人获准的启用池 |
| 号池工作区 `/pools/<内部池标识>/` | 两种管理身份共用，按本池当前权限显示操作 |

**准备上游账号。** 已有可用上游可跳过。在「号池概览」选择[添加上游账号](MANAGED.md#登录上游账号)或[供应商 Key](MANAGED.md#上游密钥)。独立模式由总管理员按池[启用上游功能](CONFIGURATION.md#号池)。供应商 Key 需要 `upstream`。Codex 账号登录需要 `codex_login`，其他账号登录需要两个开关都开启。请勿分享登录链接、回调或设备码。

回调页打不开时仍可复制地址栏内容。提示缺少参数或来自另一次登录时，请在原窗口粘贴本次的完整地址。若已提交但结果未确认，先在 Deck 核对账号，切勿重复提交或分享链接。

**准备模型地址。** 已有网关请先验证外部 HTTPS 地址，再按池配置 [`api_url`](CONFIGURATION.md)。新托管站点先准备 API 域名的 DNS 和 TLS，[生成并审阅网关配置](MANAGED.md#3-配置页面和网关)，仅放行确认过的模型路径。原生管理端口保持私有。示例池 Spruce 使用代号 `demo`，所以模型地址以 `/api/demo/v1` 结尾。页面能显示地址后仍须实际验证连通性。

## 4. 分配和验收池权限

1. **总管理员在 Deck 分池**。在「管理员权限 → 新增池管理员」填写对方的登录邮箱和资料，勾选 Spruce，核对操作权限后保存。托管模式需先启用 `administrators`。
2. **Cloudflare 管理员放行邮箱**。打开 Zero Trust 的 **Access controls → Policies → Rule groups**，编辑上面两处共用的组。在 **Include → Emails** 追加同一个邮箱并保存，保留其他人。两边都会使用这次更新。不用给对方开 Cloudflare 控制台权限。
3. **发送邀请**。把团队门户根地址发给对方，例如 `https://example.cloudflareaccess.com/`。对方自己登记登录方式。不要转发带参数的登录链接、二维码或验证码。

**示例**　要让某人管理 Spruce 池的Key 限制，先分配 Spruce，再勾选「管理 Key 预算与并发」。保存前核对变更。换角色会覆盖其他单项调整。

新建时默认选「日常管理员」。点权限行可直接勾选或取消，点 **?** 只看说明。「还原权限」恢复打开表单时的选择。点「保存权限」后，对此人现在和以后分配的所有池生效，包括恢复启用的保留池。站点设置仍会限制实际可用的操作。

在**号池概览**或**用量统计**打开**显示设置**。所有在用池管理员都可以调整自己所管的池，总管理员可以调整全部池，无需单独授权。设置由同池管理员共享，保存后随页面正常刷新生效。

- **公开精确周额度**仅在站点允许该池公开周额度时提供。关闭后，公开页仍显示号池状态，公开接口不再返回周额度百分比、套餐分组或账号数。管理端仍能查看额度。排名、用量和其他公开选项各自独立。
- **Codex 额外重置预告**需要站点允许查询 TiboSay。预告同时影响本池的管理页和已开放的用量页。

**所有在任管理员**都能在自己管理且已启用的池内新增供应商 Key、添加上游账号、刷新账号额度。三项无需勾选，不能单独收回，仍受站点功能和本池配置限制。新增 Key 时可以建组或向已有组追加，能看到掩码尾号和模型信息。刷新可能触发已设置的额度保护。手动重置额度仍需另外授权。

**升级前请核对名单。** 旧版只读或曾取消这三项的池管理员也会获得上述能力。如不应拥有这些操作，请先移除对应的管理分配或撤权。旧版无操作权限的账号不会因此获得成员编辑、获取模型、短测或发放 Key 等权限。

**三个预设还提供的基础功能**包括查看本池状态、成员及掩码 Key，查看成员和每把 Key 的用量、费用，编辑本池成员的姓名和简称，获取模型列表，手填或选用已保存的凭据测试。掩码只用于区分 Key，无法用来调用接口。模型列表不生成内容，短测确认后会发送一次请求，可能收费。

**跨池共享成员**只能由总管理员改名。修改姓名或简称会同步到该成员关联的所有池，包括停用池。是否公开简称由各池分别决定。仅姓名相同、身份不同的成员只在列表里合并显示，互不影响。

独立模式下，原 Key 在成员关系到期后重新出现，若该成员仍在其他池，总管理员须填写原姓名和简称。姓名要完全一致，简称忽略大小写并保留原写法。核对后只恢复当前池的关联。池管理员重新打开「成员与密钥」可刷新编辑权限。

**16 项可调权限**按下表逐级增加。每个单列动作均可独立调整。

| 工作 | 日常管理员 · 1 项 | 高级管理员 · 另加 8 项 | 号池负责人 · 再加 7 项 |
| --- | --- | --- | --- |
| [供应商 Key](MANAGED.md#上游密钥) | — | 更换 | 查看明文、删除、修改下游可用模型 |
| [上游账号](MANAGED.md#登录上游账号) | — | 修改备注和优先级 | 启停账号、删除账号 |
| [Fast 转发](MAINTENANCE.md#允许-fast) | — | — | 管理 Fast |
| 账号额度 | — | 手动重置、设置 Credit 保护 | — |
| 成员与密钥 | 发放下游 Key | 撤销下游 Key、移除无 Key 成员 | 查看下游 Key 明文 |
| 预算与并发 | — | 管理 Key 预算与并发、设置发放模板 | — |

**高级管理员**预设共 9 项可调权限。升级保留每个人原来的可调权限和例外。要套用新版预设，重新点选角色即可。只想增减个别权限时，直接勾选或取消对应行。**管理 Fast** 影响池内所有用户，仅号池负责人预设默认包含此项。

<details>
<summary>哪些操作需要组合权限？</summary>

- 新建供应商可以选择初始模型。向现有组添加或更换 Key 不改变已有的下游可用模型，单独更换也看不到原值。需要原生处理的特殊配置由总管理员在 CPA 官方面板中管理。
- 「上游设置」中的「账号自动启停」使用 Credit 保护权限。立即恢复被自动暂停的账号还要有启停账号权限。受保护的账号不能直接删除。手动重置可能消耗一次机会，成功后也不会直接启用账号。
- 同时能发放和撤销才可轮换。独立版导入的 Key 若只有系统占位名，先在「成员与密钥」补全姓名，才会显示轮换按钮。独立版已填写的姓名不能改成“未命名”。原本使用此姓名的资料保留。轮换验证新 Key 后立即撤销旧 Key，旧连接可能继续。新 Key 的本期用量独立计算，历史账不变。
- 近 24 或 72 小时的费用按账本时间统计。查看预算上限、本期已用、剩余和并发限制都需要「管理 Key 预算与并发」。模板权限只管后续发放。
- 进入「成员与密钥」→「批量限制」，在一个池内选择最多 50 把 Key。金额和并发按每把 Key 分别设置。「保持不变」保留各自原值，「解除限制」才取消该项。首次设置预算需选周期。列表会列出筛选外仍选中的数量、逐把差异和跳过原因。
- 确认后逐项保存，每把先改并发，再改预算。遇到冲突或结果不明即停止，已确认的修改保留。在待处理操作里核对原请求编号，未提交的部分重新预览。 如果仅调整金额，保留原周期可延续当前已用量。换周期或解除后再开会开始新周期，历史账单保留。关掉标签页不会撤销已完成的变更。原会话可找回待核对的编号，跨会话或服务重启后请先核对当前设置及操作记录。

</details>

托管站点的池管理员只用 Deck。即使勾选全部操作，也不能进入 CPA、Billing 或 Keeper 原面板，不能改全站配置、分配管理员、查看原始日志或运行整池诊断。独立模式的外部面板另有登录规则，须在相应入口限制访问。两种模式共用预设，具体能力取决于[独立模式配置](CONFIGURATION.md#号池)或[托管功能](MANAGED.md)。

**批量授权按人修改，不改变分池。** 例如搜 Spruce 后选中一位兼管 Ocean 的人，保存的权限会同时用于两个池。

1. **选人**。按姓名、邮箱、号池或已有权限筛选。「全选在用」只选当前结果中有启用池的人。换筛选不会清空选择，点「查看已选」核对后点「下一步」。
2. **设置权限**。只改几项就选「按项调整」。每行先列出已选人员中有几人获准，默认「不变」，点「允许」添加权限，点「收回」移除权限。需要恢复整套预设时才选「替换整套权限」，这会替换个人调整并启用该角色的基础功能。
3. **核对变更**。逐人核对增加、收回的权限和跳过人数，再点「确认保存」。名单或池有变化就重新读取。结果不明时先核对现状，勿重复提交。

取消所有可调权限仍会保留基础功能。需要停止管理时选「撤销权限」。

### 新池管理员首次登录

1. 打开收到的团队门户地址。已经有通行密钥可以直接登录。否则，用本人获准的邮箱收取验证码进入门户。
2. 还没有验证器时，打开右上角 **Account**，找到 **MFA Devices → Add an MFA device**，用验证器应用扫码，输入六位动态码确认。不要分享二维码或动态码。
3. 点击 **CPA Deck**。用通行密钥，或按提示依次输入邮件验证码和验证器动态码。日常访问只需打开管理域首页，例如 `https://deck.example.com/`。
4. 只有一个可用池时自动进入工作区，多个池时先「选择号池」。在「使用指南」核对本池可用操作。管理本人的验证器或通行密钥时，点左下角「登录安全」，在团队门户右上角选择 **Account → Account**。手机先展开菜单。

**常见登录问题**

- **没有 CPA Deck 卡片**　请总管理员核对门户展示设置与访问组。
- **旧书签返回 404**　删除旧书签，只收藏管理域首页 `/`。独立版升级或托管站点切换管理网关后，旧页面不再提供，也不会跳转。
- **「登录安全」返回 403**　从管理域首页重新登录，再点菜单。不要复制登录回调地址或给「登录安全」附加参数。
- **登录后仍无可用池**　请总管理员核对获准邮箱、Deck 分池和池的启用状态。原生面板只供总管理员使用。

验收时，假设只分配了 Spruce，账号应看不到 Ocean 和全站管理选项。管理全部现有池也不会获得新增池、分配权限或整机维护的权限。用测试管理员核对已授权和未授权操作，收回权限后检查原页面与新会话。

在「使用指南」核对本池的模型地址，点「复制接入说明」。说明里不含 Key。把使用者自己的 Key 单独交付。若允许分享用量，另发本池的「用量查询」链接。

**发放第一把 Key**

1. 在「成员与密钥」选择一个号池。需要默认限制时，由有权者打开「发放模板」填写金额、周期或并发。初始均不限，现有 Key 不变。每把 Key 单独计算。
2. 点「新建 CPA Key」。若正在查看全部号池，先选目标池。优先选已有成员。新成员的姓名、公开简称都要全站唯一，同名请加标识。总管理员可把同一个人分配到不同池，各池分开统计。
3. 默认沿用本池模板。有单把限制权限时，可展开「本次限制」修改或选择不限。确认后等 Deck 核验完毕，私下交付新 Key 和对应地址。再次查看完整 Key 需单独授权。若显示「待核实」，按原操作号核对，勿重新生成。
4. 撤销最后一把个人 Key 后，成员在本池折叠保留 30 天。在此期间可搜索或展开后重新发放。确认持续没有有效 Key 满 30 天后，在下一次有效核对时移除。手动移除也只影响本池。历史用量按原窗口和公开设置保留。

如提示本池有待核实操作，先由总管理员核对原操作号和实际配置。确认处理完毕后，在「成员与密钥」重新读取该池。刷新只查询现状，不会重发请求或解除写入保护。

**撤权和删除是两件事。**

1. 在 Deck 对该人点「撤销权限」，核对原页面的下一次管理请求已被拒绝。要停止模型调用，还须单独撤销相应的客户端 Key。
2. 如果该人不再需要登录，请 Cloudflare 管理员在上述规则组的 **Include → Emails** 移除他的邮箱。保留规则组和其他邮箱。需要立即退出时，在 **Team & Resources → Users** 核准用户，再选 **Action → Revoke**。这会结束[此人在该账号下所有 Access 应用的会话](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/#revoke-user-sessions)，操作前先核对影响范围。
3. 托管模式可保留「已撤销」记录以便重新授权，也可由总管理员点「删除」并确认。删除只清理这条 Deck 管理员记录。以后要重新添加。成员、Key、用量和 Cloudflare 授权保持原样。独立模式撤权时已移除名单记录。

## 5. 测试客户端

在「使用指南 → 交给使用者」复制当前池接入说明。提供可用模型 ID，用安全渠道另发本人 Key。不要附带管理登录信息、原生面板或 OAuth 回调地址。缺少已验证的外部地址时，请先向总管理员确认。

| 客户端设置 | 填写示例 |
| --- | --- |
| 服务类型 | OpenAI 兼容 |
| Base URL | `https://api.example.com/api/demo/v1` |
| API Key | 单独收到的个人 Key |
| 模型 | 此池返回的准确模型 ID |

可先只查询模型列表，不生成回答。把下面的地址替换为管理员提供的地址，用 Bash 运行。按提示隐藏输入 Key，避免写入命令历史。

```bash
base='https://api.example.com/api/demo/v1'
read -r -s -p 'Personal API key: ' client_key
printf '\n'
printf 'Authorization: Bearer %s\n' "$client_key" | curl --fail --silent --show-error --header @- "$base/models"
unset client_key
```

预期得到 JSON 模型列表。如果跳到登录页，先核对是否误用了管理域名或错误的网关路由。列表为空时核对上游账号。请求被拒时依次核对号池、Key、预算和价格保护，保留保护措施。真实生成可能收费，经授权发起后可在已接入的 Billing 账本中核对。

## 6. 按需开放用量外页

私密小组可以跳过。公开时使用**独立的用量域名**并明确指定号池。打开对应池的「用量查询」，在未登录窗口核对 `https://usage.example.com/demo/` 这类地址及实际可见数据。访客只需这条链接。管理页「用量统计」、接口路径和模型客户端 Base URL 各有用途，不要混用。

即使只发布总量，也可能暴露使用规律。开启排名后，一个人也可能上榜。开启公开简称后，窗口内的历史用量也可能显示原简称。

- **独立模式**配置 `site.public_host`，仅给需要公开的池设置 `public_slug` 和 `public_name`。核对[模型白名单、额度与排名配置](CONFIGURATION.md)和[可选的隧道路由](../deploy/tunnel.example.yml)。
- **托管模式**配置 `site.public_host`，在 `[public]` 的 `pools` 中列出内部池 ID。若未来的池应保持私有，请避免 `all_pools`。模型、周额度、排名和别名按需开放，先核对[公开范围](MANAGED.md#公开数据)，使用目标外页域名导出页面并安装审阅过的网关配置。

公开页仍可凭地址查看。独立模式公开域和托管模式新公开网关上的 `/robots.txt` 请求爬虫不要抓取整个站点，HTTPS 页面也发送禁止收录的响应头。遵守禁抓规则的爬虫可能读不到页面上的禁索引要求。[禁抓不能保证网址从搜索结果消失](https://developers.google.com/search/docs/crawling-indexing/robots/intro)，需要保密时应关闭公开。旧托管站点请另查[网关升级步骤](MANAGED.md#公开站的抓取规则)。

<img src="images/usage-mobile.png" width="300" alt="演示站点选择开放周额度和匿名编号排名后的公开页">

上图为旧版演示。从 0.14.0 起，页脚显示 [Deck 时区](CONFIGURATION.md#deck-时区)，各地访客看到的时间一致。当前页面在号池状态上方显示有效的额外重置预告。即使关闭精确周额度，访客仍能看到号池是否在线或 Codex 额度是否受限。

| 在新会话中测试 | 预期 |
| --- | --- |
| 匿名打开管理页面或 API | 要求登录或拒绝，不返回管理数据 |
| 通过 Access 但未获 Deck 授权 | 无管理数据和操作权限 |
| 池管理员直接访问另一个未授权池 | 无该池数据，不能操作 |
| 访问 `https://usage.example.com/demo/` | 只出现本池允许公开的字段，管理员登录前后范围相同 |
| 从外页域名访问管理入口或未公开池 | 无内部页面或私有池数据 |

出错时私下核对域名、路由、邮箱、AUD 和池授权。[升级与恢复](UPGRADE.md)时保留原总管理员和状态。
