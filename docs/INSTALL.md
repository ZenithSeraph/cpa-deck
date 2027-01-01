# 从零安装 CPA Deck

首次安装 Deck 可直接使用[初始引导](GUIDE.md)。选择只读接入现有 CPA，或在新主机上安装整套组件。以下保留手动安装步骤。

[English](INSTALL_EN.md) · [中文首页](../README.zh-CN.md)

**还没装 CPA？** 请先看[首池安装向导](SETUP.md)。在新主机上，总管理员可确认下载并安装完整组合。已有 CPA 时不必重新安装，也不用先装 Billing 或 Keeper。

如果只想看看界面，先用 [本机只读演示](../README.zh-CN.md#在-linux-上试用)。以下步骤在已有 CPA 的 Linux 服务器安装**独立模式**。如需由 Deck 控制主机服务，请先读 [托管模式](MANAGED.md)。先接一个池，只开读取，最后再决定是否加插件、写入和公开页。

## 1. 先核对环境

| 准备项 | 如何确认 |
| --- | --- |
| 系统 | 使用 systemd 的 Linux，Python 3.11–3.14，glibc 和可用的对应二进制依赖。实测 Debian 13 x86-64 |
| 本地 CPA | 已运行的 CLIProxyAPI v8，Deck 能通过 `127.0.0.1` 访问管理接口。确认端口、原有管理密钥及至少一把有效客户端 Key |
| 管理域名 | 由 Cloudflare 托管的独立 HTTPS 主机名，如 `deck.example.com`，所有路径都受同一个 Access 应用保护 |
| 网络 | 已有同机 Cloudflare Tunnel 或等效受控入口。服务器时钟准确，能通过 HTTPS 获取 Access 公钥 |
| 可选功能 | Billing 读写、Billing 账本和 Usage Keeper 可以分别配置。首次安装无需开通 |

没有 CPA 时先按 [CLIProxyAPI 项目说明](https://github.com/router-for-me/CLIProxyAPI) 完成独立安装。Deck 不会创建、覆盖或修复 CPA 实例。请先确认自己能正常管理 CPA，避免在不确定凭据时尝试登录。不要把 CPA 管理接口新增为公网服务。

在 Debian 上检查所需工具。以下示例在同一个 Bash 终端、私有工作目录中执行，使用有 sudo 权限的普通账户。已经具备的组件可以跳过。

```bash
python3 --version
systemctl --version
command -v runuser flock sha256sum
```

若缺少基本组件，可按本机软件源安装。某些系统只把 `runuser` 放在 `/usr/sbin`。

```bash
sudo apt-get update
sudo apt-get install python3 python3-venv ca-certificates util-linux passwd
```

## 2. 先准备 Access

1. 按 [Deck 官方推荐步骤](ACCESS.md#2-用-cloudflare-access-保护整个管理域名)创建一个邮箱规则组，先只加总管理员。App Launcher 用这一组放行。登录团队门户，在 Account 下登记验证器。
2. 创建覆盖管理域名所有路径的自托管应用，包含 `/ops-access`、静态资源和所有 API。建两条 Allow，每条都选同一个组，分别要求通行密钥、邮箱验证码加验证器动态码。只检查组的策略留在门户。检查重叠路径，避免 Bypass、Everyone 和服务令牌。
3. 记下团队域名中 `.cloudflareaccess.com` 之前的短名，以及这个应用的 64 位十六进制 **Application Audience (AUD)**。Deck 不需要 Cloudflare API Token、私钥、Cookie 或客户端密钥。
4. 保持域名到 Deck 的流量关闭，待本地验证通过后再接入。

可参考 Cloudflare 的 [应用令牌字段](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/application-token/) 和 [源站 JWT 校验](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。登录需要同时满足 Access 策略和 Deck 授权。

## 3. 校验并安装程序

从同一个 GitHub Release 下载 **三个附件** 到一个新目录。选择下面的项目发行包，不要混用页面自动生成的 Source code 压缩包。

- `cpa-deck-0.15.4.tar.gz`，包含本指南、源码、配置模板和部署工具
- `cpa_deck-0.15.4-py3-none-any.whl`，Deck 程序与所需页面
- `SHA256SUMS`，前两项的 SHA-256 清单

先核对仓库、发布者和版本，再核对哈希。与文件同源的清单用于检查一致性，不能代替发布者身份验证。

```bash
sha256sum --check SHA256SUMS
tar -xzf cpa-deck-0.15.4.tar.gz
cd cpa-deck-0.15.4
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-linux.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel ../cpa_deck-0.15.4-py3-none-any.whl &&
sudo bash deploy/stage.sh ../cpa_deck-0.15.4-py3-none-any.whl wheelhouse
```

清单应输出两项 OK。任何一项不匹配都应停止。`pip download` 只下载锁定的依赖，`stage.sh` 从本地目录离线安装。离线部署可以在相同架构、Python 版本和兼容系统上提前下载，再把整个 `wheelhouse` 和发行文件带到目标机器。每次使用空目录，避免混入旧的 pip。

`stage.sh` 创建专用用户及版本目录，首次放置配置模板。不要复用已有其他用途的同名用户、目录或服务。服务不需要 sudo 权限。成功后输出 `Staged 0.15.4`，此时没有启动服务。

## 4. 填写第一座号池

示例池 ID 是 `spruce`。先用交互命令写入这套 CPA **已经设置的管理密钥明文**，输入两次确认。不要填客户端 Key、配置中的哈希、Access Token 或 SSH 密钥。此命令只创建新文件，不会改 CPA，也不会覆盖已有凭据。

```bash
sudo python3 -I deploy/credential.py spruce.management
sudoedit /etc/cpa-deck/deck.toml
```

首次建议保留 [模板](../examples/deck.toml) 的路径与开关，只替换以下字段。

| 字段 | 应填内容 |
| --- | --- |
| `site.admin_host` | 实际管理主机名，不带协议、端口或路径 |
| `site.team` | 上一步记录的 Access 团队短名 |
| `site.audience` | 管理应用的 AUD，不能使用示例占位符 |
| `pools.name` | 管理端显示名称 |
| `pools.port` | 本机 CPA 管理接口的端口，如 `8317` |
| `pools.management_file` | 之前创建的凭据文件绝对路径 |

首次不设置 `public_host` 和 `public_*`。保留 `keys_write = false`、`billing = false`、`billing_write = false`。检查配置由 root 持有，组为 `cpa-deck`，模式 `0640`。仅在接入受旧凭据格式约束的既有服务时，参考 [兼容选项](CONFIGURATION.md#已有凭据)。

## 5. 初始化唯一总管理员

把下面的示例邮箱换成刚才获准通过 Access 登录的真实邮箱。先复核拼写，`init` 只允许空数据库执行一次。不要用 root 运行 Deck。以下命令中的路径由安装脚本创建。

```bash
DECK=/opt/cpa-deck/releases/0.15.4/bin/cpa-deck
sudo -u cpa-deck "$DECK" init --owner owner@example.com
sudo -u cpa-deck "$DECK" check
sudo -u cpa-deck "$DECK" probe
```

- `check` 验证配置、文件、数据库格式和基本完整性，不验证线上登录。
- `probe` 会使用已配置的真实上游凭据读取当前数据。它不会向模型供应商发推理请求。仅在凭据已核实时执行一次。预期 `CPA v8=True`，未配置的选项显示 `None`。若有 False，先查原因，避免反复试错触发上游限制。

## 6. 启动并验证拒绝访问

```bash
sudo bash deploy/activate.sh 0.15.4
sudo systemctl is-active cpa-deck
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

应输出 `active`、`OK verify 0.15.4`。这项检查发送一个没有登录凭据的管理请求，预期是当前版本的 **401**。端口只监听 `127.0.0.1:8740`，不要向外转发裸端口。

## 7. 接入管理域名

已有本地管理的 Tunnel 可参考 [入口示例](../deploy/tunnel.example.yml)，只把需要的主机规则合并在现有兜底规则之前。不要用示例覆盖完整配置。远程管理的 Tunnel 在控制台做等效设置。

- 管理主机指向 `http://127.0.0.1:8740`。固定源站 HTTP Host Header 为配置中的管理域名。转发 Cloudflare 签发的 `Cf-Access-Jwt-Assertion`，不要从访客自填身份头生成该字段。
- 如果之后启用公开页，使用另一个主机名和匹配的固定 Host。两域都不要设置缓存页面或 API 的规则。独立面板由各自服务保护。
- 若尚未创建 Tunnel，按 [Cloudflare Tunnel 文档](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) 建立连接，并核对 [源站参数](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/)。不要把隧道令牌写在源码目录。

用隐私窗口打开 `https://deck.example.com/`，将示例域名换成自己的。总管理员通过 Access 后应进入「全站管理」，能打开「成员与密钥」。在「管理员权限」分配号池，让新管理员用同一入口[验证登录和分池](ACCESS.md#4-分配和验收池权限)。已通过 Access 但未获 Deck 授权的人应被拒绝。

确认登录和数据正确后，再允许系统开机启动。

```bash
sudo systemctl enable cpa-deck
sudo systemctl is-enabled cpa-deck
```

到这里最小只读接入已完成。开启其他功能之前，建议先在测试池验证写入、撤销和权限隔离。后续按 [配置参考](CONFIGURATION.md) 加功能，按 [版本维护](UPGRADE.md) 更新。

## 常见问题

| 现象 | 处理方法 |
| --- | --- |
| 没有可用 wheel 或哈希不符 | 检查 Python、架构、glibc 和镜像。换到受支持环境，重新下载同版文件，不要跳过校验 |
| `check` 报路径或权限问题 | 检查 TOML 文件名、凭据模式、父目录的遍历权限、状态目录属主。使用专用账户运行 |
| `state already exists` | 已初始化，不要重跑 `init`。运行 `check`，确认正在使用原状态目录 |
| 本地 401，域名也一直 401 | 本地无令牌时 401 是预期结果。检查管理主机、Access 应用路径、团队、AUD、系统时钟和到公钥地址的 HTTPS 连通性 |
| 403 或 421 | 403 先检查 Deck 邮箱和池授权，写请求还要核对浏览器来源。421 检查固定 Host |
| 上游认证失败或限流 | 停止重试。核对真实管理凭据、Keeper 登录设置、封禁和剩余机会，按 [配置说明](CONFIGURATION.md#上游异常) 恢复 |
| 没有用量、额度或入口 | 检查是否配置账本、Keeper、独立链接及读取权限。未接入的数据不会显示为正常零值 |
| 服务无法启动 | 在本机查看 `sudo systemctl status cpa-deck` 与 `sudo journalctl -u cpa-deck -n 40 --no-pager`。不要公开原始日志。参见 [恢复说明](UPGRADE.md#失败时如何处理) |
