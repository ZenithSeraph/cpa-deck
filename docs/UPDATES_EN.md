# Updates & maintenance

[简体中文](UPDATES.md) · [First run](GUIDE_EN.md) · [Daily jobs and recovery points](DAILY_EN.md) · [Manual upgrades and rollback](UPGRADE_EN.md)

Sign in as the owner and open **Site admin → Updates & maintenance**. Pool administrators still manage accounts, quotas and keys within their grants. Public usage pages have no maintenance controls.

**How do I update Deck?** With the updater enabled, select **Check** in the **CPA Deck** row. When an update is available, choose **Upgrade** and confirm. Deck uses the project's GitHub Releases. A manual update needs no active timer. Standard installations include the switcher.

![Check versions and schedules, with the Keeper release and backups expanded for each pool](images/maintenance-en.png)

*Read-only demo from v0.11.0. In the current version, open this page under **Site admin** and expand **Manage** for rollback details by pool.*

## Check before you install

1. Select **Check** next to a component. Review the scope and confirm. Opening this view reads local status. Only an explicit check, an installation or an authorized automatic job needs the release service.
2. Expand **Manage** to see each pool’s version, backup and verification times, rollback target and next run. The summary shows the earliest of the pools’ latest backups. Direct rollback also requires a common target version compatible with current data.
3. If a compatible release is available, review the version and affected pools before confirming. After the switch, check the running version, anonymous access denial and pool health and usage. Version checks do not call paid models.

**If the connection drops after submission**, use **Refresh** in the maintenance view and check the job or current settings before submitting again. You can still inspect details while the result is unknown. To run another action in this tab, wait for a matching receipt or review the result manually and dismiss the reminder. Reloading or closing the tab clears the reminder. Dismissing it never cancels or retries the job.

| Component | Approval covers | What changes |
| --- | --- | --- |
| CPA Deck | This installation | Switch the program and matching assets. Restart Deck only. |
| CLIProxyAPI | All active pools | Switch the shared program once and verify every active pool. |
| Usage Keeper | All active pools | Each pool keeps its database and recovery point. Switch images one at a time. Some deployments also briefly stop the corresponding CPA service. |
| Key Billing | All active pools | Check a ledger copy first, then switch each plugin. The corresponding CPA service may briefly restart. |

All active pools share one version decision. The actual restart sequence depends on the deployment. Component changes can interrupt long requests in the affected pool. Choose a quiet window. Model requests sent directly to CPA bypass the management service during a Deck upgrade.

Standalone installations can update Deck. Managing CPA, Keeper or Billing requires a managed installation and a compatible adapter. Connecting to the native API alone grants no host control.

## Why a backup may have no rollback action

Expand **Manage** to see the target and per-pool reasons. A routine backup can be newer than the rollback point. CPA shares one program. Keeper and Billing each need a common destination across all pools. Only healthy pools already at the target version are skipped.

- **No target registered.** Check the pointer left by the last successful upgrade. A successful rollback consumes it.
- **Settings or credentials changed, or the database schema signature differs.** Keep the current values and [verify the older release on a disposable copy](MAINTENANCE_EN.md#check-whether-rollback-is-available). Never restore an old ledger or old credentials just to enable a button.
- **Only a compatibility failure or no reason.** Older adapters may combine multiple causes. Check version order, program identity, recovery files and verification results. This message alone cannot establish a schema change.

## Change a schedule

See [Schedules and maintenance windows](SCHEDULES_EN.md) for time budgets, reference prices, old timers and recovery after an interrupted edit.

At the top of the page, choose **Edit schedule**. Pick an IANA zone under **Deck time zone** and local times. Preview the changes before saving. New times use five-minute steps. Existing seconds remain exact until you change that entry. Changing the zone affects every bound timer. Review actual next runs, especially near daylight saving transitions. Admin and public pages use the same zone.

- Start with local off-peak slots about half an hour apart, with Deck last. Adjust the gaps to allow for downloads and snapshots on the actual host. Heavy work shares maintenance locks. Only acquisition of a busy lock is retried, with bounded delays.
- Editing times never enrolls a policy. Approve daily backups and auto-updates separately for each component. Updates alone create no point on a day without an upgrade. With both selected, a verified pre-switch point covers that run. An independent backup is still attempted when a check fails.
- Expand **Manage** to see when and why a rollback, interruption or permission change paused auto-updates. A successful backup leaves the pause in place. Review the versions, pools and permissions before re-enabling updates. Older records without a reason show only the current settings.
- **CPA Deck** defaults to manual updates. Enable **Daily check** in **Scheduled tasks** for release notifications. Enable **Auto-install** as well to check, back up and install compatible stable releases on schedule. You can turn off installation and keep daily checks. Turning off daily checks disables installation and the timer together. The updater then wakes on demand.
- Expand **Manage** to check the current run. A running or interrupted job shows only its start time. After a skip, failure or interruption, check the reason and the last successful scheduled run, if recorded. If automatic installation is still on, the next run checks readiness again. If paused, review the cause before re-enabling it.
- If the switch is unavailable, choose **Set time first** or expand **Manage**. Set a distinct slot with enough time left in the window, then confirm auto-update separately. Custom installers that lack window support still allow manual updates and scheduled checks. Standard installs need no extra registration.
- If the timer state and the update mode disagree, check the service and select a mode again under **Manage** for Deck. Viewing the page never starts a timer.
- If a scheduled Deck run cannot confirm its grant, it withdraws the grant and tries to stop Deck's own timer. A restored admin role requires fresh approval. Even if the timer cannot stop, it cannot check or install without a grant.
- **Server-managed times** indicates that a compatible schedule binding is missing. A legacy combined timer still works. Follow the [handover procedure](DAILY_EN.md) before binding three separate timers. Keep only one trigger for each component.

**All-pool approval.** Check the complete active set, grants, versions and candidates before any switch. Skip pools already on target. Stop on a missing pool, conflicting release, changed revision or failed verification. If a sequential switch fails, keep completed changes and stop switching the remaining pools. Verify the actual releases in each pool before allowing automatic updates to resume. New pools never inherit previous maintenance grants. A program rollback preserves live databases.

## Connect the local update service

**New installation.** Choose **Deck updates** in [guided setup](GUIDE_EN.md). For on-demand updates select **Manual only**. Selecting component maintenance alone provides a schedule editor. Updating Deck itself still requires explicit approval.

**Existing host.** First use the normal upgrade procedure to install a release with updater support. Skip registration if the wizard already installed the updater. Choose **one** command below for a standard Linux systemd installation. Substitute a free local time. In both modes, initial binding uses `[site].timezone` by default, falling back to UTC.

```bash
# Standalone
sudo /opt/cpa-deck/current/bin/python -I -B -m cpa_deck.update_setup \
  --timezone Europe/Paris --time 05:00

# Or standard managed mode
sudo /opt/cpa-deck/managed-current/bin/python -I -B -m cpa_deck.update_setup \
  --managed --time 05:00
```

Registration starts in manual mode. Verify the service, then refresh the console. Expect an active socket and disabled timer with no next run until you enable a daily policy.

```bash
sudo systemctl show cpa-deck-update.socket -p ActiveState -p NConnections
sudo systemctl show cpa-deck-update.timer -p UnitFileState -p ActiveState -p TimersCalendar -p NextElapseUSecRealtime
```

The updater runs outside the service being replaced. It checks the socket peer, running version, confirmation ticket and current grant. Web requests cannot supply commands, credentials, paths, download sources or arbitrary version numbers. Checking releases needs GitHub access. Installation also needs a reachable dependency index. Container images use GHCR.

## Release verification and custom hosts

An external activator is useful for custom service names, configurations, runtime paths or web layouts. It backs up, switches and restores files according to the host layout. Both options use the same UI and release checks. Keep existing bindings until you have tested both installation and failure recovery in isolation.

- Accept stable numeric versions only. Skip prereleases and drafts. Automatic switches stay in the same major series. Offers expire after 24 hours. Recheck the release and assets before downloading. Deck uses its fixed GitHub project ID. It verifies asset SHA-256 values, `SHA256SUMS`, source and wheel contents, RECORD, pinned dependencies and the [compatibility contract](../deploy/update-contract.json). These checks trust the upstream release account and hosting channel. They are not independent publisher signatures. Sites requiring offline approval can keep using [manual verification](OFFLINE_EN.md).
- Built-in activation requires the standard layout, release service unit and protected files. Managed mode also requires the standard static directories with matching assets. Preserve the previous release. The updater takes a private configuration and consistent state backup. Keep independent [offline recovery materials](OFFLINE_EN.md) and protect local bindings separately. Deck activation does not duplicate component ledgers or container images.
- Custom hosts can pass `--config`, `--runtime`, `--hook`, `--binding` and `--state`. Use absolute, root-controlled paths and prepare private parents first. The stable `--runtime` must invoke the active Deck Python environment and requires `--hook`. To bind existing timers, supply `--cpa-timer`, `--keeper-timer` and `--billing-timer` together. Each timer needs a matching service name, one daily calendar and a common effective zone. First confirm that these services only dispatch the corresponding Deck job.
- The external activation program reads one JSON object from standard input. Fields are `schema=1`, `op=activate`, `id`, `current`, `version`, `expected`, `directory` and `hashes`. See the [activation protocol](../cpa_deck/update_install.py). The request directory contains verified release assets, `source` and `wheelhouse`. The activator takes the deployment locks itself, rechecks the current job, permissions, artifacts, idle state and disk capacity, then backs up and switches the installation as a unit. If health checks fail, restore the program, assets and bindings together. Success requires exit code zero and one JSON object up to 4096 bytes with the same `id`, target `version` and the booleans `ok`, `healthy` and `backupVerified` all true. Keep logs and secrets out of this response.
- For versioned managed configurations, the activator can call `cpa_deck.update_setup.rebind_config(binding_path, previous_config, next_config)` under the same deployment locks. Retain both configurations. Identity, service, database and locking settings must match. Reverse the last two arguments to restore the previous pointer. Check the running and exported versions before declaring success.
- **External activation checks.** Call `cpa_deck.update_agent.load(binding_path)` once per process. Before switching, reuse the object for each `authorize(actor)` call to recheck the binding, configuration and grant. Match the running job ID, actor and artifact digest in `state()`. During activation the progress view returns `schedule=None`. Read actual calendars with `effective()` and compare time zone, times and enabled state. After rebinding, load the new version in a fresh process to verify the current grant, job and calendars without claiming the job again.

### Maintenance windows on custom hosts

This applies only to managed hosts with an external activator. Manual installs and existing schedules without a window keep the original protocol.

1. Select manual mode. Verify that the timer is inactive and disabled and no job is in progress or under review. Test activation and rollback. Register the lowercase SHA-256 of the root-controlled executable using `--hook-window-sha256` at setup or `cpa_deck.update_setup.bind_hook_window(binding_path, checksum)` as root on an existing binding. Registration never starts a job. Recheck and register a replacement binary. Pass `None` in manual mode to withdraw the pin.
2. Scheduled installation with a window uses integer `schema=2` and adds integer `switchBy`. Under the deployment locks verify the current grant, executable digest, job ID, `scheduled=true`, upgrade mode, calendars and deadline. For a local owner grant verify the single current owner too. Check again immediately before switching. Never start at or after the Unix deadline or during conflicting work. Once started, finish health checks or rollback safely.
3. Exit zero and return one JSON object. Echo `schema`, `id`, `version` and `switchBy`. For success add `ok=true`, `healthy=true` and `backupVerified=true`. Only when activation demonstrably never started, add `ok=false`, `activated=false` and `reason` of `busy` or `window` instead. No other fields are accepted. A timeout, ambiguous activation or invalid receipt pauses automatic installation for review.
4. A safe skip is final for that day. Deck removes only its own unchanged download directory. The activator must isolate unused staging files so it can retry the same release later. Preserve the running version and all recovery materials. Switch to manual before removing the window or reverting to an older updater. Check the receipts and next trigger.

## Troubleshooting and withdrawal

- **Changed offer.** Select **Check** again and review the new offer. Existing confirmations cannot install different assets. A failed download or verification removes only this attempt's temporary files before handoff. After activation starts, keep recovery materials and inspect the protected receipt if the process exits unexpectedly.
- **No update button.** Verify the global administrator role, local updater binding, last check and version compatibility. Review any local service or asset differences before replacing a release. Retain working rollback files.
- **Failure or disconnection.** Review the latest job in the console and the local systemd result. Default binding and protected receipt paths are `/etc/cpa-deck/update-agent.json` and `/var/lib/cpa-deck-updater/state.json`. Component jobs live in `paths.jobs/maintenance.sqlite3`. Keep them private. Reconcile live versions, backups and health before recovery. Do not replay an unclear job or clear the journal.
- **Schedule mismatch.** Compare effective calendars, `90-cpa-deck-clock.conf` and `clocks.json`. Clock records use `paths.jobs` with all three component timers bound, otherwise the updater state directory. A remaining `clocks.pending` requires reconciliation of both calendar sets and actual files. Do not remove it blindly or submit another change.
- **Registration interruption.** Only unchanged files created in this attempt are eligible for cleanup. Existing directories, other writers or a new receipt require review. Inspect all four units, private paths and ownership before retrying.
- **Return to a previous Deck release.** Pause automatic updates and wait for running tasks. Before returning to a release without updater support, run `sudo systemctl disable --now cpa-deck-update.timer cpa-deck-update.socket` and retain receipts and policies. Restore matching programs and assets via [standalone rollback](UPGRADE_EN.md) or [managed rollback](MANAGED_EN.md). Verify state compatibility and a single trigger per component before resuming operations.
