# Changelog

## 0.15.5

- Use a single upstream list for each routing mode. Review clearing the existing order for round robin, enter fresh weights for weighted routing, or drag rows into fill-first order. Arrow buttons are available for touch and keyboard users.
- CPA still routes requests. Round robin and weighted routing put independently movable entries on the same tier. Disabled, protected and group-controlled entries keep their order, which may affect distribution.
- Confirm each write separately. Cancelling stops further writes and keeps confirmed changes. Upgrading Deck leaves routing, schedules, permissions and public settings unchanged.
- Use **Daily check** and **Auto-install** to control Deck updates. Turn off installation to keep notifications or turn off both for manual updates.
- Choose system, light or dark appearance from a shared menu. The updated Deck mark appears in the console, pool selector and public page.
- Reload open tabs after upgrading. From 0.14.0 or earlier, [review the access migration first](docs/UPGRADE_EN.md#steps-for-this-upgrade).

## 0.15.4

- Open **Manage upstreams** as a workspace page. Select session affinity to review duration, subagent behavior and failover together before saving to CPA. Disabling affinity retains the saved options.
- Switch pools from the phone header as a site owner. Appearance now sits beside language and refresh. The console defers rendering hidden views and continues tracking active jobs.
- Show member names and limits in public page settings only when a ranking can use them. Disabling the ranking revokes public limits. Amounts can still appear in summaries and model totals.
- Align buttons, icons, selectors and form fields on phones and desktops. Long labels wrap within their own controls. Member details pair each value with its label on narrow screens.
- Keep public ranking columns aligned when the page shows tokens without a cost share. Shorten repeated hints in the pool selector, setup and admin screens while keeping access, cost and key handling warnings.
- Reload open tabs after upgrading. Saved permissions, public settings and routing stay in place. From 0.14.0 or earlier, [review the access migration first](docs/UPGRADE_EN.md#steps-for-this-upgrade).

## 0.15.3

- Read pool status, quota and service checks in consistent rows. Longer status text wraps without moving the disclosure arrows. Request counts and time ranges stay beside the metrics when space allows.
- Scan public page settings by group. Keep privacy warnings next to the relevant controls and explain the effect on member limits when closing a page or disabling rankings.
- Reload open admin tabs after upgrading. Saved preferences, permissions and routing stay in place. From 0.14.0 or earlier, [review the access migration first](docs/UPGRADE_EN.md#steps-for-this-upgrade).

## 0.15.2

- See the pool’s estimated weekly quota and service health side by side on wide screens. Check cache coverage, plan counts and scheduling times in quota details. Account rows keep reset times next to the corresponding quota window.
- Find pool and site actions in separate sidebar groups. Improve text sizes, spacing and narrow layouts across the console and public page. Load Credit protection and Fast settings together, subject to each operator’s permissions.
- Choose **Fill first** to preview a new order with drag handles or arrow buttons. Confirm the mode separately. Deck verifies the updated configuration and upstream list before offering the first priority change. Each confirmed change takes effect immediately in CPA. Canceling leaves saved changes in place.
- Reload open admin tabs after upgrading. Existing pool assignments, public settings and routing remain in place. From 0.14.0 or earlier, [review the access migration first](docs/UPGRADE_EN.md#steps-for-this-upgrade).

## 0.15.1

- Switch pools in the sidebar. The overview focuses on the current pool, its quota and service health. Open **Manage upstreams** for accounts, provider keys, request routing and protection. The dialog opens while its contents load.
- Keep round-robin free of weight controls. Enter weights afresh before switching to weighted routing. Drag or use the move buttons in fill-first mode to set native priorities. CPA still chooses eligible upstreams and resolves ties.
- Review each native write separately. A changed credential list, stale version or uncertain read-back stops the sequence. Earlier confirmed changes stay in CPA if you stop.
- Improve narrow layouts for navigation, long account names, usage filters, member rankings and public settings. Clarify what turning off the public leaderboard hides.
- Reload any open admin tabs after upgrading. Saved 0.15.0 pool grants, public preferences and budget templates stay in place. From 0.14.0 or earlier, [review the access migration first](docs/UPGRADE_EN.md#steps-for-this-upgrade).

## 0.15.0

- **Review [access before upgrading](docs/UPGRADE_EN.md#steps-for-this-upgrade).** Existing active pool admin assignments start on the new Daily preset, including former custom, read-only, Advanced and Lead assignments. Review each pool separately. The site owner keeps site access. Revoked accounts stay revoked.
- Choose a single pool before managing members. Issue at most one CPA key per member in a pool. Keep earlier duplicates for review and stop rotation or reissue when spending and concurrency continuity cannot be verified.
- Align [budget resets](docs/CONFIGURATION_EN.md#key-budget-cycles) across keys while keeping balances separate. Templates and individual keys can have different budgets. Changing the schedule can reset current spending. Billing history stays intact.
- Use the pool's native routing settings where CPA supports them. Edit account priority, weight and session affinity with separate permissions. Check registered Billing routes and the plugin generation before sending supported requests through CPA v8.
- Choose what to share under **Public page settings**. New pages start closed. Separate switches control status, quota, plan names, counts, usage, rankings and charges. Individual budget and concurrency figures require explicit disclosure. The server removes hidden fields from public responses.
- Read a single estimated weekly quota bar weighted by supported plan capacity. Pool status reflects model service and Codex availability. The console keeps separate diagnostics for supporting services.
- Choose light, dark or system appearance. Use a single pool selector and a narrower member detail view. A background login redirect waits for you to start a new sign-in.
- Find updates, scheduled tasks and backups on separate tabs. Distinguish a verified backup from an eligible rollback. Managed sites can opt into local receipts for completed pool summary edits. Receipts default to off and never bypass installation checks.
- Before returning to 0.14.0, [protect public data and admin access](docs/UPGRADE_EN.md#steps-for-this-upgrade), review member protections and convert aligned templates. Older clients may reveal hidden details or read a different set of permissions.

## 0.14.0

- Choose whether Deck may check TiboSay for announced Codex resets during [initial setup](docs/GUIDE_EN.md) or in [site configuration](docs/CONFIGURATION_EN.md#extra-codex-reset-notices). Lookups default to off. When allowed, each pool starts with notices enabled and its admins can switch them off for both the console and the public usage page.
- Share an on-demand lookup across enabled pools in the same process. Notices expire independently of usage, never trigger a quota reset and do not change billing. The provider can see the server's outbound IP address.
- Select one [Deck time zone](docs/CONFIGURATION_EN.md#deck-time-zone) for both pages, notices and scheduled maintenance. Both setup paths offer it even with updates off. A bound maintenance schedule takes precedence.
- Set budgets, concurrency or both for up to 50 keys in one pool. Review per-key changes, keep existing cycles or explicitly choose a new period. Writes run in sequence and stop on the first conflict or unconfirmed result.
- Toggle permissions directly in the administrator editor. Use the separate help buttons for details. For batch changes, choose people, adjust permissions or replace all selected grants, then review the effect on each person.
- Give all active admins access to add provider keys, connect upstream accounts and refresh account quotas in assigned active pools where enabled. Review assignments before upgrading. Former read-only admins gain these actions too.
- Include member removal and issuance templates in the Advanced admin preset alongside per-key limits. Existing optional grants stay unchanged. Reopen permission forms after an upgrade or rollback.
- Allow a managed site owner to remove a revoked admin from Deck. Cloudflare Access and its sessions remain separate. Follow the [recommended sign-in setup](docs/ACCESS_EN.md) for the team portal, email group and second factor.
- Separate member filters from issuance controls on small screens. Clarify when adding a provider key uses a group's defaults. Keep the offline demo independent of live state.
- [Upgrade first](docs/UPGRADE_EN.md) before enabling lookups. Remove the `tibosay` setting before returning to 0.13.0 or earlier, even if it is `false`. Standalone sites must also remove the new site time zone setting. Managed sites keep their original time zone field. Keep pool preferences and current operational data.

## 0.13.0

- Bookmark the admin root. Owners enter **Site admin**. Pool admins go to their only workspace or choose from their assigned pools. Public usage links and model endpoints stay the same.
- Migrate a managed site's admin gateway independently of its API and public gateway. Preview one file at a time and [verify the migration](docs/MANAGED_EN.md#migrate-the-admin-entry) before switching. Reopen old tabs from the admin root.
- Retire old admin page URLs without redirects on standalone deployments and migrated gateways. Start at `/`. Separate the admin and public UI revisions and reuse the current pool directory when the selection has not changed.
- Expand a provider row to see just the actions you can use. Fetch models with a provider key, choose what to offer to clients and review the changes before saving. Testing a model is a separate, optional action. DeepSeek over Responses now needs an explicit model list when creating a group or changing its models.
- Keep imported placeholder names distinct from real names through inactivity and reissue. Only offer rotation for named members. Avoid repeated member lookups and cross-pool edit checks during status refreshes. Reject stale edits after a member leaves and rejoins a pool.
- Show where changes to a shared member apply. Use the same enabled profiles when choosing a member and issuing a key. Reject ambiguous member records before submission. Recheck retained profiles before saving so an older edit cannot recreate an expired membership.
- Distinguish routine backups, rollback targets and compatibility checks. Show per-pool diagnostics when the adapter provides them. Recheck the current snapshot against the original rollback point and any Billing probe before switching programs.

## 0.12.0

- Choose whether a pool forwards client service tiers in **Upstream settings**. [Allow Fast](docs/MAINTENANCE_EN.md#allow-fast) shows the configured Billing policy before confirmation. Disabling forwarding removes all service tiers, including Fast. Billing settings stay unchanged.
- Grant **Manage Fast** per person or select the pool lead preset. Upgrading retains existing permissions. Check the [rollback notes](docs/UPGRADE_EN.md) before returning to an earlier version.
- Keep unresolved key operations visible and hold changes when Deck cannot verify the records. Preserve pool boundaries when cleaning up inactive memberships and refreshing member details.
- Reduce repeated reads and sorting in operation history, large member directories and usage rankings.

## 0.11.1

- Show a single entry for matching member names across pools in **Members & keys**. Expand it to manage each pool's keys. Profiles, grants, budgets and usage stay separate.
- Recognize additional official provider configurations in both deployment modes. Review existing provider grants before upgrading. See the [upgrade guide](docs/UPGRADE_EN.md).

## 0.11.0

- Start from three pool admin presets. Adjust 18 actions per person or review changes for a batch. Existing assignments retain their previous permissions on upgrade. An owner can explicitly switch them to a new preset.
- Set default budgets and concurrency limits for future keys in each pool. New pools start without limits. Rotate a key with issue and revoke permissions. Deck checks the replacement and its policy before revoking the old key. Each key has its own usage and limits.
- Find members without active keys in a separate list for 30 days. Reuse the member when issuing a key, or remove a verified inactive membership. Distinct members need distinct names and public aliases across pools.
- Group usage by member within each pool, period and model. Include identifiable historical usage. Public rankings can now show a single member, so review public access and alias settings before updating. See the [upgrade checklist](docs/UPGRADE_EN.md).
- Enable provider tools, additional sign-in options and manual quota refresh per standalone pool. Both modes offer optional Codex quota protection under **Upstream accounts**. Explain which custom provider configurations the owner can manage in the native console.
- Simplify the sidebar, model selector, maintenance schedule and price coverage display. **Sign-in security** opens the site’s Cloudflare team portal for managing authenticators and passkeys. [Set up App Launcher](docs/ACCESS_EN.md#2-protect-the-entire-admin-hostname) before deploying.
- Ask crawlers to skip public usage hosts. Existing managed installations keep their current gateway until a [separate update](docs/MANAGED_EN.md#crawler-rules-for-the-public-site).

## 0.10.2

- Keep each managed pool's member directory local to that pool. The owner can still select members across pools when issuing keys. Deleted links and invalid profiles no longer attach old names to active keys.
- Load just the member list for the picker. Reuse a current usage snapshot or read 24-hour and 72-hour totals directly from the ledger without rebuilding rankings. A missing ledger still shows usage as unknown.
- Stop pending quota work when a pool is disabled or replaced. Recheck permissions after waiting, preserve manual pauses and show unknown reset counts when the source is invalid.
- Keep a late diagnostic result from taking over the page after you navigate away. Preserve the request ID when the result needs review.
- Reject incomplete responses and ambiguous versions. Preserve confirmed job results after a worker startup timeout and check the active release before restoring the service and its pages after an interrupted update.

## 0.10.1

- Find administrators by name or pool, then filter by the exact permission they already have. Review everyone selected for a batch, including people hidden by the current filter. A double-click on the preview no longer confirms a change.
- Search 24- and 72-hour rankings by display name and page through the results without changing totals. Keep the selection and filter when a model disappears temporarily. A public page clears its figures when the next read confirms that access has ended.
- Find members and quota accounts across the full directory while displaying up to 40 entries at a time. Returning to an expanded row rechecks expired limits without replacing an open budget form.
- Find an exact model ID in long lists, review model changes and add a provider key from a filtered group. A rejected test can return to the current form. Deck never repeats a test automatically.
- Show recurring alerts after a quiet interval or connection failure. Incomplete timestamps no longer hide confirmed upstream errors or establish recovery.
- Confirm pool diagnostics before sending potentially billable requests. Reject failed model catalogs, incomplete streams and invalid tool results. Preserve earlier checks with their original validation rules.
- Stop a managed key change if another edit has changed the order of client keys. The first key can be used for pool diagnostics.
- See when a scheduled Deck run started and distinguish a skip, failure or interruption from the last confirmed success. Review the [upgrade notes](docs/UPGRADE_EN.md) before switching. Grants and schedules remain unchanged.

## 0.10.0

- Managed pool administrators can add upstream accounts in Deck. [Choose a service](docs/MANAGED_EN.md#upstream-sign-in) and follow its browser callback or device code instructions. The existing OAuth permission covers all supported sign-in services. Standalone sign-in remains Codex only.
- Use the [pool chooser](docs/ACCESS_EN.md#4-assign-and-check-a-pool) for delegated access. Review the daily preset, batch editor and [rollback requirements](docs/UPGRADE_EN.md) before upgrading from 0.8.0. The installer leaves the roster unchanged.
- Exclude requests without a client identifier from client usage and latency. Check the minimum number of distinct eligible members before publishing a ranking.

## 0.9.0

Source tag only. Use the 0.10.0 release for these features.

- Manage assigned pools in Deck. The owner retains access to the CPA, Billing and Keeper consoles. For existing managed installations use the [pool chooser](docs/ACCESS_EN.md#4-assign-and-check-a-pool) instead of a saved console URL.
- Choose a daily role or read-only access, adjust individual actions and review changes for multiple administrators before saving. Upgrading does not rewrite the roster.
- Review the [upgrade and rollback notes](docs/UPGRADE_EN.md) before deploying. Older servers cannot sign in pool administrators whose permissions have been saved in the new format.

## 0.8.0

- Choose **Read-only** or **Daily tasks** for a pool admin. Use **Custom** to search for an action, review its effects and change it independently. [See examples](docs/ACCESS_EN.md#4-assign-and-check-a-pool).
- Keep existing grants and pool assignments. **Daily tasks** includes the same actions as the previous **Common** preset. The editor no longer offers a single button to grant every action.
- Find pool admins by name, email, pool or granted action. Review the changes before saving. A stale pool list requires a fresh review. If a save is interrupted, Deck reloads the list without resubmitting.
- Defer background tabs’ first access check until they become visible. Retry a stalled pool list without reloading the page.
- Read recent operations for all selected pools in one local database snapshot in standalone mode. Keep the last 30 entries per pool even if the clock moves back.
- Refresh the selected pool separately. Open member pages pick up changes to an admin’s permissions during normal refreshes. A pending write keeps its reference if permission is withdrawn.
- Keep member names consistent across paused and active pools. A change to the member associated with a key invalidates an open budget or concurrency form.
- Distinguish a missing OAuth callback from a submitted one. Check the response to a short provider test before confirming success.
- Keep stale or contradictory quota readings out of automatic recovery decisions. Distinguish cached readings from current quota. Skip credential lookups for admins who cannot reset accounts.
- Match pool changes and maintenance results to the submitted job. Keep unconfirmed results visible when moving between views.
- Show scheduled results in the effective time zone. Count verified work across multiple runs in one window, flag timer conflicts and show why automatic upgrades paused when a reason was recorded.
- Distinguish a verified backup from an available rollback version. Recheck the scheduled installation window before stopping Deck.
- Reduce the size of managed model rankings. Keep the full price details for incomplete records and preserve older clients.
- Keep invalid setup times visible for correction.
- [Upgrade or roll back](docs/UPGRADE_EN.md) with matching application and dashboard files. Reload open tabs before editing access.

## 0.7.2

- Group pool permissions by task. Show basic viewing access once, summarize active actions and let the owner review changes before saving. Existing grants and pool assignments stay unchanged.
- Reject stale administrator edits when a managed pool changes. Reload the list so the owner can review active and paused assignments before trying again.
- Show pool admins which provider checks they can run in CPA management. Distinguish disabled pool features, missing permissions and unsupported checks.
- [Check panel compatibility](docs/MANAGED_EN.md#provider-keys) before using a provider key. [Upgrade and roll back](docs/UPGRADE_EN.md) with matching application and dashboard files.

## 0.7.1

- Separate routine delegation from credential transfers, account deletion, tests that use saved credentials, quota and spending resets, historical recalculation and record cleanup. [See the action list](docs/ACCESS_EN.md#4-assign-and-check-a-pool).
- Narrow **Common** to everyday actions. Explain what each switch controls and which operations require multiple permissions. Standalone keeps its six actions.
- Preserve existing unrestricted assignments. Explicit selections from the 0.7.0 source tag do not grant the newly separated actions. Conflicting lists require an owner review. [Upgrade directly from 0.6.13](docs/UPGRADE_EN.md) and keep current state on rollback.

## 0.7.0

Source tag only. Use the 0.7.1 release for these features.

- The owner can [choose actions for each pool admin](docs/ACCESS_EN.md#4-assign-and-check-a-pool). One selection applies to all pools assigned to that person. Existing assignments retain their previous level of access.
- Authorize provider keys, model discovery and short credential tests separately in the official CPA panel. Supported OpenAI-compatible endpoints include DeepSeek. Tests can incur provider charges.
- Preserve unchanged owner-managed providers when saving a group. Bind edits to the configuration version and reload open Deck views when permissions change.
- Review [upgrade and rollback](docs/UPGRADE_EN.md) before switching. Restricted admins lose pool access on 0.6.13. Keep the current permission records and ledgers.

## 0.6.13

- Fix Codex sign-in when copied callback URLs contain spaces in the scope list, an omitted HTTP prefix, escaped query separators or an empty trailing fragment.
- Distinguish incomplete links, repeated parameters, a different sign-in and denied authorization. Correct a paste in the same dialog before submission. If delivery is uncertain, check the account before starting over.
- Recheck access and expiry before sending a code to CPA. A preflight refusal no longer marks the callback as sent. The original address, state, pool and administrator remain bound to the session.
- Check release version numbers against the package, changelog and any local version tag during the build. See [versioning](CONTRIBUTING.md#versioning).

## 0.6.12

- Find the local demo, an existing CPA connection, a new host install and an in-place upgrade in the shorter English and Chinese READMEs.
- Pool health now distinguishes history loading, catch-up, quiet periods and read failures. It shows how far Deck has checked and when repeated errors met the recovery criteria.
- Sustained journal traffic can no longer keep restarting history at the rolling cutoff. Deck checks the newest records within the existing budget and marks gaps if it cannot verify continuity.
- First-run setup checks the Docker bridge relay before writing installation files. Both setup paths show the Deck update mode separately from pool permissions.
- Pools with a native Billing price schedule can show their own results with host monitoring off. External journal access still requires host monitoring for pool health.

## 0.6.11

- Keep short bursts of CPA errors visible after the gateway's recent sample clears. Pool details show status counts, first and last errors, any nearby upstream wait hint and evidence of recovery. Gaps stay visible.
- Keep pool alerts and recoveries distinct from ordinary operations. A display name change no longer generates a new alert. Pool admins see fixed categories without private diagnostic text.
- Use the same price freshness check in pool health and maintenance. Show when each pool was checked, when the last valid catalog arrived and whether the latest run skipped that pool.
- Open **Usage → Stream timing** for server-side first-token and completion percentiles from existing Billing records. The report uses the selected pool, model and time range.
- Upgrading from 0.6.10 preserves permissions, timers and billing data. See [managed observations](docs/MANAGED_EN.md#request-history) for data sources, limits and rollback.

## 0.6.10

- Keep other pools responsive when several people wait for the same slow pool in standalone mode. Each response still uses the reader's current permissions.
- Keep member details and write controls in sync across pools. Retry failed directories separately and keep completed tasks from reverting to a running state.
- Filter account quotas by status, account or plan. Details load on demand from the current snapshot. Hidden tabs pause routine polling.
- Compare owner, pool admin and public views in the offline demo. The simulated pool admin API now rejects site-wide directory requests.
- Improve setup diagnostics and clarify which permissions are needed to go live. Upgrading from 0.6.9 requires no changes to dependencies, configuration, schedules or stored data. See the [upgrade guide](docs/UPGRADE_EN.md).

## 0.6.9

- Reduce memory use during managed dashboard and quota refreshes. Local HTTP requests to CPA, Billing and Keeper no longer load a certificate store for each client.
- Keep each Keeper session separate and reject redirects, proxies and non-loopback destinations for these requests. HTTPS downloads and authentication are unchanged.
- Upgrade from 0.6.8 without changing dependencies, configuration, roles or schedules. See the [upgrade guide](docs/UPGRADE_EN.md).

## 0.6.8

- Load the selected pool’s usage chart on demand. Keep its filters and scroll position when switching views.
- Reuse a pool’s recorded usage for the member list and rankings. Skip unchanged dashboard data on repeat reads and send fewer empty rows for per-model breakdowns.
- Reduce temporary allocations during ledger aggregation. Keep distinct requests, historical usage and unpriced entries in their original accounting windows.
- Check available space and file counts across destination filesystems before setup. Explain how to proceed if a later write fails.
- Keep existing permissions, stored data, dependencies and maintenance schedules. See the [upgrade guide](docs/UPGRADE_EN.md).

## 0.6.7

- Align the console header, pool selector and public usage page on phones and desktops.
- Show the active member filter in the mobile header, including **All pools**. Hide the filter when only one pool is available. Shortcuts still open the selected workspace pool.
- Keep long pool names inside overview cards and line up request counts when status text wraps.
- Keep focus in the field you select while a dialog opens, so fast typing goes to the intended field.
- Keep the existing roles, API routes, settings and maintenance schedules. See the [upgrade guide](docs/UPGRADE_EN.md).

## 0.6.6

- Enforce one owner per site. Other administrators receive explicit pool assignments. [Review existing grants before upgrading](docs/UPGRADE_EN.md).
- Add a [role-based quick start](docs/ACCESS_EN.md) with separate routes for administrators, clients and optional public usage. Copy the current pool's connection instructions without including a key.
- Preserve eligible setup fields when a form expires. Require a fresh review and reject stale confirmations from older tabs.
- Improve navigation on narrow screens, clear private views on lost access and keep the native request path unchanged.

## 0.6.5

- 「更新与维护」直接显示 Deck 和各组件的自动更新开关，时间与操作对齐。仅检查、每日备份和自动安装分别确认。已有计划和授权保持不变。
- 号池概览可直接复制 Base URL。「账号自动启停」随额度显示，只恢复因额度用尽而自动暂停的账号。
- [维护窗口](docs/SCHEDULES.md)按任务编号核实旧版刷价回执。修复跨午夜重复占用次日计划、临时锁冲突和恢复点索引写入失败后的重试。定制托管站点可[登记支持窗口的安装器](docs/UPDATES.md)。
- 独立模式下，数据库短暂繁忙后公开页恢复自动刷新。成员改名后按池更新，重复确认不会清掉新快照。两种模式共用账本读取和额度样本选择，保留未知价格标记。
- The maintenance page puts update switches next to each component. [Window-aware installers](docs/UPDATES_EN.md) support scheduled Deck updates on custom hosts. Existing policies stay unchanged. Fixes cover overnight runs, older price receipts, recovery point retries, quota selection and public usage refresh.

## 0.6.4

- 已有 CPA 可连接部署在子路径的 Usage Keeper。空池只检查数据库，有可查询的 Codex 账号后再验证额度缓存。首次安装时，关闭可选任务后，隐藏的时间设置不再阻止提交。
- 「成员与密钥」会更新同数量的名单变更，区分未同步、暂不可读和未设限额。独立模式下，连接中断后可从[操作记录](docs/UPGRADE.md)核对本人请求，避免重复发 Key。多人同时修改时，过期表单会提示重新读取。
- 同一周期调整预算保留已用量，取消再启用则按新周期处理。余额大于零且不足一美分时，显示为小于 $0.01。
- 托管站点可在[自动任务](docs/SCHEDULES.md)查看本轮进度、分池结果和完成时间。保留现有排程、授权与每日记录。
- Existing CPA users can connect a Keeper deployment under a base path. Members and keys refresh after roster changes, and standalone administrators can [check interrupted requests](docs/UPGRADE_EN.md) without repeating a write. The [maintenance summary](docs/SCHEDULES_EN.md) shows progress, outcomes by pool and time remaining at completion.

## 0.6.3

- 托管站点可通过[本机所有者命令](docs/SCHEDULES.md)预览和确认分时计划、维护时段和 Billing 参考价授权。原定时器可继续用，调整时间不会启动任务或开启 Deck 自更。
- 忙锁只在任务认领前等待。结束等待后重新核对执行日期、权限和剩余时段。未取得锁的任务保留跳过原因，不覆盖原执行记录或已验证的目录。
- 仅手动更新时，Deck 的预设时间不再显示为一次跳过。参考价分别显示首次等待、调度结果和最近一次有效目录。现有自定义价和历史账本保持原样。
- [Managed scheduling](docs/SCHEDULES_EN.md) supports a reviewed local handover, limited lock waits before work starts, and separate results for missed runs and verified prices. Upgrading preserves existing schedules and update permissions.

## 0.6.2

- 既有 CPA 可选连接 Billing 和 Keeper，也可只接 CPA。单独授权后可在号池概览走 CPA 原生 Codex 登录。引导串起添加账号、发 Key、设限额和核对用量。
- 集中号池设置，简化检查明细和概览，用量列表适应窗口高度。受保护的待价项留在明细。总管理员可通过托管生命周期编辑显示名、说明和公开代号，先通知客户端，改代号后原地址即停用。
- 托管新增可选[维护时段和独立参考价刷新](docs/SCHEDULES.md)。保留原时钟，避免调整已过时刻时多执行一次。显示逐池备份与更新结果。升级本身不接管外部任务或开启自动安装。
- [Upgrade notes](docs/UPGRADE_EN.md) cover the new optional capabilities, rollback after pool edits and compatibility with existing installations.

## 0.6.1

- 修复托管模式下池管理员使用 Billing 1.5.6 同步供应商配置时的误拒。同步仍以本池 CPA 的完整配置为准，写入前再次核对本池权限。
- 自更新下载或校验失败时移除本次未交付的临时文件。候选变化后须重新检查，已进入切换的文件和回退材料保留。
- 定时任务发现授权失效时撤销此次授权。恢复管理员身份不会自动恢复计划。更新界面区分需核对的任务与手动模式。
- 修复 [UTC 时区绑定](docs/UPDATES.md)，已有时刻和秒数保持不变。补充标准安装与自定义部署的升级、授权复核和回退说明。
- [Upgrade guidance](docs/UPGRADE_EN.md) covers standard and custom Linux installations. This patch fixes Billing 1.5.6 metadata sync for pool admins, clears stale Deck offers and failed downloads, stops revoked update policies and accepts both UTC spellings.

## 0.6.0

- [更新与维护](docs/UPDATES.md)统一显示版本、每日任务和恢复情况。总管理员一次确认全部启用池，逐池核验和切换。新号池不会自动继承旧授权，已有部分授权须复核。
- Linux 上可选用按需启动的 Deck 更新服务。在页面上检查、预览、安装或修改计划，支持 IANA 时区和 5 分钟刻度。已有定时器保留秒值。自动安装默认关闭。
- Usage Keeper 安装和备份兼容两种 Docker 镜像存储。数据库结构已变化时保留恢复点，阻止直接降级。当前版本的健康检查和备份仍可用。
- [图形引导](docs/GUIDE.md)说明已有 CPA 接入的可选插件和各自用途。支持从干净源码构建。独立模式按浏览器支持压缩静态资源，管理员专用文案延迟加载，隐藏页面暂停任务轮询。
- [Updates & maintenance](docs/UPDATES_EN.md) groups components across all active pools. A separate Linux updater supports manual checks, scheduled checks and opt-in installs. Existing timers and grants stay in place. [Guided setup](docs/GUIDE_EN.md) explains optional integrations and supports a clean source archive.

## 0.5.0

- [初始引导](docs/GUIDE.md)支持只读接入已有 CPA，或在新主机上安装 Deck、CPA、CPAMC、Billing 与 Keeper。逐项确认权限、额度策略和维护选项。
- 总管理员可按目标启用[每日备份与自动升级](docs/DAILY.md)，按站点时区给三个组件分别排期。升级前复核恢复点，轮转保留最新备份、回退源和在途任务。已有部署不自动接管原定时器。
- 重排号池概览和维护页，分开展示组件告警与主机提示。补齐 Billing 图标，统一语言和刷新按钮。
- [Guided setup](docs/GUIDE_EN.md) connects to existing CPA instances or installs the full stack with explicit permissions. [Scheduled maintenance](docs/DAILY_EN.md) adds independent backups, staggered updates for CPA, Keeper and compatible Billing adapters, and verified recovery point rotation. Pool details, component controls and alerts now have separate sections.

## 0.4.0

- 新增[首池安装向导](docs/SETUP.md)。在新 Linux x86-64 主机上，按固定摘要获取 CPA、CPAMC、Billing 和 Keeper。已有部署升级不会触发安装。
- 两种模式均可按账号查询和确认一次 [Banked Reset](docs/MAINTENANCE.md)。直接使用 CPA v8，每次重新核对授权、账号与可用次数。
- 托管模式中，池管理员可管理本池额度保护和恢复自动暂停的账号。原生页面的手动启停优先。
- 组件任务仅总管理员可用。支持校验、专属备份、版本切换和保留实时数据的程序回退。账号操作需重新核对授权与具体重置次数。
- [First-pool setup](docs/SETUP_EN.md) verifies fixed upstream releases. [Global component maintenance and per-account Codex resets](docs/MAINTENANCE_EN.md) are independently opt-in. Pool admins can change protection and resume eligible accounts in their pools. Update the UI and wheel together. Keep the previous configuration for rollback.

## 0.3.1

- 新增[离线核验工具](docs/OFFLINE.md)。安装或回滚前可检查 Deck wheel、锁定依赖和自选配套文件，支持目录与 ZIP。
- 构建时核验 wheel 的 `RECORD`，统一文件顺序、权限、平台标记和包元数据换行。旧版文件和摘要保持原样。
- 沿用 0.3.0 的页面、权限、配置、依赖与数据库格式，无需迁移。

**English** — [Verify offline installation files](docs/OFFLINE_EN.md) before an upgrade or rollback. Builds verify the wheel record and normalize platform-specific metadata. No dashboard, permission, configuration, dependency or database changes.

## 0.3.0

- 管理、选池和公开用量页可切换简体中文和 English。首次使用默认中文，支持 `?lang=en` 与 `?lang=zh`，每个站点独立记忆。公开页切换时保留当前快照和筛选。
- 增加 [英文安装与配置指引](docs/INSTALL_EN.md)、英文截图和双语浏览器测试。用户数据、服务配置、第三方面板不自动翻译。
- 使用 [CPA v8](docs/COMPATIBILITY.md) 发现插件、读取 Billing 配置与刷新价格。修正托管模式下池管理员的余额查询，保留单独的额度校验。
- 修复[重新启用号池](docs/MANAGED.md)时低权限进程无法访问私有安装目录的问题。开启 `lifecycle` 需系统 `/usr/bin/python3` 3.11+。
- 修正托管服务满载时可能先断开连接的问题，让回环代理有机会收到 HTTP 503 和重试提示。
- 沿用 0.2.0 的 Python 包依赖、权限、数据库与 17 个前端文件名。托管模式升级时请同时替换服务和同版导出的页面。见 [升级说明](docs/UPGRADE.md)。

**English** — Switch between English and Simplified Chinese in the console, pool picker and public usage dashboard. Language settings stay local to each site. The public page retains the active model and period. Plugin discovery, Billing settings and price refresh use [CPA v8](docs/COMPATIBILITY_EN.md). The managed service gives a local proxy time to receive HTTP 503 and Retry-After when all workers are busy. The managed bridge now distinguishes provider balance requests from Codex quota checks. [Re-enabling a pool](docs/MANAGED_EN.md) uses an isolated ledger check with system Python 3.11+ at `/usr/bin/python3`. [Upgrade](docs/UPGRADE_EN.md) with the existing settings and data. Managed installations should deploy the matching exported assets with the wheel.

## 0.2.0

- 同一安装包新增可选 [托管模式](docs/MANAGED.md)，支持按池代理原生面板、主机状态、服务维护、诊断、额度保护和池生命周期。特权能力默认关闭。
- 独立模式沿用 0.1.0 配置和数据库，支持 [原地升级与回滚](docs/UPGRADE.md)。托管模式提供只读预检、旧目录映射、维护脚本入口和中断恢复。
- 同池套餐分组、可用样本数和异常窗口独立显示。Pro 和 Business Premium 的通用额度仅使用周窗口。冲突读数不触发自动停启。
- 调整深色界面的导航、字号与告警层次。支持键盘切换、减少动态效果和大成员列表按需展开。刷新时保留筛选、焦点与展开状态。
- 补充英文入门、按池授权与拒绝访问测试。发行包继续使用同一前端协议 `2.0.0-portal`。

## 0.1.0

首个公开版本。管理界面协议 `2.0.0-portal`，状态库格式 `1`。没有自动导入旧控制台授权或上游数据的步骤。

- 用 Cloudflare Access 登录。一个总管理员可管理多个池并分配按池权限。匿名页面独立配置。
- 原生 CPA Key 管理，支持成员资料、同成员多 Key、强版本校验、写后核对及未决操作记录。
- 接入 Billing 的已记账金额、单 Key 美元预算与并发。支持已有预算命名空间，不自动改写外部计划。
- 读取 Keeper 额度缓存，Pro 共享额度只显示周窗口。公开排名按成员归并，每个模型和时间窗口独立判断展示门槛。
- 桌面和移动端共用一套界面。运行摘要和明细分层，模型选择器在刷新时保留焦点。提供兼容后端的静态页面导出。
- 提供离线演示、Linux 安装、依赖哈希、版本切换与恢复工具。

首次安装见 [新手指南](docs/INSTALL.md)。已有部署请先看 [接管与回滚](docs/UPGRADE.md) 和 [验证范围](docs/COMPATIBILITY.md#验证边界)。
