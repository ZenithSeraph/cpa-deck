# 安全说明

[English](#security)

请使用[最新正式版](https://github.com/ZenithSeraph/cpa-deck/releases/latest)，升级前核对[组件兼容性](docs/COMPATIBILITY.md)和[升级说明](docs/UPGRADE.md)。发现可疑行为时，先限制入口和写操作，保留必要的本地审计信息。

## 报告安全问题

请优先使用仓库 Security 页中的 **Report a vulnerability** 私密报告入口。如果该入口未开通，仅在公开 Issue 请求建立私下渠道，切勿公开利用细节。请附受影响版本、前提条件、最小化虚构复现和影响范围。不要附带访问令牌、密钥、真实域名、邮箱、账本、身份文件、完整日志或未脱敏截图。

## 信任边界

- 管理请求必须通过 Cloudflare Access。后端从配置的团队域名经 HTTPS 获取签名公钥，不跟随重定向。验证 RS256 签名、密钥标识、颁发方、应用受众、签发时间、有效时间、过期时间、应用令牌类型、用户标识和邮箱。公钥缓存最多 5 分钟，短时间内限制重复刷新。没有有效公钥就拒绝访问。详见 [Cloudflare 的签名验证说明](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。
- 不信任邮箱头、转发用户头、本地密码或仅有的 Cookie。所有管理页面、资源和 API 均受控。服务不向公网直接监听。入口需固定 Host、禁用共享缓存，并禁止绕开 Access 的其他入口。
- 管理权限绑定已核实邮箱。只在空站初始化时指定一位总管理员。托管模式和独立模式都只允许总管理员分配具体号池，无法在网页新增或替换总管理员。每人一组操作权限，按请求核对身份、池和操作。查看供应商密钥明文需单独授权。仅有更换权限时可以提交新值，看不到原值。密钥测试和诊断可能产生费用。撤权先撤销 Deck 授权，再处理 Access、原生面板和已签发的客户端 Key。已开始的请求与已打开的页面可能仍持有旧信息。参见[角色与入口验收](docs/ACCESS.md)和[旧站升级](docs/UPGRADE.md)。
- 按 [Deck 推荐的 Cloudflare 配置](docs/ACCESS.md#2-用-cloudflare-access-保护整个管理域名)，团队门户和管理应用共用邮箱组。撤销 Deck 权限后，如需移除组内邮箱或撤销 Access 会话，请先核对对其他应用的影响。托管模式下，总管理员可以删除已撤销的名单记录。此操作不清理历史备份，也不更改成员、Key、用量或 Cloudflare 设置。
- 写入要求同源 HTTPS、JSON 和指定请求头。限制请求体大小、检查路径和参数。UI 显隐不承担权限验证。不要把审批、管理员权限或额外服务仅放在前端判断。
- 公共域名只提供显式开启的页面与允许字段，禁止变更。公开总量、套餐、模型和匿名排行仍可能被关联推断。请按需要最小化展示，关闭后检查所有中间缓存。
- [TiboSay 预告](docs/CONFIGURATION.md#codex-额外重置预告)默认关闭。站点许可开启后，访问已开启号池的管理端或公开用量页可以触发服务端查询。对方会看到服务器出口 IP。请求不含身份、密钥、号池或用量数据。每位本池管理员都能切换本池显示，公开访客没有写权限。

## 凭据与操作

1. 将运行账号、配置、状态和源码分离。独立模式不给运行账号 sudo、容器控制套接字或主机服务控制权。Deck 需要读取管理凭据和原生 Key，进程或主机失陷时这些信息可能受影响。UI 的只读开关不能降低上游凭据本身的权限。
2. 凭据保存在独立受限文件。不要用命令行参数、环境变量、URL、Git、聊天或日志传递明文。审查管理员浏览器扩展，不要记录请求头、响应体或剪贴板内容。
3. 新生成的 CPA Key 只在成功回包中显示。独立模式的 Deck 状态库不保存明文 Key。CPA 自身配置、托管模式的凭据目录和备份可能含有明文。管理状态会保存管理员邮箱、成员资料、派生标识和操作记录。浏览器可能为重试保留操作编号与表单信息。使用受信设备，退出后按需清理站点数据。
4. 单独保护所有备份。激活脚本的配置备份可能包含管理凭据。默认不会自动轮换、上送、删除或合并备份。自定义凭据文件位置需独立纳入备份范围。
5. 发生未知写入结果时不要盲目重放。按 [未决操作](docs/UPGRADE.md#未决操作) 核实后才能解除本池原生写入暂停。出现上游认证拒绝时先停止尝试，确认账号风险和凭据，再人工恢复。

## 托管模式

- [托管服务](docs/MANAGED.md) 以 root 运行，只适合受信任的单主机环境。即使所有写入开关关闭，进程本身仍有主机权限。保护配置、依赖、静态页面、原生面板、导入脚本、运行目录及所有祖先目录。
- 可信入口必须覆盖来路的证明头。管理入口同时验证 Access 和两个独立的入口证明。维护接口仅供本机受信程序使用，只返回有限健康信息或按版本重载池目录，不能充当管理员登录。
- 原生面板使用同一来源，页面脚本具有该来源的浏览器权限。仅部署经核验、固定版本的文件。授予原生写入或服务控制权限前，先在隔离池验证其影响。
- 禁止两个进程共享同一套运行状态。部署预检拒绝未决操作，意外重启会标记中断任务，遇到待核对的 Key 或限额时保留本池写入保护。不要通过删除记录或手工清空标记恢复写入。

首池安装仅在明确启动的临时向导中开放，使用同一套 Access 验签与本地总管理员名单。安装窗口不接受用户指定地址或命令。只在隔离新主机使用。组件维护适配器是有权限的本机程序，限制其操作对象、锁和快照范围。托管池管理员只通过 Deck 操作。密钥明文可用于调用模型，两类凭据测试均可能产生费用。只有另获「设置 Credit 保护」授权的人才能关闭所属池的账号自动启停并确认立即恢复。账号重置按次确认，结果不明时不得重试。备份需涵盖防重记录和维护任务库。

## 发布

只从审核过的标签或正式附件安装，核对 SHA-256 与依赖锁定文件。CI 仅运行测试与构建，不持有部署凭据。社区 PR、自动生成的构建产物和演示服务不能直接接入生产。源码审计和自动化测试均有覆盖边界，不能保证没有漏洞。

## Security

Use the temporary installer only on an isolated, clean host. It requires a verified Access global administrator. Keep maintenance adapters limited to CPA components. Managed pool admins work in Deck. Revealed keys allow model usage. Both credential tests can incur charges. Pool admins need a separate credit protection grant to disable automatic pausing or confirm immediate recovery in assigned pools. A banked reset spends a finite entitlement. Preserve the deduplication table and maintenance journal and do not retry an uncertain redemption.

Use the [latest stable release](https://github.com/ZenithSeraph/cpa-deck/releases/latest). Review [component compatibility](docs/COMPATIBILITY_EN.md) and the [upgrade guide](docs/UPGRADE_EN.md) first. If something looks wrong, restrict ingress and writes and preserve the minimum necessary private audit evidence.

**Report privately.** Use **Security → Report a vulnerability** on the repository if available. Otherwise open an issue asking for a private channel without disclosing exploit details. Include affected versions, prerequisites, impact and a minimal fictional reproduction. Omit real hostnames, email addresses, keys, tokens, data files, logs and identifying screenshots.

### Identity and permissions

Deck verifies the Cloudflare Access assertion using the configured team's signing keys over HTTPS. It checks the signature and key ID, issuer, audience, time bounds, token type and user identity. Forwarded email headers, a cookie alone and local passwords cannot grant access. Protect every admin route and asset, fix the origin Host header and disable shared caching. Close any direct path around Access.

Both profiles have one designated owner. Bootstrap on empty state only. The owner assigns pools and selects one set of permitted operations per person. Reading a saved provider secret requires an explicit grant. An admin with only replacement permission can submit a new key without seeing the old value. Tests and diagnostics can incur charges. The web UI cannot grant ownership or replace the owner. Revoke Deck grants first, then review Access, native panels and client keys. Open pages or in-flight requests may retain previously authorized data. Keep public statistics minimal. Even anonymous totals can reveal activity. Review the [access checks](docs/ACCESS_EN.md) and [legacy upgrade requirements](docs/UPGRADE_EN.md).

With [Deck’s recommended Cloudflare setup](docs/ACCESS_EN.md#2-protect-the-entire-admin-hostname), the team portal and Deck share an email group. After revoking access in Deck, check the impact on other applications before removing a group member or revoking Access sessions. In managed mode the owner can delete a revoked roster entry. This leaves prior backups, members, keys, usage and Cloudflare settings intact.

### Data handling

- Separate the runtime account, secrets, state, source and backups. Keep the standalone user away from sudo, container sockets and host service controls. A read-only UI cannot reduce the underlying management secret's privileges.
- Use restricted files for credentials. Avoid leaking them in URLs, shell history, logs, screenshots or clipboard capture. Audit extensions on admin devices.
- Newly issued keys appear once. Standalone state excludes plaintext keys. Upstream files and backups may contain secrets. Deck stores member and permission records. Browsers can retain request details for retries. Language selection stores a site preference and uses local translations.
- Keep backups private and include any custom credential paths. Resolve [unconfirmed operations](docs/UPGRADE_EN.md#unconfirmed-operations) against upstream state before resuming writes. Stop on authentication failures and investigate before retrying.
- [TiboSay notices](docs/CONFIGURATION_EN.md#extra-codex-reset-notices) default to off. After site opt-in, viewing an enabled pool’s admin or public usage page can trigger a server lookup. The service sees the server’s outbound IP address. Requests contain no identity, key, pool or usage data. Any admin for that pool can toggle its notices. Public visitors cannot change settings.

### Managed hosts

[Managed mode](docs/MANAGED_EN.md) runs as root, even when writes are disabled. Restrict the runtime, every parent directory, assets, dependencies and native panels. The trusted gateway must overwrite incoming proof headers. Admin requests require Access and independent proofs. Keep maintenance routes on loopback. Native scripts have same-origin privileges, so verify and pin their versions. Use a single writer. Preserve interrupted jobs and unresolved writes for review.

### Releases

Verify the source, version, digests and dependency locks. CI tests and builds without deployment credentials. Review contributions and test isolated artifacts before deployment. Audits and tests have limited coverage.
