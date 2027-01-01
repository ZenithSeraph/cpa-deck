# Component maintenance and account resets

[简体中文](MAINTENANCE.md) · [Managed installation](MANAGED_EN.md)

Both features default to off. Public pages have no controls. Standalone supports `banked_reset = true` inside each authorized `[[pools]]` entry without host permissions. For managed Linux, merge the desired keys into these sections without duplicating headers.

```toml
[features]
maintenance = true
banked_reset = true

[paths]
maintenance_adapter = "/usr/local/libexec/deck-components"
```

## Use a banked reset for one account

Enable `banked_reset`. The owner can select any active pool. Pool admins can select only assigned pools. Expand the account list on the overview. Checking a balance requires the check permission and spends nothing. Redeeming a reset requires separate permission. Review the pool, account, balance and expiry. Confirming spends at most one reset. A successful redemption cannot be undone. There is no bulk operation.

Use a uniquely identifiable file-backed Codex OAuth account in CPA v8. Deck reads the CPA directory and uses `/v8/management/requests/api-call` for fixed Codex balance and consumption requests. Only a confirmed reset leads to `/v8/management/routing/cooldown/reset`, which clears local routing cooldown. Neither Keeper nor Billing is needed. Choose among live, available credits sorted by expiry. See [Codex reset rules](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex).

`POST /ops-pool-api/<slug>/quota/reset` accepts `check`, `preview` and `apply`. A balance check never returns a redemption ticket. A confirmation lasts 120 seconds and binds the admin, pool, credential revision, available credits and selection. The server checks authorization and identity again before submitting. Tokens, credential indices and credit IDs stay server-side. Manually disabled accounts are excluded. Automatically paused accounts must match their pause records. A redemption never enables an account directly.

Before submitting, Deck records a unique digest, operator identifier and outcome in `deck_resets` in the operations database. For timeouts, uncertain outcomes or local recovery failures, check Codex usage history first. Never retry automatically or delete the deduplication record. This switch controls the Deck action and its API. Native tools have separate policies.

## Upstreams and request routing

Check **Current pool** and open **Manage upstreams** in the sidebar. On this page, use **Upstream accounts** to add an account, **Provider keys** to add a key, and **Request routing** or **Protection and forwarding** to adjust policies. On mobile the tabs read **Accounts**, **Keys**, **Routing** and **Safety**. The pool’s features and your permissions determine which tabs appear.

An upstream test may incur charges. Reading a model list is a separate operation. Revealing a provider key requires separate permission and confirmation. Replacing it keeps the previous value hidden.

Deck uses the [CPA v8 management API](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/docs/management-api-v8.md) and [native routing configuration](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.43/config.example.yaml). Opening routing reads the configuration and credential list. CPA manages request selection and session bindings. Editing requires a recognized stable v8 release at least as recent as v8.1.31, a valid configuration revision and a supported strategy. Deck restricts writes on shared instances.

Changing strategy affects services on this instance. CPA considers model support, availability (including cooldown) and session affinity before applying native priorities. Larger numbers usually take precedence.

- **Round robin** rotates among available upstreams at the same priority and hides weights.
- **Weighted round robin** applies relative weights only among available upstreams for the same model at the same priority. Each time you switch to it, enter an integer from `1` to `1000000` for every editable entry. Protected entries are locked. Entries outside your control retain their values. Set a weight to `0` to exclude an upstream or restore a positive value to include it again. Either action requires extra permission, even when caused by a strategy change.
- **Fill first** uses the highest-priority available upstream. CPA breaks ties. Select this mode to preview an order with the handles or arrow buttons. This requires priority access and at least two independently sortable upstreams. For a long list, open **Reorder** first. Confirm the mode change separately. The existing priorities apply until you confirm new ones individually. Each saved priority takes effect immediately in CPA and applies to other strategies too. Disabled or protected entries, keys sharing a provider group’s priority and unmanaged custom entries keep their original priorities.
- **Session affinity**. Turn it on to edit the duration, same-model subtask behavior and failover rule. Review and save the changes together or cancel without changing CPA. Turning affinity off preserves saved options. Enter a positive integer followed by `s`, `m` or `h`. Deck preserves strict bindings and per-model exceptions. The client’s session information and CPA’s availability checks affect whether a binding can be reused.

Each confirmation saves one change. When switching to weighted routing, confirm each changed weight. Confirm the strategy only after all weights match on readback. If you stop during setup, the current strategy remains active and saved weights persist. Deck does not submit the next entry automatically. If a revision conflicts or the result is uncertain, reopen the pool and verify its state first. When Deck cannot confirm another available route, disabling, deleting or excluding a route requires permission to interrupt the last upstream and a separate confirmation.

## Auto-pause & resume

In the sidebar, open **Manage upstreams → Protection and forwarding** and select **Auto-pause & resume**.

- **Standalone**. Connect Keeper, enable `upstream`, `keeper_refresh` and `quota_guard` in the [pool configuration](CONFIGURATION_EN.md), then restart Deck. The switch starts off. After you turn it on, the existing scheduler checks Codex quota through Keeper about every 15 minutes. When you turn it off, checks continue while a recovery is pending. Before removing the options, switch off the policy and resolve all pending pauses.
- **Managed**. Enable `quota_refresh` and `quota_guard`. Pools without a saved choice start with protection on. Saved choices persist.

Enabling and disabling credit protection require separate permissions. Deck pauses a Codex account when its shared quota runs out and resumes it after confirmed recovery. When turning this off, you can wait for recovery. Immediate restoration is available to the owner and to pool leads authorized to disable protection, enable accounts and resume paused accounts. Continued requests can consume credits. Refresh and confirm again if the policy or paused set has changed.

Deck skips automatic transitions for an account when identities are ambiguous, refresh results conflict, the observation time is unclear or shared quota windows disagree. It still checks the other accounts. Automatic recovery requires a confirmed disable, a credential version recorded on readback and a matching version at recovery. After an interrupted write, check **Manage upstreams → Protection and forwarding**. A nearby timestamp alone cannot establish that Deck disabled the account.

Manual CPA status changes take precedence. Manually disabling and enabling accounts require separate permissions. Resuming an individual automatically paused account also requires the immediate restoration permissions. On acknowledgment, Deck clears the corresponding automatic pause. It never automatically enables a manually disabled account. Leaving auto-pause on can pause an account again if a subsequent check confirms exhaustion. This feature never spends a banked reset or changes a member’s budget.

## Allow Fast

In the sidebar, open **Manage upstreams → Protection and forwarding → Allow Fast**. Check the pool name and billing note, then confirm. The owner and anyone with **Manage Fast** can use it. Enable `upstream` on standalone or `native` and `native_write` on managed. This control is independent of automatic account pausing.

- **On** lets clients request a service tier. It does not force Fast or guarantee faster responses.
- **Off** uses CPA's all-model filter to strip `service_tier`, including tiers other than Fast. Targeted tier rules or conflicting overrides appear as **Custom rules**. Ask the owner to review them in CPA.
- **Configuration near the size limit** means Deck cannot safely verify a change in both directions. The filter list must fit within 4,096 rules and an 8 MiB write. Deck also estimates the size of the full CPA configuration after adding a rule. The read limit is 2 MiB on standalone and 16 MiB on managed. Deck leaves the configuration alone if there is not enough room.
- The switch leaves Billing and past charges unchanged. With Fast billing enabled, [Billing 1.5.6](https://github.com/haowang02/cpa-plugin-key-billing/blob/v1.5.6/internal/billing/account.go#L88-L94) applies a 2.5× multiplier to priced Codex OAuth usage when the **outbound** tier is `priority`. Filtering it out avoids that multiplier. With the setting off, normal rates apply. This describes the local ledger only.

A success confirms CPA's saved configuration. Deck does not send a test request. Review the change again if the configuration, permissions or pool directory changed after preview. If confirmation is missing, reopen the same pool and check its current state before making any further change.

## Global administrator maintenance

Use **Updates** to check releases, upgrade and refresh reference prices. **Scheduled tasks** separates Deck’s manual, daily check and auto-update modes. The other components can have independent automatic updates and daily backups where supported. Use **Backup & rollback** to back up a component and review recovery points. Restoring Deck after a successful upgrade requires the [server-side procedure](UPGRADE_EN.md). First review the older release’s handling of public visibility and permissions. **Task history** reads up to 50 local component jobs and available recent Deck receipts on demand. Filter by component, pool, result, time and source. Older integrations show only the latest available records.

The owner uses **Updates & maintenance**. A component action covers all active pools. CPA uses one shared program. Keeper and Billing validate the batch, then process and verify one pool at a time. Pools on the target release are skipped. Closing the browser does not cancel an accepted job. Stop at the first failed switch and retain completed work. Review live versions, health and recovery points before proceeding. Program rollback preserves current data. See [batch approval, scheduling and Deck updates](UPDATES_EN.md).

Provide a dedicated root-owned executable (0700, protected parents, no links). Limit it to these three components. Never connect host-wide snapshots, command runners or services that affect other workloads. The adapter is trusted code. Deck cannot constrain a misconfigured privileged script. Run managed `check` before activation. Finish maintenance before replacing the service or release.

### Adapter protocol

The executable takes no arguments, reads one JSON request from stdin, writes one JSON response to stdout and exits with code 0. Each pair below shows a request and response. Replace angle brackets. Input is limited to 16 KiB and output to 64 KiB. Local read-only `status` runs without locks, must respond within six seconds and lists only configured active targets. A separate systemd worker performs `run` under the maintenance and pricing locks for up to 900 seconds. Do not take those locks again. The working directory is `/`. Only system PATH and LANG are set.

```jsonl
{"schema":1,"op":"status","pools":["spruce"]}
{"schema":1,"items":[{"component":"billing","scope":"spruce","current":"1.0.0","candidate":"1.1.0","healthy":true,"actions":["check","backup","upgrade"],"revision":"<64 lowercase hex>","reason":"no_backup","point":"","pointVersion":"","backupAt":0}]}

{"schema":1,"op":"run","pools":["spruce"],"component":"billing","scope":"spruce","action":"upgrade","expected":"<revision>","point":"","id":"<32 lowercase hex>"}
{"schema":1,"ok":true,"reason":""}
```

Use `all` for `cpa` and one pool slug for `keeper` or `billing`. Cover all action-relevant state in `revision`. Use 32 lowercase hex digits for point IDs, Unix seconds for backup times and the empty values shown above if absent. Only rollback and manual verification pass a point ID. Revalidate scope, revision, hashes, request ID, backups and compatibility before mutation. Return `ok=false` with one of `busy changed unavailable no_backup incompatible new_data unhealthy failed` on failure. Remove unsafe actions from `actions`. Never return logs, paths, credentials or archives.

The portal accepts only `scope: "all"` for component decisions. Adapters retain their original single-target protocol. One confirmation binds the active pools, destination and each original revision. If provided, `candidateDigest` must be a 64-character lowercase hexadecimal identifier of the verified release, consistent across all pending upgrades. Legacy adapters can match versions only. Identical tags do not establish identical content. Adapters must verify their own sources and digests immediately before use.

### Check whether rollback is available

Check the backup, the registered rollback target and the older program’s ability to use current data separately. Each successful upgrade sets the built-in recovery pointer to the release it just replaced. A successful rollback consumes it. A routine backup, a consumed pointer or an expired check alone cannot authorize rollback.

In `status`, a custom adapter can supply one `rollbackReason` for a target without the `rollback` action. Report the first confirmed reason and omit the underlying values. Keep the existing `reason` and `actions` for older clients. Omit the field when rollback is available.

| Code | What to check |
| --- | --- |
| `no_target` | No target is registered. Check the pre-upgrade pointer. A routine backup cannot replace it. |
| `identity`, `version`, `scope` | Check the expected successor, version order and active pool mapping. |
| `materials`, `image` | Supply the verified files or image and check their digests. |
| `configuration`, `credentials` | Keep the current settings or credentials and recheck the older release. |
| `schema`, `read_write` | The schema signature changed or the read/write check failed. Check migrations, data semantics and recovery. |
| `unverified`, `expired`, `unknown`, `incompatible` | The check is missing, expired, inconclusive or reported only a compatibility failure. Resolve it before rollback. |

An adapter with a corresponding record can return `rollbackCheckedAt` with the action or reason. Use the actual Unix time in seconds of that check. Omit it if unknown. Never substitute the page request, backup creation or backup verification time. Reflect changes to scope, program, data and verification result in `revision`. Deck rejects unknown codes, invalid timestamps and reasons that contradict an available action. Only actions in `actions` are eligible for confirmation.

The admin API uses `rollbackDetail` for these codes. It reserves `rollbackReason` for the legacy `incompatible` message so older pages do not mistake a missing target or stale check for a failed test. The built-in adapter fingerprints SQLite schema definitions and `user_version`. A version marker alone can change the signature.

**Verify that the older release can read and write**

1. Use verified copies of both programs and a disposable, consistent snapshot in an isolated, unprivileged environment without network access. Use the SQLite online backup API to include committed WAL records. Never mount production files writable or put real credentials in shared test material.
2. For CPA check the current configuration, account formats and plugins across all active pools. For Keeper check the image and environment per pool. For Billing check the host, plugin and ledger per pool. Start the older program, read and write on the copy, then reopen it with the current program. Compare schema, balances, history, grants and new records. Stop on unexpected migrations, losses or inconclusive results. Discard the copy.
3. Bind the result to program identities, pool, recovery point and relevant state. Under the maintenance lock verify the mapping, compatibility and current recovery point again. Preserve new records and recheck any change that affects the result. Switch only the program or image and retain current data, grants, settings and credentials. If activation fails, verify the previous program can safely take over before restoring it. Check the original job before acting on an uncertain outcome.

The adapter owns this verification. Opening the maintenance page does not launch an older program or copy a database. Built-in component checks remain conservative. Identical schema signatures alone cannot establish read/write compatibility.

### Optional historical recovery points

Trusted adapters that support isolated verification may include `restorePoints` on a schema 1 `status` item. The built-in adapter does not offer this extension. Omit `rollback` from that item's top-level `actions` and authorize each destination individually. Limit each target to 128 entries and keep the entire response within 64 KiB. List only complete, source-verified older numeric releases, one point per release. Both versions and point IDs must be unique. `created` and `verifiedAt` are Unix seconds for material creation and verification.

```json
{"restorePoints":[{"version":"1.2.0","point":"11111111111111111111111111111111","created":1700000000,"verifiedAt":1700000010,"sourceVerified":true,"compatibility":"unverified","actions":["verify"]}]}
```

Set `compatibility` to a reason code from the table above or `passed`. Include `checkedAt` only for a real compatibility check. `passed` also requires `evidence` (a 64-character lowercase hex digest of independent evidence) and `preserves` (`configuration` for CPA, `usage` for Keeper, `ledger` for Billing). The adapter must independently retain, validate and expire evidence. Deck checks declarations, authorization and receipts. List `rollback` explicitly only after a pass and where native software permits retaining current data. Withhold it if the target requires restoring an old state file.

After confirmation the portal submits a separate `verify` or `rollback` for the selected release. Deck maps it to the private point ID for each pool, skipping healthy pools already on that release. Both actions must return the same `id` and `point` alongside `ok=true` and `reason=""` on success. A `verify` run must also return the actual `compatibility` and use isolated copies with no live upstream access or production changes. Deck reads back the same point, fresh `checkedAt` and unchanged active program. A verification never starts rollback. Distinguish failed read/write tests from missing evidence. Selection, page refresh, ordinary backups and scheduled tasks never trigger this extra test.

### Local symlink adapter

Use the bundled adapter for pre-staged, trusted single-file releases. The `maintenance_adapter` wrapper uses the release environment. Root must own the catalog (0600), private per-target state directory (0700) and program files. The active link must point to an absolute path in the catalog.

```sh
#!/bin/sh
exec /opt/example/deck/bin/python -I -B -m cpa_deck.managed.link_adapter /etc/example/components.toml
```

```toml
[[target]]
component = "billing"
scope = "spruce"
link = "/opt/example/billing/current"
state = "/var/lib/example/billing"
hook = "/usr/local/libexec/example-billing"
candidate = "1.1.0"
[target.versions."1.0.0"]
file = "/opt/example/billing/1.0.0/plugin"
sha256 = "<verified digest>"
[target.versions."1.1.0"]
file = "/opt/example/billing/1.1.0/plugin"
sha256 = "<verified digest>"
```

Supply a dedicated 0700 `hook` per target. It reads `phase, component, scope, pools, version, file, point` as JSON on stdin and exits 0 on success. `health` checks the running version and readiness. `compatible` must reject any doubt about the target's ability to use live data. Both must be fast and read-only. `snapshot` makes a consistent component-specific backup in the point directory. `verify` checks that backup. `activate` restarts only this target and waits for readiness. Never stub checks in production.

The adapter verifies SHA-256, creates a verified program and data backup before upgrading and switches the symlink atomically. If activation fails, it switches back only after rechecking compatibility. It never restores old databases. Legacy symlink deployments manage retention unless they opt into [recovery point rotation](DAILY_EN.md). The guided full installation has a built-in adapter for the Keeper container. Custom layouts need an adapter.

Before rolling Deck back, finish pending jobs and retain `jobs/maintenance.sqlite3` and the operations database. Restore the original configuration, wheel and matching UI. Older releases reject the new keys.
