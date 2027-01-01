# CPA Deck

**轻量的 Linux [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 管理台，优先使用 CPA 原生接口。**

[English](README.md) · [本地演示](#在-linux-上试用) · [安装](docs/GUIDE.md) · [域名与权限](docs/ACCESS.md) · [升级](docs/UPGRADE.md) · [下载发行版](https://github.com/ZenithSeraph/cpa-deck/releases/latest)

朋友合用一个号池，或给每个课题组单独分配一个 CPA 实例。总管理员分配号池时，可从日常管理员、高级管理员和号池负责人中选择，再按人微调或批量授权。成员用自己的 API Key，通过原网关直接调用 CPA，重启 Deck 不影响模型请求。

**0.15.2 更新** · 号池概览集中显示剩余额度和运行状况，展开「额度数据」查看缓存和调度时间。在「上游管理」中选中「优先填满」即可预览和拖动排序，确认后才会保存。**从 0.14.0 或更早版本升级前，请先阅读[池管理员权限变化说明](docs/UPGRADE.md#这次升级要做什么)**。

**从低于 0.14.0 的版本升级时，请先[核对分池](docs/UPGRADE.md)。** 在站点和池已开放相关功能时，所有在任管理员都能在所管的启用池内新增供应商 Key、添加上游账号、刷新账号额度，包括旧版只读管理员。

![演示环境的号池概览和账号额度](docs/images/console.png)

*上图为早期只读演示。新版侧栏的「全站管理」集中处理站点事务，「公开页设置」用于核对访客可见的内容。*

## 在 Linux 上试用

在[源码包](https://github.com/ZenithSeraph/cpa-deck/releases/latest)根目录使用 Python 3.11–3.14 运行。只读演示使用虚构数据，跳过身份验证，仅限本机访问。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

[全站管理](http://127.0.0.1:8741/?lang=zh) · [号池工作区](http://127.0.0.1:8741/pools/demo/?lang=zh#members) · [查看公开页](http://127.0.0.1:8741/demo/?lang=zh)

正式部署后，管理员只需收藏**管理域根地址**。总管理员进入全站管理，池管理员有一个可用池就直接进入工作区，有多个池再选择。访客只需收到「查看公开页」的分享链接。模型客户端继续用原来的 Base URL。

## 部署

| 当前环境 | 安装方式 |
| --- | --- |
| 已有 CPA v8 | 在同一主机[只读接入](docs/GUIDE.md#2a-已有-cpa)，保留账号、Key 和网关。Deck 以单个非特权服务运行，使用本地 SQLite。 |
| 新 Linux x86-64 主机 | [安装整套服务](docs/GUIDE.md#2b-新主机)，含 CPA、原生管理页、Billing 和 Keeper。托管模式下 Deck 以 root 运行。 |
| 已安装 Deck | [原地升级](docs/UPGRADE.md)，保留原总管理员和数据。 |

先按 [Deck 官方推荐方式配置 Cloudflare Access](docs/ACCESS.md#2-用-cloudflare-access-保护整个管理域名)。团队门户和 Deck 共用一个邮箱组。为 Deck 配置两条 Access 登录策略，分别允许通行密钥、邮箱验证码加验证器动态码。源站端口保持私有。首装向导需在全新目录中以 root 运行。

已有 CPA 可按需接入 [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 管理预算、并发和用量，或接入 [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) 查看账号额度。两者均可选。可为每个池设置新 Key 的默认预算和并发。用量在同一池内按成员合并，Billing 仍逐把 Key 限制。 已发放的 Key 可在[批量限制](docs/ACCESS.md#4-分配和验收池权限)中调整预算和并发，每次同池最多 50 把。

[添加账号](docs/GUIDE.md#3-检查与使用) · [按池授权与发放 Key](docs/ACCESS.md#4-分配和验收池权限) · [客户端接入](docs/ACCESS.md#5-测试客户端) · [允许 Fast](docs/MAINTENANCE.md#允许-fast) · [日常维护](docs/DAILY.md) · [版本记录](CHANGELOG.md)

## 致谢

CPA Deck 是独立的第三方项目，感谢 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 和 [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center)。截图使用虚构数据。请遵守上游服务条款。

感谢 [TiboSay](https://tibosay.com/zh) 整理 Codex 额外重置预告并提供公开 JSON 接口。

[MIT 协议](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md) · [安全说明](SECURITY.md) · [参与项目](CONTRIBUTING.md)

<details>
<summary>☕ 请我喝杯咖啡</summary>

感谢支持！可以用支付宝扫描下方二维码。赞赏完全自愿，请在支付宝内核对收款信息。

<img src="docs/images/coffee.png" width="260" alt="支付宝自愿赞赏二维码">

</details>
