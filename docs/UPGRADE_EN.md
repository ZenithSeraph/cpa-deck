# Upgrade, rollback and recovery

Before enabling [scheduled maintenance](DAILY_EN.md), check existing timers and rollback eligibility. An upgrade does not take over old jobs. Before rolling back, disable the new policies, drain jobs and restore the previous configuration and adapter. Keep current data, journals and recovery points.

[简体中文](UPGRADE.md) · [First install](INSTALL_EN.md) · [Managed upgrades](MANAGED_EN.md#upgrades-and-rollback)

## Choose the right procedure

**Target version 0.15.3.** Standalone retains the configuration format and SQLite schema `1`. For releases 0.1.0 through 0.6.13, 0.7.1, 0.7.2, 0.8.0, 0.10.0 through 0.10.2, 0.11.0, 0.11.1, 0.12.0, 0.13.0, 0.14.0, 0.15.0, 0.15.1 and 0.15.2, check the current configuration and state with the staged version first. If the same-schema checks pass, skip intermediate installations. The tools reject unknown database versions. Preserve the data and follow the specific migration guide if that happens. Keep the old version and configuration for rollback. A standalone upgrade leaves managed services off.

**Managed hosts** use a separate state directory and their own [cutover procedure](MANAGED_EN.md#upgrades-and-rollback). Changing profiles requires an explicit review of roles, member mappings and accounting. For a backend that only consumes the shared pages, use [the exporter](COMPATIBILITY_EN.md#export-the-dashboards).

### Steps for this upgrade

**From 0.15.0 through 0.15.2.** Saved pool assignments, public settings, budget templates and CPA routing stay in place. Reload open admin tabs after the update. Confirm routing changes individually. Cancelling later steps or reverting Deck leaves changes already saved in CPA in effect.

**From 0.14.0 or earlier.** Review pool admins first. Active legacy grants reset to the new Daily preset in each pool. Read the [migration and rollback precautions](#permissions-and-configuration-during-upgrades), particularly for read-only, custom and multi-pool assignments.

**Public quota visibility.** The owner and every assigned pool admin can turn off **Show exact weekly quota** in **Public page settings** for a pool where the site allows it. Pool status, plan types, account counts and usage have separate controls. Admin quota details remain available. Refresh both views after switching. Existing public pools retain the old sample floor until the weekly switch changes. New pools start closed, with weekly quota, plan names, counts and member limits hidden.

**Members and keys.** The upgrade preserves existing keys, defaults and budget rules. Review permissions in each pool. A member may have one key per pool. Existing multiple keys stay in place for review and block additional issuance. An authorized admin can link unassigned native keys. Matching names in different pools stay separate. Before daily admins issue keys, verify both a budget cap and a concurrency cap in each pool’s defaults.

**Aligned budget cycles.** Version 0.15.0 adds a [reset schedule](CONFIGURATION_EN.md#key-budget-cycles) option. Check [Billing compatibility](COMPATIBILITY_EN.md) in each pool before using it. Versions through 0.14.0 lack the one-key, rotation and reissuance safeguards. Keep those writes paused after rollback and verify the original limits in each pool.

**Before rolling back to 0.14.0 or earlier**, review every pool. Earlier releases ignore both the page switch and the individual visibility settings. Even a closed page may reveal usage, costs, rankings, aliases, plan quotas and account counts again. If any of these must remain private, restrict anonymous access at the site entrance before switching. Apply the older version’s controls and verify the public response before reopening. Keep current pool preferences for a later upgrade.

- **Key defaults.** Pause issuance and rotation first. In the new version, switch every aligned template to **Per key** or remove its budget. Keep the existing concurrency setting. Save, reopen and verify that the target version can read the templates before switching. Version 0.14.0 rejects templates with aligned reset times.
- **Issued keys.** Template edits leave existing keys alone. Check and record their reset times separately. Version 0.14.0 hides aligned reset times and drops that setting if you change the period length.
- **Billing plugin.** If the target plugin lacks support for aligned cycles or multiple currencies, use its native tools to check plans, bindings and ledger compatibility separately. Defer any plugin downgrade until you confirm compatibility.

1. **Before switching**, back up the site. Finish or cancel sign-ins and admin writes. Point the CPA Deck tile to the admin root `/` and keep the entire admin hostname protected by Access.
2. **Standalone** serves the new pages from the wheel. **Managed sites** switch the program and all 17 matching exports together. Keep an existing 0.13.0 gateway in place. Only sites still using older routes need to [migrate the admin gateway](MANAGED_EN.md#migrate-the-admin-entry) separately. For wizard installations, use the [private portal steps](MANAGED_EN.md#private-portal-installed-by-the-wizard). A program-only upgrade keeps the old gateway routes.
3. **Reopen `/`**. With current routes, expect `/admin/` for the owner, `/pools/<internal-slug>/` for a single assigned pool or `/pools/` for several. Close old tabs and start again at the root. In standalone mode, reopen member forms to capture the current profile before editing. Visitors keep their existing `/<team>/` links and clients keep their model endpoints.
4. **To return to 0.12.0 or earlier**, restore and verify the matching admin gateway and digest against the latest registry before switching the program and pages together. Keep current grants and data. Standalone skips the gateway step.

### Permissions and configuration during upgrades

**Only legacy formats are migrated.** Back up the protected roster and current state, then check owner access. Active legacy Advanced, Lead, custom and read-only assignments all start at the new Daily preset. Identities and pool assignments remain in place. Previous exceptions no longer apply. Owner, revoked, conflicting and unassigned entries receive no new pool grants. Paused pools remain inaccessible. Review their new grants or Daily defaults before re-enabling them.

- **Review the impact.** Daily includes seven basic actions, issuing client keys using pool defaults and checking available resets. Formerly read-only admins may gain member editing and potentially billable tests with saved credentials. Revocation, changes to limits, revealing existing keys and managing Fast require fresh grants. Remove assignments in advance if needed. See the [permission table](ACCESS_EN.md#4-assign-and-check-a-pool).
- **Standalone.** On startup, the service uses a transaction to persist per-pool grants for legacy admins with at least one enabled pool. Checking configuration alone does not write them. Enabling a paused pool checks the remaining legacy entries. Restarting or upgrading again preserves migrated grants.
- **Managed.** Deck applies Daily to legacy assignments from the first request. Startup leaves the roster file untouched. The owner can preview and persist the change with `pool-admin-daily` below or save new grants per person and pool in Administrators. The command skips assignments already saved in the new format.
- **Verify access.** Reopen Administrators and apply necessary roles and exceptions per pool. Check allowed and denied actions in two pools with different grants. Verify suspended and revoked assignments. Discard old previews.
- **Before reverting to 0.14.0 or earlier**, restrict management access to the owner and retain the current roster and database. Older releases cannot use migrated grants. Admins may lose access. Legacy records still on disk may restore earlier, broader grants, including when paused pools resume. Verify each person's effective access in every pool before reopening. Avoid editing grants on the old release or restoring an earlier roster. Review assignments again when returning to 0.15.x.

From v0.14.0, pages follow the confirmed maintenance time zone. Without a bound schedule, Deck uses `[site].timezone` or UTC. When reverting to v0.13.0 or earlier, **standalone sites** must also remove the new `timezone` line. **Managed sites** keep their existing `timezone`. Validate the final configuration with the target version and update the matching digests. Keep current grants and data.

[Extra Codex reset notices](CONFIGURATION_EN.md#extra-codex-reset-notices) default to off. Upgrade to a version that supports them before opting in. Before reverting to v0.13.0 or earlier, remove the `tibosay` line from `[site]` even if set to `false`. Check the configuration with the target version, verify any installer-managed digests and keep the saved pool preferences. Refresh open admin and public pages after an upgrade or rollback.

**From 0.14.0**, active admins can add provider keys, including to an existing group, connect upstream accounts and refresh account quotas in assigned active pools where these features are enabled. There are no individual switches for these three actions. Check the scope of legacy groups such as `providers` before reverting to 0.13.0.

**[Allow Fast](MAINTENANCE_EN.md#allow-fast)** preserves CPA forwarding rules and Billing settings. The 0.15.0 Daily preset cannot change Fast by default. Grant **Manage Fast** individually or select Pool lead if appropriate.

**For both modes**, check [Deck's recommended sign-in setup](ACCESS_EN.md#2-protect-the-entire-admin-hostname). App Launcher and Deck share one email group. Each of the two application policies requires a particular method, either a passkey or an email PIN plus an authenticator code. Verify that administrators can reach their authenticators and passkeys and use the CPA Deck tile to return. **Sign-in security** uses your configured team domain. Upgrading leaves Cloudflare policies and device enrollments unchanged.

**Review provider permissions.** Since 0.11.1, Deck recognizes more existing configurations for official endpoints. Some keys previously managed in CPA are now accessible in Deck under the current policy. Check who can add, replace, reveal or delete keys and edit model lists. The upgrade leaves provider settings and member profiles intact.

**From 0.8.0 or earlier**, skip the source-only 0.9.0 tag. Sites running the 0.9.0 source keep their assignments. **Upstream sign-in covers [additional sign-in services](MANAGED_EN.md#upstream-sign-in).** Review the roster before upgrading. Before any upgrade, finish sign-ins or confirm cancellation in CPA. Device codes can remain pending for up to 30 minutes. Closing a window does not confirm cancellation.

**Managed access.** Pool admins work in Deck. The three native panels and their management proxies remain restricted to the owner. Old admin pages return 404 without redirecting once the gateway is migrated. After the switch, start at `/` and [check allowed and denied operations](ACCESS_EN.md#4-assign-and-check-a-pool).

**Apply crawler rules separately on managed hosts.** Standalone serves `/robots.txt` after the upgrade. Fresh managed templates include the rule. Managed upgrades, verification and pool edits preserve the existing gateway version. Follow the [public site instructions](MANAGED_EN.md#crawler-rules-for-the-public-site) for a separate review and activation. Versions from 0.11.0 accept both public templates. If you adopt the new template, restore and verify the old one against the latest registry before reverting to 0.10.2 or earlier.

**Check three settings before switching.**

1. **Public rankings** group keys by member within each pool, including marked historical usage in the selected window. An enabled ranking can now show one member. Public aliases may appear in historical rows. Turn off rankings or public aliases first if necessary and review what visitors can see. Quota sample protection stays in place.
2. **Administrators → Batch permissions** selects assignments by person and pool. Check all selected assignments, including those hidden by a filter. Replacing a preset overwrites adjustments for those assignments.
3. **Key defaults** apply only to initial issuance in this pool. Names and public aliases must each be unique in the pool. Memberships without an active key are retained for 30 days after absence is confirmed. Cleanup preserves historical ledgers.

<details>
<summary>Which permissions are now owner-only?</summary>

Only the owner can use the native panels. Pool admins use the actions available in Deck for each assigned pool.

| Area | Owner only | Pool admins can still do the following when authorized |
| --- | --- | --- |
| Sign-in files | Import and export accounts | Add upstream accounts in Deck using a callback or a device code. |
| Quota | Set Keeper's automatic refresh or delete quota history | Refresh quota or use an account reset. Deck's background checks continue. |
| Billing | Reset budget usage, manage subscriptions, configure prices and billing routes | Set a client key's budget or concurrency cap. Changing only the amount preserves spending. Changing the reset mode, period length or recurring reset times clears current spending, as does removing and re-enabling the budget. |
| History and rankings | Recalculate past charges, reset member statistics, delete billing events | Read pool usage summaries and adjust ranking visibility within site policy. Viewing a client key does not reveal individual requests. |
| Operations | Change other CPA request settings, clear cooldowns, manage Keeper sessions | Manage Fast, change routing, view sanitized results or run API checks with the appropriate grants. Tests and API checks may incur charges. |
| Logs | Read and delete operational logs | Review sanitized pool status and incident summaries. |

Retained grants cover the actions available in Deck. The owner handles custom endpoints, proxies and routing shared by multiple keys. See [provider keys](MANAGED_EN.md#provider-keys).

</details>

**Before rollback**, pause issuance, rotation, limit changes and roster edits. Restore access to any unreadable operation history. Check outstanding writes by their original request IDs without resubmitting them. Rolling back the application cannot undo a completed rotation or restore expired membership links.

**When reverting to 0.11.1 or 0.11.0**, review unmigrated `fast` grants too. Those versions cannot use these grants. Removing Fast alone does not make a 0.15.x assignment readable by an older release. Rolling back Deck leaves the CPA filter in place.

Keep the current roster, key defaults, member data, operation history, verified gateway and matching checksums. Restore Deck and its matching pages together. Reload old tabs and check each pool's grants, keys and limits. Older versions may omit pending-write warnings. Resolve outstanding results before resuming edits.

**When reverting to 0.10.2 or earlier**, the target release cannot enforce the new key defaults. On standalone, turn off auto-pause and resolve pending recoveries first. Restore a matching configuration without unsupported `upstream`, `keeper_refresh`, `quota_guard` and `public_aliases` settings. Keep the live database. Older versions cannot use the new administrator assignments.

On managed hosts, check these three cases including paused pools.

| Current assignment | Effect of returning to 0.10.x |
| --- | --- |
| Saved as `poolPolicy` in 0.11 or later | The older version cannot read this grant. The person loses pool admin access. |
| Not yet converted | The old grants apply. On 0.8.0, `deckActions` lose access while older formats can restore panel access. Check paused assignments before resuming a pool. |
| Conflicting formats | The new version suspends access for that person. The old version may still accept the legacy fields. Ask the owner to review each assignment. |

Before rolling back, preview the current roster with the command below. If `beforeRollback.coverage` is `incomplete`, `unresolved` counts people whose access on the old release is uncertain. Even if all four other counts are zero, they may regain console access immediately or when a paused pool resumes. The owner should review each assignment before deciding whether to proceed. A `classified` result only confirms that all assignments were classified.

If expanded access is unacceptable, limit the management entry to the owner before rollback and verify the scope. Keep the latest roster, state, grants and ledgers. **Do not edit pool administrators in the old version or restore an older roster.** Its editor can show new assignments as empty and grant unrestricted legacy access if saved again. Switch the application and pages together. Review assignments on the new version after returning. Avoid reverting to the 0.7.0 source tag, which bundled several permissions.

<details>
<summary>Preview and persist legacy assignments as the managed site owner</summary>

Run separately after verifying the installation with `administrators` enabled. This persists the new Daily preset for legacy admins with at least one active pool, including their retained assignments in paused pools. It skips migrated entries, admins with only paused pools, revoked users, unassigned people, conflicts and the owner. Identities, assignments and external Access policy stay intact. If you defer this step, 0.15.x still applies Daily. Restrict management access before rollback.

Run as local root with the current managed interpreter and verified owner identifier. Supply JSON on standard input. Keep identities out of arguments and logs.

```sh
"$VENV/bin/python" -I -m cpa_deck.managed --config "$CONFIG" pool-admin-daily preview
```

Use `{"schema":1,"ownerMemberId":"owner-example"}`. Review each position in `changes`, including active and retained pool counts, whether the old record was read-only and changes in permissions. Review `skipped` and `beforeRollback`. A format-only conversion is also listed. Within five minutes, change the command to `apply` and add the returned `issuedAt` and `digest` to the original input. Preview again after any roster, pool or configuration change. After applying, repeat the preview and review the roster. If the outcome is uncertain, read back without resubmitting. Startup, upgrades and scheduled jobs never run this operation.

</details>

**Check ownership before scheduling a switch.** Each site must have exactly one active owner. Keep the original identifier and verified email. A pool admin with access to all current pools remains a pool admin.

1. Back up the roster, state, current grants and update binding privately. Verify access as the designated owner on the running release.
2. On older managed sites, use **Administrators** on the old release to restrict every other active global admin to specific pools or revoke them. A previously revoked row can retain its historical global flag. It provides no access. In this version, reactivation requires selected pools and cannot restore that flag.
3. Review scheduled backups, component upgrades, price refresh and Deck updates. Withdraw grants from former admins and have the owner explicitly approve any that should continue. Do not transfer grants by editing identifiers.
4. Run the staged managed `check` against the intended configuration **before activation**. It rejects a conflicting roster and checks the owners of configured component and price grants. Check the separate Deck updater's authorization as well. Retest [role boundaries](ACCESS_EN.md#4-assign-and-check-a-pool) after switching. Review them again before reverting to a version that allows additional global admins.

If the owner is missing, disabled or ambiguous, leave the working release in place. Use a verified local backup of the roster or state and reconcile subsequent revocations before restoring access. Recheck ownership, user sessions and task grants. Never reset the database, rerun `init` or let a web visitor claim the site.

If you set `keeper_base_path` in standalone mode, use the original configuration for rollback to 0.6.3 or earlier. Older versions recognize only a root deployment and reject this field. Keep the latest state database and operation history.

Upgrades from versions 0.6.2 through 0.6.13, 0.7.1, 0.7.2, 0.8.0, 0.10.0 through 0.10.2, 0.11.0, 0.11.1, 0.12.0, 0.13.0, 0.14.0, 0.15.0, 0.15.1 and 0.15.2 preserve existing maintenance grants, schedules and daily claims. They leave external refresh jobs and manual Deck updates alone. A managed host owner can [preview and confirm a schedule](SCHEDULES_EN.md) using an existing binding. Custom installations must switch and restore the price service interpreter and config path with the release. Save the original units and config before enrollment. Withdraw a new local price grant before reverting to a version that cannot honor it. Keep task records and live ledgers intact.

**Before using new features**, back up your registry, gateway configuration, authorizations and schedules. Standalone `codex_login` defaults to false. Pool edits require the [managed lifecycle](MANAGED_EN.md). Old releases cannot parse custom display names, public codes or retired codes. Reconcile the registry, gateway configuration and client endpoints before a downgrade. Preserve subsequent permission changes and live databases.

[Maintenance windows and reference refresh](SCHEDULES_EN.md) are opt-in. Verify adapters, unique triggers and task state first. Before downgrade, pause new policies and restore the matching configuration, clocks, timers and commands together. Install the new version before editing schedules. The retiming guard is absent from 0.6.0 and 0.6.1.

If the updater is already bound on **0.6.0 through 0.6.13, 0.7.1, 0.7.2, 0.8.0, 0.10.0 through 0.10.2, 0.11.0, 0.11.1, 0.12.0, 0.13.0, 0.14.0, 0.15.0, 0.15.1 and 0.15.2**, the owner can open **Updates & maintenance → CPA Deck → Check**. Confirm the offer is 0.15.3 before installing. Leave **Manual only** selected for on-demand updates. Standard installations need no external script. Custom hosts should [review their current activator](UPDATES_EN.md) first. The old updater performs this installation. If the updater is unbound, follow the offline steps on this page or in the managed guide.

The database format, dependency locks and 17 asset names are unchanged. Back up configuration and state and record update modes and next runs. After upgrading, verify the service version, UI and permissions, then check that each task has a single trigger. For rollback restore the old program and matching UI together, preserving later data and task records.

From 0.5.0, use the installation procedure below or the [managed cutover](MANAGED_EN.md) for the wheel and 17 matching assets. Preserve the adapter, time zone, exact timer values, grants and job records. No first-run wizard, new timers, automatic updates or release feeds are enabled by upgrading.

**Site admin uses one confirmation per component across active pools.** Existing backup grants remain effective. Partial auto-update coverage blocks automatic switches. Review all affected pools in Updates & maintenance and confirm or disable the policy. New pools need fresh approval.

After [binding the optional updater](UPDATES_EN.md) you can check and install future compatible releases in Deck. Before rolling back to 0.5.0, disable the updater as documented, retain schedule and grant records, restore compatible service bindings and verify the next execution times.

The first redemption adds a `deck_resets` deduplication table to the existing SQLite database. The first maintenance job creates `paths.jobs/maintenance.sqlite3`. Take consistent backups of both databases and retain the adapter and verified recovery points. For rollback, finish jobs and restore the original configuration, [verified release files](OFFLINE_EN.md) and matching UI. Keep current records. Never overwrite new usage or replay an uncertain action.

### Bilingual interface and deployment checks

The admin and public pages both use UI revision `3.0.0-portal`. The Python dependency locks and 17 asset names stay the same. On managed hosts with `lifecycle` enabled, verify that `/usr/bin/python3` is 3.11 or later and run the [managed preflight](MANAGED_EN.md). Use the exporter to assemble translations, navigation and cache labels before deployment.

Check the usual roles, then open `/?lang=en`. In a published pool, switch the period, model and language. Verify that unauthorized pools stay inaccessible. On managed hosts, verify that the owner alone can open the native panels. Use `?lang=zh` to switch back to Chinese on that origin.

### Connecting an existing CPA

Preserve the endpoint, port, client keys and plugin data. Deck does not import sign-in sessions or administrator records from another console. Review Access policy and grants. Existing keys appear with short identifiers. Confirm each user and select **Link member** to create a member in the pool or choose one without a key. Matching names never merge profiles automatically.

For an existing `ops-key-<namespace>-<scope>` plan, set `billing_namespace` to its known namespace, for example `"8317"`. Check the plan, window and spending in read-only mode first. An amount change within a period preserves its window ID and anchor. Check reset behavior before changing periods or detaching a plan. External and shared budgets stay under the original manager. Separate per-key concurrency remains editable. Stop other writers and resolve outstanding changes first.

## Before upgrading standalone

Read the changelog. Record the active path, version, settings and dependencies. Check that authorized sign-in works and the origin rejects anonymous traffic. Pause writes during a maintenance window. Back up CPA, Billing and Keeper separately. Check for pending operations.

Use a trusted shell. Keep the resulting configuration and state backups private. Check every command's exit status before continuing.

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

The online SQLite backup includes an integrity check. Keep both copies according to your retention policy. Also back up custom credential locations, systemd drop-ins and ingress settings.

## Switch releases

Download the named source bundle, wheel and `SHA256SUMS` from one verified release into an empty directory. Stay in the same Bash session. Enter the numeric version without a leading v.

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

**Do not rerun init.** Staging leaves the active release and configuration in place. The activator takes a lock, checks the unit and state, stops the old service and saves its target, settings and state under `/var/backups/cpa-deck/`. It switches the link and unit, then checks systemd and the unauthenticated response. On failure it attempts to restore the old target. Inspect the actual link, exit status and `verify` result.

Before reopening writes, review authorized and unauthorized views, membership, usage, limits and public data. Use a disposable pool for any write checks. Record both versions, the commit, artifact digests and results.

## Roll back a compatible release

Ensure the old release can read the current configuration and database. Restore the recorded value of `OLD` if using a new terminal.

```bash
sudo -u cpa-deck "/opt/cpa-deck/releases/$OLD/bin/cpa-deck" check
sudo bash deploy/activate.sh "$OLD"
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

A normal rollback keeps current state, including later revocations. Upstream writes remain in effect. Restoring an old database may reinstate revoked access.

## Recover from a failure

- **Interrupted staging** — Confirm the installer has stopped. Rerun the same staging command. An inactive `.incomplete` directory is retained under a hidden name. An already complete version can proceed to validation.
- **First activation failed** — The activator attempts to stop the new service and remove only links and units it just created that still match. It keeps state, settings and the release. Check logs and port conflicts before retrying activation.
- **Upgrade interrupted** — Check the backup's `previous` entry, active link, unit contents, status and old version verification. If they disagree, close ingress and writes, preserve current state and reconcile the files before restoring the prior version.
- **Damaged or incompatible database** — Stop the unit and preserve the database with its WAL files. Run `PRAGMA integrity_check` on a backup copy. Review the version, backup time, grants, newer changes and upstream records. If a data rollback is justified, restore matching files to an empty private directory with correct ownership, directory mode `0700` and database mode `0600`. Recheck revocations and outstanding operations before reopening.
- **Modified unit** — The installer refuses to overwrite an unexpected unit. Preserve local changes as reviewed drop-ins. Keep the unprivileged account.

## Unconfirmed operations

In standalone mode, reopen **Members & keys** after an upgrade, rollback or member rename. Verify the pool, member and key before submitting. Older forms may report a conflict. If the limits dialog says the list changed, reload it to review the current member, budget and concurrency limit.

If the connection drops while issuing or revoking a key or changing a limit, sign in as the original administrator and select **Verify again** in **Members & keys**. If the prompt is gone after a restart or browser change, open **Pool overview → Activity → Alerts & other activity**. Use **Check operation** on your own request among the last 30 events for the pool. This lookup never repeats a write or returns the full key.

New standalone requests store only the pool, action, request ID, time and any applicable short key identifier in the tab for recovery. Names and limit settings stay out of the receipt. If you see “This request was not applied”, wait for the owner to verify the earlier operation, then refresh. Managed installations retain the original submission to verify it under the same ID.

If there is no match, check the live list and history. Dismissing a browser reminder does not cancel an operation or lift a write hold. If Deck cannot verify a write, it pauses further key and limit changes in that pool. Check the request ID, time and short key identifier.

1. Compare the live CPA key list with Billing membership, plan bindings and per-key concurrency. Reconcile only the confirmed active set. Never synchronize an empty set to clear a discrepancy.
2. A successfully issued key whose response was lost cannot be displayed again. Investigate before revoking any unknown key.
3. Once the outcome is known and writers have stopped, paste the complete request ID as a standard UUID or 32 lowercase hex digits. This marks the operation reviewed. It cannot replay, undo or repair the upstream action or recover key material.

```bash
read -r -p "Reviewed request ID: " REQUEST
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck resolve --reviewed "$REQUEST"
```

Refresh the dashboard and verify permissions and upstream state again.
