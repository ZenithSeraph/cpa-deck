# CPA Deck

**一个入口，管理多套 CLIProxyAPI。** 由你自行部署，支持按号池分配管理员、管理原生 API Key、查看用量和额度。访客可以从独立域名查看你选择公开的汇总数据。

[首次安装](docs/INSTALL.md) · [配置参考](docs/CONFIGURATION.md) · [升级与回滚](docs/UPGRADE.md) · [兼容性与共享前端](docs/COMPATIBILITY.md) · [更新记录](CHANGELOG.md)

![CPA Deck 桌面管理页。切换号池、查看额度和运行摘要](docs/images/console.png)

CPA Deck 是独立的第三方项目。需要已有的 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 实例。Deck 不参与客户端请求转发，现有 API 地址和 Key 可继续使用。管理登录只支持 Cloudflare Access。

## 先在本机试用

下载源代码并解压，在项目根目录执行。需要 Python 3.11–3.14。首次安装依赖需要联网，启动后的演示只使用内置虚构数据。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

Windows PowerShell 可使用以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m cpa_deck demo
```

打开 [管理页](http://127.0.0.1:8741/ops/) 或 [公开用量页](http://127.0.0.1:8741/demo/)。试着切换号池、展开运行明细，或在用量页选择模型和时间窗口。按 Ctrl+C 退出。演示为本机只读模式，不读取部署配置，不连接 CPA。不要把演示端口接入公网。

## 可以做什么

| 功能 | 使用方式 |
| --- | --- |
| 多池管理 | 总管理员登记后端配置、启停 Deck 中的池、分配池管理员。池管理员只能进入获授权且启用的池 |
| 成员与密钥 | 编辑成员资料，为同一成员分配多把原生 Key。新 Key 仅在成功时展示一次，保留最后一把有效 Key |
| 预算和并发 | 可选接入 Key Billing。支持 24 小时、7 天、30 天美元预算和每 Key 并发。外部或共享预算保留在原系统管理 |
| 用量统计 | 从 Billing 账本读取近 24 / 72 小时请求和已记账金额，按模型筛选，提示缺价和覆盖不足 |
| 账号额度 | 可选读取 Usage Keeper 的 Codex OAuth 缓存，按套餐查看额度窗口。Pro 仅显示周额度。上游额度与本地预算分别显示 |
| 快捷入口 | 每池可独立设置 CPAMC、Billing 和 Keeper 的 HTTPS 地址，由目标面板独立认证 |
| 匿名公开页 | 独立域名、按池开启，只展示允许的汇总。模型、周额度和匿名排名分别控制，默认关闭 |
| 同一套前端 | 独立安装与已有兼容管理后端共用一套资源，可导出 17 个文件，版本与接口协议分开管理 |

**初始状态**　只读接入 CPA，Key 和 Billing 写入分别开启。默认不提供任何公开页。成员、授权和显示开关保存在 Deck 自己的 SQLite 数据库里。

## 页面预览

以下截图均来自本地演示。演示也展示兼容后端可提供的网关、上游事件和待定价摘要。独立安装按实际数据源显示，未接入的功能会隐藏或标注不可用。

| 手机管理页 | 手机公开页 |
| :---: | :---: |
| <img src="docs/images/console-mobile.png" width="320" alt="手机端切换号池并查看剩余额度"> | <img src="docs/images/usage-mobile.png" width="320" alt="手机端查看周额度与用量"> |

![公开页。时间窗口、模型筛选与匿名用量排名](docs/images/usage.png)

<details>
<summary>查看成员与密钥页面</summary>

![展开成员并查看各 Key 的用量、预算和并发](docs/images/members.png)

</details>

## 正式部署

首版提供 Linux + systemd 安装流程。Deck 以专用普通用户运行，连接同机回环地址上的现有服务。管理域名经 Cloudflare Access 保护，公开站点使用另一个域名。没有本地管理员密码、测试账号或紧急绕过开关。

1. 按 [新手安装指南](docs/INSTALL.md) 确认 CPA 版本，准备管理域名、Access 应用和发布文件。
2. 校验发行包，安装指定版本，填写 [示例配置](examples/deck.toml)，将已有管理凭据存入独立文件。
3. 用 Access 登录邮箱初始化唯一总管理员。先验证本地拒绝未认证访问，再接入域名、验证登录和池权限。
4. 逐项启用所需的写入、账本或额度功能。公开页面之前务必按 [公开字段说明](docs/CONFIGURATION.md#公开范围) 检查可见数据。

已在隔离 Debian 13 环境使用 CLIProxyAPI 8.1.31、Key Billing 1.5.6 和 Usage Keeper 2.2.3 验证基础组合。其他版本、服务适配范围及实测边界见 [兼容性说明](docs/COMPATIBILITY.md)。Deck 不附带这些程序，也不负责主机建池、服务重启或上游账号自动保护。

## 维护与参与

- [如何安全升级和回滚](docs/UPGRADE.md)　保留配置、授权和成员资料，按版本切换，失败时恢复。
- [安全边界和漏洞报告](SECURITY.md)　了解登录校验、限流、写入失败和隐私风险。
- [本地测试与贡献](CONTRIBUTING.md)　欢迎提交可复现的问题和改进建议。请使用虚构数据，移除凭据和部署信息。
- 自研代码使用 [MIT 许可证](LICENSE)。图标、依赖、项目名称与其他素材见 [第三方声明](THIRD_PARTY_NOTICES.md)。

## 支持项目

如果 CPA Deck 帮你省下了管理多个号池的时间，欢迎点一下右上角的 **Star ⭐**，也可以把它分享给有需要的人。

<details>
<summary>☕ 请我喝杯咖啡</summary>

感谢支持！可以用支付宝扫描下方二维码。赞赏完全自愿，请在支付宝内核对收款信息。

<img src="docs/images/coffee.png" width="260" alt="支付宝自愿赞赏二维码">

</details>
