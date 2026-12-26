# 从域名接入到发出第一把 Key

[中文首页](../README.zh-CN.md) · [English](ACCESS_EN.md) · [首次安装](GUIDE.md) · [已有 Deck](UPGRADE.md)

**第一次部署的总管理员**从第 1 步开始。**受邀的池管理员**可直接看[第 4 步](#4-分配和验收池权限)。**已经拿到 Key 的成员**从[第 5 步](#5-测试客户端)开始。以下域名、身份和配图都是示例。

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
| `deck.example.com` | 总管理员进 `/ops/`，池管理员进 `/ops/pools/` | **整个域名**都要登录，包含管理 API、静态资源和原生面板。Deck 再核对权限。 |
| `api.example.com` | 模型客户端 | 使用本池的个人 Key，网关不提供管理入口。已有可用地址可以保留。 |
| `usage.example.com` | 按需开放给访客 | 只有选中的公开用量页和对应数据，无需管理员登录。 |

准备自己控制的域名。新接入 Cloudflare 时，按[官方说明启用 DNS](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/)，切换前核对现有记录，保留在用客户端的解析。先打通管理内页。安装向导不会替你修改 DNS 或开通公网模型网关。

## 2. 用 Cloudflare Access 保护整个管理域名

1. 选定一位负责人，使用其本人已验证的邮箱。在 **Zero Trust → Access controls → Applications** 中[创建自托管应用](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)。选择 **Self-hosted and private**，添加 `deck.example.com`，**路径留空**。核对有没有其他规则覆盖子路径。
2. 新增 **Allow** 策略，先只允许该邮箱。建议身份提供方启用多因素验证。不要使用 Everyone、Bypass 或共享邮箱。先保存策略，再开放入口。
3. 核对 Zero Trust 的团队域和此应用的 [AUD](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。例如团队域是 `my-team.cloudflareaccess.com`，向导只填 `my-team`。AUD 用于识别这个 Access 应用。连接器令牌和签名材料不要填进向导或放进截图。
4. 在 **Networking → Tunnels** 选取或[创建隧道](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)，连接器运行在这台 Linux 主机。进入 **Routes → Add route → Published application** 添加管理域名路由。仅在向导期间指向 `http://127.0.0.1:18742`。[回源 Host](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) 应为 `deck.example.com`。保留原请求的 HTTPS 标记和 Access JWT，回源端口只限本机。
5. 在没有登录状态的浏览器打开 `https://deck.example.com/ops/setup/?lang=zh`。应先出现 Access 验证。向导还没启动时，通过验证后可能提示源站不可用。若匿名访问能直接打开向导，先撤下路由并修正 Access。

Deck 核验签名、签发方、目标应用和时间条件，仅转发邮箱头无法获得权限。安装时在终端指定的邮箱对应**唯一总管理员**，抢先访问页面不会获得总管理权限。

## 3. 安装并切换正式入口

在服务器按[启动步骤](GUIDE.md#1-建立可信入口)操作，填入上一步准备的管理域名、团队短名、AUD 和总管理员邮箱。浏览器使用同一身份登录，保留终端以便私下输入凭据。

![向导让用户选择已有 CPA 或新主机](images/setup.png)

| 安装路径 | 向导中怎么选 | 安装后将临时管理路由改到 |
| --- | --- | --- |
| 本机已有 CPA v8 | 取消勾选未安装的插件，先按默认只读接入。可选步骤支持时可输入 `SKIP` 跳过。 | `http://127.0.0.1:8740` |
| 新 Linux x86-64 主机 | 要添加账号和发 Key，勾选「成员、Key 与预算」和「添加账号与修改官方面板配置」。需要分权时再开管理员分配。自动任务独立选择。 | `http://127.0.0.1:18743` |

安装成功后，**编辑原管理路由**并保留 Access 和 Host 设置。后端端口 `18741` 保持私有。自行搭建的入口以[托管指南](MANAGED.md)中实际配置为准，不要让两个服务监听同一端口。

打开 `https://deck.example.com/ops/?lang=zh#guide`，确认角色为「总管理员」、当前池正确、快捷入口符合预期。换未登录窗口再次检查身份验证，原向导地址不应再提供安装功能。

![示例托管站点中总管理员的使用指南](images/quick-start.png)

**准备上游账号。** 已有可用上游可跳过。空池启用 Codex 登录后，打开「号池概览 → 添加第一个 Codex 账号」，核对池名，在上游完成授权。将完整的本机回调地址仅粘回原对话框，等 CPA 确认。不要转发回调地址。其他上游在 CPA 官方管理页配置。

回调页打不开时仍可复制地址栏内容。提示缺少参数或来自另一次登录时，请在原窗口粘贴本次的完整地址。若已提交但结果未确认，先在 CPA 核对账号，切勿重复提交或分享链接。

**准备模型地址。** 已有网关请先验证外部 HTTPS 地址，再按池配置 [`api_url`](CONFIGURATION.md)。新托管站点先准备 API 域名的 DNS 和 TLS，[生成并审阅网关配置](MANAGED.md#3-配置页面和网关)，仅放行确认过的模型路径。原生管理端口保持私有。截图中显示名为 Spruce 的池使用代号 `demo`，所以模型地址以 `/api/demo/v1` 结尾。页面能显示地址后仍须实际验证连通性。

## 4. 分配和验收池权限

**总管理员**在「管理员权限 → 新增池管理员」填写登录邮箱和成员资料。本例勾选 Spruce，选择「常用」，点击「查看说明」，核对每项权限后保存。再把同一邮箱加入 Access 的允许名单。托管模式需要先启用 `administrators`。

<img src="images/pool-admin.png" width="520" alt="为一名管理员分配 Spruce 和个人操作权限">

每人一组操作权限，适用于此人获分配的所有池，包括以后追加的池。「只读」关闭全部操作，「全部」打开所有池管操作。两者都保留分池范围，站点关闭的能力仍不可用。

| 需要做什么 | 打开哪些权限 |
| --- | --- |
| 给成员发 Key | 「发放下游 Key」。查看已有 Key 明文、撤销和调整使用限制各自独立。 |
| 改成员姓名或简称 | 托管版的「编辑资料与重置统计」也允许在 Keeper 重置成员统计。独立版用「编辑成员资料」。 |
| 在 [CPA 官方管理页](MANAGED.md#上游密钥)添加供应商 | 「管理供应商 Key」可查看和修改密钥。「获取模型列表」不生成内容。「测试供应商 Key」可能收费。 |
| 接入账号 | 「添加 OAuth 账号」用于接入新账号。要修改、启停或删除已有账号，另开「管理已接入账号」。 |
| 保护 Codex Credit | 「设置账号自动启停」控制额度用尽时是否暂停。「刷新账号额度」只查询。「手动重置额度」可能消耗重置次数。 |
| 调整路由、流式响应或模型别名 | 「修改 CPA 和 Keeper 设置」也允许删除 Keeper 额度历史。主机和网关仍由站点管理。 |
| 调整使用上限或价格 | 每把 Key 的限制用「设置预算与并发上限」。「管理价格与计费记录」允许改价、重算费用和清理 Billing 事件及日志。 |

独立模式提供 OAuth、重置、发放、撤销、使用限制和成员资料六项权限。跳转到独立部署的面板后，权限由目标站点控制。

**池管理员**使用独立浏览器会话访问 `https://deck.example.com/ops/pools/?lang=zh`，选择 Spruce，找到「使用指南」。应看不到 Ocean 和全站管理选项。即使获授权管理全部现有池，也不会自动获得新增池、分配权限或整机维护的权限。分别检查一项已授权和未授权的操作。保持页面打开，撤销一项权限，确认下一次请求被拒绝。

![池管理员的指南只显示本池可用操作和交付说明](images/pool-guide.png)

**发 Key。** 在「成员与密钥」核对筛选范围。若显示「全部号池」，点击「新建 CPA Key」后先选目标池。只有一个池时会隐藏筛选框。选择或新建成员，私下保存只显示一次的 Key。按需设置预算和并发限制，交付前确认 Billing 已生效。近 24 小时账单和本周期的预算用量是两个口径。若只有查看权限，请总管理员核对[独立模式](CONFIGURATION.md)或[托管模式](MANAGED.md)配置。

**撤权。** 先在 Deck 撤销授权，再移除 Access 中相应的放行规则，按需终止 Access 会话。使用原浏览器确认下一次请求已被拒绝。如需停止客户端调用，还要单独撤销该 Key。不要把管理密钥交给普通使用者。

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

私密小组可以跳过。公开时使用**独立的用量域名**并明确指定号池。即使只发布总量，也可能暴露使用规律。

- **独立模式**配置 `site.public_host`，仅给需要公开的池设置 `public_slug` 和 `public_name`。核对[模型白名单、额度与排名配置](CONFIGURATION.md)和[可选的隧道路由](../deploy/tunnel.example.yml)。
- **托管模式**配置 `site.public_host`，在 `[public]` 的 `pools` 中列出内部池 ID。若未来的池应保持私有，请避免 `all_pools`。模型、周额度、排名和别名按需开放，先核对[汇总门槛](MANAGED.md#公开数据)，使用目标外页域名导出页面并安装审阅过的网关配置。

<img src="images/usage-mobile.png" width="300" alt="演示站点选择开放周额度和匿名编号排名后的公开页">

| 在新会话中测试 | 预期 |
| --- | --- |
| 匿名打开管理页面或 API | 要求登录或拒绝，不返回管理数据 |
| 通过 Access 但未获 Deck 授权 | 无管理数据和操作权限 |
| 池管理员直接访问另一个未授权池 | 无该池数据，不能操作 |
| 访问 `https://usage.example.com/demo/` | 只出现本池允许公开的字段，管理员登录前后范围相同 |
| 从外页域名访问管理入口或未公开池 | 无内部页面或私有池数据 |

出错时私下核对域名、路由、邮箱、AUD 和池授权。[升级与恢复](UPGRADE.md)时保留原总管理员和状态。
