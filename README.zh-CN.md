# CPA Deck

**面向 Linux 的轻量级 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 管理台，优先使用原生功能。**

[English](README.md) · [本地演示](#在-linux-上试用) · [首次安装](docs/GUIDE.md) · [域名与权限](docs/ACCESS.md) · [升级](docs/UPGRADE.md) · [下载发行版](https://github.com/ZenithSeraph/cpa-deck/releases/latest)

朋友合用时可以一人一把 Key。课题组可以按项目分池，让各组负责人管理自己的成员和用量。个人也可以把日常使用和测试分开。一个号池对应一个 CPA 实例，有自己的上游账号和客户端 Key。

![离线演示的号池概览，按套餐查看剩余额度](docs/images/console.png)

- **直接使用 CPA。** 模型请求从网关直达 CPA，Deck 通过原生接口做管理。单独重启 Deck 不会切断这条请求路径。
- **按需接入。** 已有 CPA 可先只读接入。独立模式用一个非特权服务和本地 SQLite，前端随包提供，无需用 Node.js 构建。
- **按池分权。** 全站只有一位总管理员。池管理员管理获授权的号池，普通成员拿自己的 Key 就能使用客户端，无需登录 Deck。

## 在 Linux 上试用

下载并解压[源码包](https://github.com/ZenithSeraph/cpa-deck/releases/latest)，在项目根目录使用 Python 3.11–3.14 运行以下命令。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

用同一组虚构数据体验三种视图。依赖装好后可离线查看，演示只读，跳过真实身份验证。在[使用指南](http://127.0.0.1:8741/ops/?lang=zh#guide)里可以对照同一号池的不同视图。

1. 打开[总管理员内页](http://127.0.0.1:8741/ops/?lang=zh)，展开「账号额度详情」，选择「受限」。可以看到 Demo 08 已用完 5 小时额度。
   最近 100 次请求都成功了，展开「查看运行明细」还能看到之前的异常和恢复时间。在「用量统计」选择模型，点「流式耗时」可对比首字和完成耗时。
2. 打开[池管理员的成员页](http://127.0.0.1:8741/ops/pools/demo/?lang=zh#members)，只显示一个池。[全站维护](http://127.0.0.1:8741/ops/?lang=zh#maintenance)由总管理员负责。
3. 查看[公开用量页](http://127.0.0.1:8741/demo/?lang=zh)。访客能看用量，看不到上游账号详情或管理操作。

**在远程服务器上试用？** 保持仅本机监听，在自己的电脑上运行 `ssh -N -L 127.0.0.1:8741:127.0.0.1:8741 user@server.example.com`，把末尾换成你的 SSH 登录目标。用上面的链接访问，保留 `127.0.0.1:8741`。结束时在两个终端分别按 Ctrl+C。

## 选择起点

两种正式部署都需要用 [Cloudflare Access](docs/ACCESS.md) 保护管理域名。安装向导需要 root 权限。请在 root 所有的私有目录中重新解压，与演示目录和虚拟环境分开。

| 现在的情况 | 入口 | 会发生什么 |
| --- | --- | --- |
| 本机已有 CPA v8 | [接入现有 CPA](docs/GUIDE.md#2a-已有-cpa) | Deck 以非特权用户运行。保留账号、Key 和网关，只勾选已有的插件。 |
| 全新的 Linux x86-64 主机 | [从零安装](docs/GUIDE.md#2b-新主机) | 托管模式以 root 运行，安装 CPA、原生管理页、Billing 和 Keeper。逐项确认可选写操作。 |
| 已经在用 Deck | [检查升级条件](docs/UPGRADE.md) | 沿用原总管理员和数据，切换前核对旧授权。 |

**已有 CPA 就能接入。** [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 负责预算和并发，接通它的账本后可查记账金额及近 24/72 小时用量。[Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) 提供账号额度缓存。两者都可选。

## 发出第一把 Key

1. **确定总管理员。** 先[用 Cloudflare Access 保护整个管理域名](docs/ACCESS.md)，安装时在终端指定唯一的已验证邮箱。只通过 Access 登录不会获得 Deck 权限。
2. **准备号池。** 在「号池概览」核对当前池。空池开启账号接入后可添加 Codex 账号，其他上游可在 CPA 原生管理页配置。已有可用账号可跳过。
3. **按需分配池管理员。** 在「管理员权限」勾选具体号池，把同一邮箱加入 Access 允许名单，再核对能看到的池。即使勾选了所有现有池，也不会获得全站权限。
4. **签发并配置限制。** 开启写入后使用「成员与密钥」，交付前确认预算和并发已生效。在「使用指南」复制当前池的说明，核对 Base URL 和可用模型 ID，再用私密渠道单独发送本人 Key。复制说明时不会带上 Key。
5. **核对使用效果。** 按[客户端和权限验收步骤](docs/ACCESS.md#5-测试客户端)逐项检查。公开用量页默认关闭，按需开启。

![总管理员的使用指南和当前池的客户端说明](docs/images/quick-start.png)

[池管理员视图](docs/images/pool-guide.png) · [手机端公开用量页](docs/images/usage-mobile.png) · [角色与访问路径图解](docs/ACCESS.md)

## 日常维护

备份、组件更新和参考价刷新可以分别开启。总管理员可按站点时区错开任务，查看各池结果。Deck 自身支持手动更新、每日检查和自动安装，需要适配的更新器并明确授权。

<details>
<summary>查看更新与维护界面</summary>

![组件版本、任务时间与更新方式](docs/images/maintenance.png)

更多演示画面 · [手机端概览](docs/images/console-mobile.png) · [手机端维护](docs/images/maintenance-mobile.png) · [成员与密钥（只读）](docs/images/members.png) · [桌面端公开用量](docs/images/usage.png)

</details>

| 部署 | 维护 | 验收 |
| --- | --- | --- |
| [独立模式](docs/INSTALL.md) · [配置](docs/CONFIGURATION.md) | [排程](docs/SCHEDULES.md) · [自更新](docs/UPDATES.md) | [兼容性](docs/COMPATIBILITY.md) · [安全说明](SECURITY.md) |
| [托管模式](docs/MANAGED.md) · [首个池](docs/SETUP.md) | [备份恢复](docs/DAILY.md) · [适配器](docs/MAINTENANCE.md) | [离线核对](docs/OFFLINE.md) · [版本记录](CHANGELOG.md) |

通过页眉或 `?lang=zh`、`?lang=en` 切换语言。截图使用虚构数据。使用前请确认符合上游服务的访问和使用条款。

## 致谢

CPA Deck 是独立的第三方项目。感谢 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI)、[CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center)、[Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 和 [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) 的维护者与贡献者。

[MIT 协议](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md) · [参与项目](CONTRIBUTING.md)

如果 Deck 帮到了你，欢迎在 GitHub 点亮 Star，让更多人找到它。

<details>
<summary>☕ 请我喝杯咖啡</summary>

感谢支持！可以用支付宝扫描下方二维码。赞赏完全自愿，请在支付宝内核对收款信息。

<img src="docs/images/coffee.png" width="260" alt="支付宝自愿赞赏二维码">

</details>
