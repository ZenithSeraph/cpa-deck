# 每日维护与恢复点

[English](DAILY_EN.md) · [初始引导](GUIDE.md) · [手动操作与适配器](MAINTENANCE.md)

## 从管理页面开始

[维护时段与参考价](SCHEDULES.md)介绍切换截止时间、分池结果、独立刷价和调时保护。

在托管模式打开 **全站管理 → 更新与维护**。只有总管理员可以使用。每个组件的备份与自动升级可分别开启。网页按全部启用池确认，实际授权和执行结果按目标保存。池集合变化后请复核，新增池不继承授权。独立模式可使用 [Deck 自身更新](UPDATES.md)，不接管 CPA 服务。

| 目标 | 每日备份 | 自动升级 | 标准安装的恢复内容 |
| --- | --- | --- | --- |
| CPA | 全部启用池一份 | 共享程序一次 | 二进制、各池配置、账号文件、CPAMC 页面和服务单元。记录各池 Billing 结构 |
| Usage Keeper | 每个启用池 | 全池确认，逐池执行 | 本地镜像导出、Compose、环境文件和 SQLite 一致性副本 |
| Key Billing | 每个启用池 | 全池确认，逐池执行，需适配器支持安全切换 | 插件和包含已提交 WAL 数据的账本副本 |

**需要每天保护数据时，分别启用三个组件的每日备份。** 仅开启自动升级时，无新版本就不切换、不为该次检查创建新点。升级负责自身备份，不会串联第二个备份任务。版本检查失败时绝不拿旧候选切换，已开启的独立备份仍可执行。切换结果不明时停止该目标，核实前不重试。手动回退会暂停对应自动升级，防止次日重新装回。

对应组件的备份包含敏感数据，请保护目录和离线副本。未包含停用池、其他业务、主机系统、Deck 自身离线安装包、站点网关、Deck 配置和操作数据库。这些点不等于完整灾难恢复。原地更新 Deck 时保留[配置、数据库和安装材料](UPGRADE.md)，不应把旧数据库写回当前服务。组件任务无需整机快照，也不调用其他业务。

## 标准新主机

选择组件维护后，引导会安装私有版本清单 `/etc/cpa-deck/releases.json`、适配入口和三个独立定时器。先选择 IANA 时区和当地低峰时段。建议让相邻任务间隔半小时，给下载和快照留足时间。以下为初装配置示例。运行后用[调整时间](UPDATES.md)预览并保存，直接修改 TOML 不会替换已生效的 systemd 日历。

```toml
[site]
timezone = "Europe/Paris"
maintenance_times = { cpa = "03:30:00", keeper = "04:00:00", billing = "04:30:00" }
```

三个时间都用 `HH:MM:SS`，必须互不相同。定时器精度为一秒，分时模式没有随机延迟。每个目标按站点日历日认领一次。跨夏令时可能出现跳过或重复的钟点，应避开当地跳时区间。`Persistent=true` 可能在停机后补跑。任务仍互斥，抢锁失败短暂重试三次，之后单元失败，不重放组件操作。检查总管理员页、下次触发时刻和单元状态。以下命令使用 Bash。

未配置 `maintenance_times` 的部署沿用单个 `cpa-deck-daily.timer`，默认 UTC 03:30 起、最多抖动五分钟，使用不带组件参数的 `maintenance-daily`。更改时间或时区后，需要重新生成或同步原定时器，重载单元并让 Deck 读取新配置。核实实际日历和最近认领记录，避免跨日重复。

```bash
sudo systemctl list-timers 'cpa-deck-daily-*.timer'
sudo systemctl show cpa-deck-daily-{cpa,keeper,billing}.service -p ActiveState -p Result -p ExecMainStatus
```

**新装的官方通道。** 启用组件维护后，内置适配器使用 `channel: "github"`。只有显式检查或已批准的自动任务才查询最新稳定版。CPA、Billing 核对上游 Linux x86-64 归档和校验文件，Keeper 固定对应架构的镜像清单和镜像 ID。检查结果最长保留 24 小时，下载前再次比对。跨主版本、同版本替换、缺失摘要或各池候选冲突都会阻止切换。

**已有本地清单。** 升级不改变来源。未指定 `channel` 的清单仍由维护者预置候选。CPA 的 `versions` 项使用版本号、与当前链接同一目录的只读版本程序 `file` 和文件 `sha256`，文件名以当前链接名加短横线开头。Keeper 的 `sha256` 是已核验的本地镜像 ID，去掉 `sha256:` 前缀。按 `linux/amd64` 平台清单拉取时，传统引擎返回配置摘要。若使用 containerd 的引擎返回该平台清单摘要，还要将清单中的配置摘要以同样格式填入 `image_config`。只接受已核对的平台清单及其配置，不能直接使用多架构索引 ID。把对应组件的 `candidate` 指向已登记的版本号，保留当前及回退版的记录、文件与镜像。先在隔离环境核对版本和数据兼容性，再原子发布清单。无候选时只检查。自动升级只接受同一主版本、更高的正式数字版本。已具备可信上游检查器的部署可直接使用下方适配协议获取候选，无需第二个升级定时器。

新装的 Billing 清单带 `verified_switch: true`。旧清单未启用时仅提供备份。使用本地候选时，先在隔离环境验证目标插件和账本，再将 `billing.versions` 中的候选条目设为版本号对应的 `file`（固定为 `/etc/cpa-deck/billing-X.Y.Z.so`）和 `sha256`。保留各池现用及旧版本的可验证材料。切换前以账本副本探测指定版本，结构或数据不兼容就停止。切换只替换该池插件，并核对加载版本、摘要和健康。即使已启用自动升级，也必须有本次检查通过的候选。

## 容量与复用

`retention` 的建议默认值如下。5 GiB 是全部组件共享的逻辑文件预算，另留临时空间。可根据数据库、镜像、池数与期望历史调整。

```json
{"keep":3,"limit_bytes":5368709120,"free_bytes":1073741824,"reuse_seconds":21600}
```

- 每个目标通常保留三份。容量紧张时按已登记的创建顺序优先淘汰旧点，不能淘汰各目标最新点、有效回退源和在途点。受保护点可使数量超过常规保留值。只清理由 Deck 登记且清单、目标、目录内容和摘要一致的点。未知内容占预算，保留待查。链接、异常文件、损坏清单都不能作为可回收空间。
- 同一目标、池映射、用途、版本、程序身份和全部数据指纹相同，创建未满六小时，逐文件摘要与组件校验均通过，才可复用。复核不顺延原始生成时间。前后数据发生变化则停止。将 `reuse_seconds` 设为 0 可禁用。普通备份不会覆盖仍能用于回退的升级前指针。
- 在同盘临时目录完成快照、校验、同步和容量计划后再发布。切换时先记录在途引用，激活和健康检查通过后才淘汰旧点。数据库、WAL 和镜像导出要留临时空间。不能安全腾出空间时返回 `capacity`，不先删有效点为新快照让路。异常引用报 `protected` 或 `review`，先保留现场。
- 标准目录位于 `paths.backups/components`。保存 `deck-points.json` 和对应的 32 位点目录，含 `.deck-manifest.json`。目录 0700，清单包含对象、时间、版本与摘要。最新备份和可回退源分别对应 `latest` 与 `rollback`，`pending` 表示切换尚未核实。回退只切换程序或镜像。不允许用归档覆盖实时账本。缺少旧镜像、环境变化或数据库签名不一致等情况会阻止操作。请核对[回退条件](MAINTENANCE.md#如何判断能否回退)。

## 既有部署接管与撤回

1. 核对原 CPA、Keeper 与 Billing 的触发时刻、更新器、失败通知、锁、回退源和未完成任务，确认实际切换前是否依赖跨业务快照。保留原配置和恢复点。适配器只实现组件动作，禁止嵌套启动旧升级服务、整机备份或重新获取 Deck 已持有的锁。
2. 托管配置设置 `features.maintenance=true`、`features.scheduled_updates=true` 和受保护的 `paths.maintenance_adapter`。仅更新原文件中的对应项。先用虚构池验证操作、失败恢复和轮转，确认真实路径只读预检通过。原适配器未声明能力时不会显示相应开关。
3. 按上例填写站点时区与三个时刻。生成单元但暂不启动。使用实际托管配置与已验收的 Python 路径。生成目录必须不存在。单元记录解释器路径，升级时使用稳定入口或重新生成。核对时刻和告警，保留原告警接收方式，避免把明细发往浏览器。
4. **每个组件只保留一个触发源。** 等旧任务完成，停用旧触发器，确认进程退出、锁空闲且无补跑。记录首日已完成的任务。安装三组新单元，或保留原日历并将各服务入口改为 `maintenance-daily cpa`、`maintenance-daily keeper`、`maintenance-daily billing`，两种方式只选一种。不要叠加无参数的全组件任务。逐目标确认策略，首轮核对版本、健康、备份和异常。

```bash
VENV=/opt/cpa-deck/managed-current
CONFIG=/etc/cpa-deck/managed.toml
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" check
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-units /root/deck-units
sudo systemd-analyze verify /root/deck-units/cpa-deck-daily-{cpa,keeper,billing}.{service,timer}
```

以下命令仅用于已配分时、原触发器全部停用且没有同名单元的接管。新装引导已安装单元或选择保留原日历时跳过。

```bash
sudo install -m 0644 /root/deck-units/cpa-deck-daily-{cpa,keeper,billing}.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cpa-deck-daily-{cpa,keeper,billing}.timer
```

撤回时先关闭策略，再停用对应定时器。等在途服务、维护任务与写入结束，核实实际程序和数据。确认无新旧并跑才恢复原配置与唯一原触发源。原任务若仍依赖共享备份，应先核实其保护能力。不要直接删除历史、重置锁、回写旧库或重放中断任务。

### 本机所有者确认策略

日常操作优先使用网页。受信任主机的 root 可通过隔离 Python 在本机为唯一、有效的所有者登记策略。此操作单独审计，不创建网页会话。以下输入仅在 root 私有目录准备，权限 0600，不记录凭据或确认票据。

```bash
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-policy preview < request.json
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-policy apply < confirmed.json
```

- `request.json` 是不超过 64 KiB 的 JSON 对象。提供 `schema` 数字 1、`ownerMemberId`（现有所有者的成员 ID）和非空 `targets` 数组。每项仅含 `component`、`scope`、`updates` 和 `backups`。CPA 使用 `cpa` 和 `all`，`keeper` 与 `billing` 可用 `all` 展开为本次全部启用池。旧工具可继续逐个列明 slug，申请自动升级时必须包含该组件全部启用池。两个开关必须分别给出布尔值。同一目标只出现一次，未列出的目标保持原样。
- 逐项核对返回的 `targets`、`previous`、`changed`（变更目标数）和 `expires`。`confirmed.json` 使用原请求，仅添加返回的 `ticket`，120 秒内有效。新预览替代旧预览。权限、配置、池映射或策略变化时重新预览。成功返回 `ok=true`、`schema=1` 和 `changed`，退出码 0。非零退出停止并核查原因。授权本身不运行组件。
- 首次只验证备份时，在无其他触发和并发策略修改的窗口，核对该组件全部目标均为 `updates=false` 并选定 `backups=true`，再执行对应 `maintenance-daily <组件>`。这会使用当天的认领。检查单元退出码、`daily` 状态和最近成功点之后，另行确认自动升级。定时入口也会执行已授权的升级，不能作为无条件的仅备份命令。

## 适配契约

沿用[维护协议](MAINTENANCE.md)。`status` 每目标按支持情况加 `automatic: true`（Billing 还要求 snapshots）、`snapshots: true`（可独立备份），可返回 `latest` 对象，含 `version, created, verifiedAt, bytes, reused`。Unix 秒用于前两项时间，复用时保留真实创建时间。原 `point, pointVersion, backupAt` 仍须指向实际回退源，不能用仅有程序的点冒充数据保护。

在维护与价格锁内，先对全部目标执行 `status → run/check → status`，冻结目标和检查结果。需要切换的目标逐个执行 `run/upgrade → status`。已达到目标版本的池跳过切换。任何池检查失败都不使用旧候选，已批准的独立备份仍可执行。每次 run 都有新 ID，使用与已核准状态一致的 revision，完整启用池集合不变。只读 status 不联网。check 必须在本次检查成功后才提交候选，升级前重新核对制品、数据和恢复能力。失败原因新增 `capacity protected review forbidden candidate_incompatible`。切换、预期版本及健康有一项不能确认就停止。

自定义适配器可在自己的进程内调用 [recovery.Store](../cpa_deck/managed/recovery.py)。只对新的组件专用目录使用 `writer()`，由 `capture` 接收经过核实的数据指纹、创建与验证回调。程序身份和后继摘要使用 64 位小写十六进制。镜像 ID 先严格验证 `sha256:` 与完整摘要再去掉前缀。切换时传 `switching=True`，切换前 `begin`，读回成功后 `finish`。不要自动接收旧目录。旧点保留并由适配器继续保护，先验证替代恢复能力再人工决定迁移。软链接适配器可选顶层 `[recovery]`，设置独立 `directory` 和上述四项预算。每个目标需提供 `coverage` 与 `snapshot_bytes`，`fingerprint` 钩子只返回覆盖全部可变对象的名称到 SHA-256 的 JSON 映射。不得把旧指针与新目录混用。

`paths.jobs/maintenance.sqlite3` 包含维护动作表和 `daily` 策略及每日认领状态。原操作库与 `deck_resets` 防重记录仍需保留。停止网页服务不能保证独立任务结束。恢复后检查服务、锁、实际版本、最近记录和在途指针。超过 990 秒的未完成动作显示中断，不代表未执行。未确认的定时操作暂停并等待核实。不要通过删表、改日期或清点目录重试。 `daily_audit` 记录策略变更来源和时间。`daily_preview` 只保存待确认请求的摘要与时间。
