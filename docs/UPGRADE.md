# 升级、回滚与接管已有部署

配置[每日维护](DAILY.md)前，先核实原定时器与回退条件。升级不会自行接管已有任务。回退前先关闭新策略，等任务结束，恢复上一版配置与对应适配器，保留当前数据、任务库和恢复点。

[English](UPGRADE_EN.md) · [中文首页](../README.md)

## 先确定升级对象

| 当前环境 | 选择 |
| --- | --- |
| 第一次使用 Deck，已有 CPA | [初次安装](INSTALL.md)。先接只读接口，再核对原始 Key、账本和预算 |
| 已安装独立 Deck | 按下方步骤先安装到新版本目录，再切换服务 |
| 已有托管环境，需要统一前后端 | 先做 [托管预检和回退准备](MANAGED.md#升级与回滚)，保留现有服务名与状态路径 |
| 已有兼容的管理后端，只更新页面 | 使用 [共享资源导出](COMPATIBILITY.md#导出共享页面)。不要运行独立服务安装脚本 |

独立模式可以从 **0.1.0、0.2.0、0.3.0、0.3.1、0.4.0、0.5.0 或 0.6.0 直接升级至 0.6.1**。配置兼容，状态库格式仍为 **1**，前端接口协议为 **2.0.0-portal**。版本号独立变化。升级工具拒绝未知的数据库格式，不自动重建、降级或覆盖数据。后续若需变更格式，必须先按该版本的迁移说明处理，不能直接复用下方的同格式切换流程。

本页以下步骤均适用于独立模式。升级到 0.6.1 不会启动托管服务或赋予主机权限。保留原版本目录，使用原配置可按下方同格式流程切回。独立模式和托管模式各有自己的状态文件，不自动转换授权、成员或账本。

## 更新到 0.6.1

已在 **0.6.0** 绑定更新服务的总管理员可打开 **更新与维护 → CPA Deck → 检查**，确认显示 0.6.1 后选择升级。只需手动更新就保持「仅手动」。标准安装无需提供外部脚本。自定义目录用户先按[更新服务指南](UPDATES.md)核对现用切换程序，安装此次更新的是原版本的更新器。若更新服务未绑定，可继续使用本页或托管指南中的离线流程。

这次更新保留数据库格式、依赖锁和 17 个页面文件名。升级前备份配置与状态，记录更新方式和下次执行时间。升级后核对运行版本、管理页和权限，确认原定时器没有重复启用。需要回退时成套恢复旧程序与页面，保留后续有效数据和操作记录。

从 0.5.0 升级时仍使用下方安装流程。托管主机按[成套切换说明](MANAGED.md)更新 wheel 与 17 个导出资源。保留适配器、原时区、秒级定时器、授权和任务记录。更新不会运行首装引导、安装新定时器、开启自动更新或将本地清单改成联网来源。

**总管理页现在按组件一次确认全部启用池。** 各池的现有备份授权继续生效。部分池此前启用自动升级时，整批自动切换会被阻止。请在「更新与维护」检查涉及的池，再统一确认或停用。新的池必须单独完成这次复核。

首次接入[可选更新服务](UPDATES.md)后，可在页面上检查和安装后续兼容版本。回退至 0.5.0 前，请按该指南停用更新器，保留时钟和策略记录。若启用按池维护，请恢复与旧版相符的服务与调度绑定，重新核对下次触发时间。

首次确认消费重置时，Deck 在现有 SQLite 库增加 `deck_resets` 防重表。首次提交维护任务会创建 `paths.jobs/maintenance.sqlite3`。两份数据库都要一致性备份，保留适配器及其校验过的恢复点。回退前等任务完成，恢复旧配置，使用旧版本原始文件、[核验摘要](OFFLINE.md)和对应页面。保留最新操作记录，切勿回写旧库覆盖新账或重放未确认的操作。

## 从 0.2.0 更新到双语版

版本 0.6.1 兼容原有配置和依赖锁，更新 17 件页面资源中的管理页。启用 `lifecycle` 的托管主机需确认 `/usr/bin/python3` 为 3.11 或更新版本，并执行[托管预检](MANAGED.md)。无需新建池、重置授权或修改网关。独立模式随 wheel 更新页面。托管模式同时更新 wheel 和同版导出的两套目录，回滚时也要一起切回。不要直接部署源码里的 `web/` 目录，导出工具会组装翻译和缓存标识。

先确认原语言下的账号权限和公开范围，再打开 `/ops/pools/?lang=en` 检查英文入口。在已公开的池切换 24 / 72 小时、模型和中英文。复核未授权池仍不可见，原生入口仍按各池的规则鉴权。语言首选项仅保存在浏览器当前站点，可用 `?lang=zh` 恢复中文。

## 已有 CPA 如何接入

- 保持 CPA 的地址、端口、原生 Key 和各插件的原始数据。Deck 不导入管理登录密码、浏览器会话或上游账号。原管理后台中的成员姓名、授权和操作历史不会自动导入。管理员需在 Access 和 Deck 中重新核对授权。
- 已有 Key 首次以散列短标识显示，可以在成员页逐一补充资料。新建 Key 可选择已有成员。同名不自动合并，不从 Key 内容猜测用户身份。
- 如现有单 Key 预算使用 `ops-key-<历史命名空间>-<scope>`，将 `billing_namespace` 填为原值，例如 `"8317"`。不要用启动时的猜测值替代。先在只读模式核对预算、周期和已用量。只修改同一周期的金额会保留原窗口 ID 与已有周期锚点。变更周期或解除再绑定前，核对插件的重置行为。
- 外部或共享计划不允许从 Deck 修改预算。独立并发仍可按 Key 管理。不要开启两个同时写入同一配置的管理实例。切换前先停止原写入端并确认没有待核实操作。

## 每次升级前

1. 阅读新版本的更新记录与兼容说明。记录当前版本、当前软链接、依赖和站点配置。确认 Access 登录可用、源站拒绝未认证请求。
2. 选择一个维护窗口，暂停写入，先核对待处理操作。自行备份 CPA、Billing、Keeper 的配置与数据。Deck 的备份只覆盖自身。
3. 准备一份独立于新版本的升级前备份。下方命令生成受限目录，不覆盖已有备份。请在受信任终端执行，妥善保护含有凭据的配置。

```bash
ROOT=/opt/cpa-deck
OLD=$(sudo -u cpa-deck "$ROOT/current/bin/cpa-deck" --version)
printf 'Current release %s\n' "$OLD"
sudo readlink -e "$ROOT/current"
sudo -u cpa-deck "$ROOT/current/bin/cpa-deck" verify
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
SAVE="/var/backups/cpa-deck/before-$STAMP"
sudo mkdir -m 0700 "$SAVE"
sudo cp -a /etc/cpa-deck "$SAVE/config"
sudo -u cpa-deck "$ROOT/current/bin/cpa-deck" backup \
  --output "/var/lib/cpa-deck/before-$STAMP.sqlite3"
sudo install -m 0600 "/var/lib/cpa-deck/before-$STAMP.sqlite3" "$SAVE/deck.sqlite3"
```

请检查每步的返回值。`backup` 使用 SQLite 在线备份并做完整性检查。记下备份路径，按本地保留策略管理两处副本。若有 systemd drop-in、独立凭据路径或外部入口，也要分别备份。

## 同格式升级

在新目录中下载同一发行版的源包、wheel 和 SHA256SUMS。以下命令让你输入发行版的三段数字版本，不带 v。只在上一条命令成功后继续。

```bash
read -r -p "Release version (X.Y.Z): " NEW
sha256sum --check SHA256SUMS
tar -xzf "cpa-deck-$NEW.tar.gz"
cd "cpa-deck-$NEW"
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-linux.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel "../cpa_deck-$NEW-py3-none-any.whl" &&
sudo bash deploy/stage.sh "../cpa_deck-$NEW-py3-none-any.whl" wheelhouse
sudo -u cpa-deck "/opt/cpa-deck/releases/$NEW/bin/cpa-deck" check
sudo bash deploy/activate.sh "$NEW"
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

**不要再执行 init。** `stage.sh` 不动当前版本或覆盖配置。`activate.sh` 使用互斥锁，比较受管单元，检查状态，停止旧服务并在 `/var/backups/cpa-deck/` 下留存本次配置、旧版本路径和状态库。切换软链接与单元后检查 systemd 和匿名拒绝响应。任一检查失败时尝试恢复原版本，请以实际的退出状态、软链接和 `verify` 结果为准。

最后用真实的已授权浏览器检查管理首页、切池、成员资料、预算、用量、权限和公开脱敏。先只读核对，确需验证写入时使用隔离测试池。记录新版本、发布提交、文件 SHA-256、验收结果与旧版本号，再恢复写入。

## 正常回滚

保留原配置格式、状态库和旧版本目录，使用上文记录的 `OLD`。请先确认旧程序能读取当前配置和数据。如果终端已更换，重新为 `OLD` 设置此前记录的版本号。

```bash
sudo -u cpa-deck "/opt/cpa-deck/releases/$OLD/bin/cpa-deck" check
sudo bash deploy/activate.sh "$OLD"
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

正常回退只切版本，保留之后有效的授权与成员变更。回滚 Deck 不会撤销已经在 CPA 或 Billing 生效的操作。不要为回滚程序直接还原旧数据库，旧授权可能重新生效。

## 失败时如何处理

- **依赖安装中断**　确认没有安装进程后，用相同版本重新运行 `stage.sh`。带 `.incomplete` 的未启用目录会保留为隐藏目录，完整版本拒绝覆盖。已成功安装的版本可直接进入 `check` 和激活。
- **首次启动失败**　激活器会尝试停止新服务，仅撤下本次创建且仍匹配的链接和单元。配置、状态和版本目录保留。检查日志和端口后重试激活，不重复初始化。
- **已安装版本启动失败**　核对提示中备份目录的 `previous`、当前 `readlink`、`systemctl status` 和旧版 `verify`。如有不一致或系统在切换时突然中断，暂停外部入口与写入。先核对路径、版本及单元内容，保留当前状态副本，确认文件归属后再恢复旧版。不要自动删除不明软链接、单元或状态库。
- **数据库损坏或不兼容**　先停服务、保全当前状态及关联 WAL 文件。对备份副本运行 SQLite `PRAGMA integrity_check`，确认版本与时间，比较备份之后的授权变更和上游实际状态。仅在明确可接受数据回退时，向空的专用目录恢复匹配的配置与状态，保持目录 `0700`、状态库 `0600` 及正确属主。复核已撤销用户和未决操作，再开放域名。
- **本地改过单元**　脚本会拒绝覆盖有差异的受管单元。先保存改动，迁移为 systemd drop-in 并核对服务权限。不要把服务用户改成 root。

## 未决操作

如果 CPA 接受了写入，但 Deck 没能拿到准确的回读结果，该池的后续原生变更会暂停。请先核对操作记录中的编号、时间和 Key 短标识。

1. 在原生管理面板核对实际 Key 集合。再确认 Billing 同步、原预算绑定和并发值。同步失败时使用原生工具按准确的现有集合核对，严禁用空集合清空记录。
2. 如果创建已成功但密钥回包丢失，Deck 无法再次展示原明文。按自己的密钥撤销流程核对并处置孤立 Key。不得把未知 Key 直接当作无效项删除。
3. 确认无其他写入、结果已处理后，在受控主机上执行下列命令。输入操作记录里的完整请求编号，去掉短横线。此命令仅将日志标记为已核实，不会重放、撤销、修复原生操作或找回密钥。

```bash
read -r -p "Reviewed request ID: " REQUEST
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck resolve --reviewed "$REQUEST"
```

最后刷新管理页面并重新核对权限与上游状态。
