# CPA Deck

**在 Linux 上统一管理多套 CLIProxyAPI。** 给每个号池指定管理员，让他们用自己的身份管理本池的 Key、用量和额度。总管理员统一负责更新、备份和回退。

已有 CPA 可以直接接入，保留原有 API 地址和 Key。新服务器可以跟随图形引导安装 CPA、Key Billing 和 Usage Keeper。正式管理登录需要 Cloudflare Access。

[English](README.en.md) · [首次安装](docs/INSTALL.md) · [托管模式](docs/MANAGED.md) · [配置参考](docs/CONFIGURATION.md) · [升级与回滚](docs/UPGRADE.md) · [兼容性与共享前端](docs/COMPATIBILITY.md) · [更新记录](CHANGELOG.md)

[图形引导](docs/GUIDE.md) · [更新与维护](docs/UPDATES.md) · [每日备份与回退](docs/DAILY.md) · [按账号重置与适配器协议](docs/MAINTENANCE.md)

![CPA Deck 桌面管理页。切换号池、查看额度和运行摘要](docs/images/console.png)

Deck 是 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 的第三方管理工具，客户端请求仍由 CPA 转发。服务端支持 Linux + systemd，图形安装完整组件栈需 x86-64。可用电脑或手机浏览器管理。

## 谁适合用 Deck

- **朋友一起用时**，可以给每人单独发一个 Key，按需设置预算和并发。某个 Key 丢了，单独撤销就行。
- **课题组可以按项目分池**，让各组负责人只管理自己的成员。实验结束后，按 Key 和模型核对用量。
- **个人或小团队可以把日常使用和测试分开**，在同一页看额度、维护组件、核对备份。

成员只需各自的 Key 和 API 地址。预算和并发由 [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 执行，账号额度缓存来自 [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper)。请在上游服务允许的授权范围内使用。

## 在 Linux 上试用

下载源代码并解压，在项目根目录执行。需要 Python 3.11–3.14。首次安装依赖需要联网，启动后的演示只使用内置虚构数据。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

打开 [管理页](http://127.0.0.1:8741/ops/) 或 [公开用量页](http://127.0.0.1:8741/demo/)。试着切换号池、展开运行明细，或在用量页选择模型和时间窗口。按 Ctrl+C 退出。演示为本机只读模式，不读取部署配置，不连接 CPA。不要把演示端口接入公网。

想先看维护流程，可以打开[更新与维护演示](http://127.0.0.1:8741/ops/#maintenance)，展开一个组件，试着调整时间。演示只预览范围，不保存或安装。

## 切换语言

在管理页、选池页或公开页点 **EN** 即可使用英文，点 **中文** 切回。也可以直接打开 [English demo](http://127.0.0.1:8741/ops/?lang=en)。首次访问默认中文，每个站点在浏览器中单独记住选择。公开页切换时保留当前排行、模型和时间窗口。

界面译文随程序提供。用户填写的名称、模型标识和备注保持原文，第三方面板的语言由对应服务决定。管理员切换时会重新校验登录，编辑或查看一次性密钥时请先完成当前操作。

## 可以做什么

| 功能 | 使用方式 |
| --- | --- |
| 多池管理 | 总管理员登记后端配置、启停 Deck 中的池、分配池管理员。池管理员只能进入获授权且启用的池 |
| 成员与密钥 | 编辑成员资料，为同一成员分配多把原生 Key。新 Key 仅在成功时展示一次，保留最后一把有效 Key |
| 预算和并发 | 可选接入 Key Billing。支持 24 小时、7 天、30 天美元预算和每 Key 并发。外部或共享预算保留在原系统管理 |
| 用量统计 | 从 Billing 账本读取近 24 / 72 小时请求和已记账金额，按模型筛选，提示缺价和覆盖不足 |
| 账号额度 | 可选读取 Usage Keeper 的 Codex OAuth 缓存，同池不同套餐分开统计，标明可用样本数。Pro 通用额度只看周窗口。上游额度与本地预算分别显示 |
| 快捷入口 | 独立模式按池设置 CPAMC、Billing 和 Keeper 的 HTTPS 地址。托管模式可按授权代理原生面板 |
| 匿名公开页 | 独立域名、按池开启，只展示允许的汇总。模型、周额度和匿名排名分别控制，默认关闭 |
| 托管功能 | 可选主机状态、维护操作、建池、账号自动启停和诊断，按需开启 |

## 如何选择

[初始引导](docs/GUIDE.md)支持发行包或 GitHub 的 **Download ZIP** 完整源码。请从干净的目录启动，再按是否已有 CPA 选择路线。

| 你的环境 | 建议 |
| --- | --- |
| 想先看界面 | 运行上面的本机演示，无需账号或服务器 |
| 新服务器还没装 CPA | 打开[初始引导](docs/GUIDE.md)，选择「从零安装」，确认安装 Deck、CPA、Billing、Keeper 和管理页 |
| 已有一套或多套 CPA | 在[初始引导](docs/GUIDE.md)选择「已有 CPA」，默认只读。可取消未使用的插件，也可[手动配置多池](docs/INSTALL.md) |
| 已有标准化的 Linux 多池主机，需要控制服务或按额度自动启停账号 | 阅读 [托管模式](docs/MANAGED.md)。需 root 权限，并核对目录、角色、网关和回滚条件 |

**同一个安装包，两种用法。** 独立模式只连接现有实例。托管模式可以创建和管理本机服务。首池向导下载固定版本，后续建池复用本机已验证的程序、插件和镜像。常规安装和升级不会自动拉取这些组件。

在**更新与维护**里，总管理员按组件统一管理全部启用池。每日备份、自动升级和 Billing 参考价刷新可分别启用，支持[按时区错峰和设置维护时段](docs/SCHEDULES.md)。Deck 自身可选仅手动、每日只检查或自动安装，默认不启用。

**只有 CPA 也能接入。** 「号池概览」可复制已配置的 Base URL，按授权添加 Codex 账号、使用单账号 Banked Reset。「成员与密钥」可发放原生 Key。Key Billing 提供预算和并发限制，连接同一插件的账本后可看 24/72 小时用量、费用和排行。Usage Keeper 提供账号额度缓存和分套餐汇总。

总管理员可配置所有池、分配权限和维护组件。池管理员可在本池概览开启「账号自动启停」。Codex 账号额度用尽时自动暂停，额度恢复后再启用。也可手动启停账号或确认单次重置。每项操作都由服务端按授权和功能开关检查。

## 页面预览

![总管理员在一个页面查看四项版本和任务，展开同一组件的各池状态](docs/images/maintenance.png)

[手机维护页](docs/images/maintenance-mobile.png) · [调整时区和时间](docs/UPDATES.md)

以下截图使用本地虚构数据。各池按已连接的数据源显示。受保护的待定价模型只在明细列出。

| 手机管理页 | 手机公开页 |
| :---: | :---: |
| <img src="docs/images/console-mobile.png" width="320" alt="手机端切换号池并查看剩余额度"> | <img src="docs/images/usage-mobile.png" width="320" alt="手机端查看周额度与用量"> |

![公开页。时间窗口、模型筛选与匿名用量排名](docs/images/usage.png)

<details>
<summary>查看成员与密钥页面</summary>

![展开成员并查看各 Key 的用量、预算和并发](docs/images/members.png)

</details>

## 正式部署

以下是 Linux + systemd 独立模式的安装顺序。管理域名经 Cloudflare Access 保护，公开站点使用另一个域名。没有本地管理员密码、测试账号或紧急绕过开关。

1. 按 [新手安装指南](docs/INSTALL.md) 确认 CPA 版本，准备管理域名、Access 应用和发布文件。
2. 校验发行包，安装指定版本，填写 [示例配置](examples/deck.toml)，将已有管理凭据存入独立文件。
3. 用 Access 登录邮箱初始化唯一总管理员。先验证本地拒绝未认证访问，再接入域名、验证登录和池权限。
4. 逐项启用所需的写入、账本或额度功能。公开页面之前务必按 [公开字段说明](docs/CONFIGURATION.md#公开范围) 检查可见数据。

已在隔离 Debian 13 环境使用 CLIProxyAPI 8.1.31、Key Billing 1.5.6 和 Usage Keeper 2.2.3 验证基础组合。其他版本、服务适配范围及实测边界见 [兼容性说明](docs/COMPATIBILITY.md)。

## 维护与参与

- [离线核验安装材料](docs/OFFLINE.md)　检查 Deck、锁定依赖和自选配套文件，无需启动服务。
- [如何安全升级和回滚](docs/UPGRADE.md)　保留配置、授权和成员资料，按版本切换，失败时恢复。
- [安全边界和漏洞报告](SECURITY.md)　了解登录校验、限流、写入失败和隐私风险。
- [本地测试与贡献](CONTRIBUTING.md)　欢迎提交可复现的问题和改进建议。请使用虚构数据，移除凭据和部署信息。
- 自研代码使用 [MIT 许可证](LICENSE)。图标、依赖、项目名称与其他素材见 [第三方声明](THIRD_PARTY_NOTICES.md)。

## 致谢

感谢 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI)、[CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center)、[Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 和 [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) 的作者、维护者与贡献者。Deck 优先使用 CPA 原生管理接口，并通过 Billing 与 Keeper 提供计费和用量功能。上游项目各自独立，使用和分发请遵循原项目许可。

## 支持项目

如果 CPA Deck 帮你省下了管理多个号池的时间，欢迎点一下右上角的 **Star ⭐**，也可以把它分享给有需要的人。

<details>
<summary>☕ 请我喝杯咖啡</summary>

感谢支持！可以用支付宝扫描下方二维码。赞赏完全自愿，请在支付宝内核对收款信息。

<img src="docs/images/coffee.png" width="260" alt="支付宝自愿赞赏二维码">

</details>
