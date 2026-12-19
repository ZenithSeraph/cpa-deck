# Updates & maintenance

[简体中文](UPDATES.md) · [First run](GUIDE_EN.md) · [Daily jobs and recovery points](DAILY_EN.md) · [Manual upgrades and rollback](UPGRADE_EN.md)

Sign in as a global administrator and open **Global access → Updates & maintenance**. Pool administrators still manage accounts, quotas and keys within their grants. Public usage pages have no maintenance controls.

![Check versions and schedules, with the Keeper release and backups expanded for each pool](images/maintenance-en.png)

## Check before you install

1. Select **Check** next to a component. Review the scope and confirm. Opening this view reads local status. Only an explicit check, an installation or an authorized automatic job needs the release service.
2. Expand **Manage** to see versions, latest backups, next executions and rollback eligibility. A valid backup does not establish that an older program can read the current database.
3. If a compatible release is available, review the version and affected pools before confirming. You can close the page once the task is accepted. If the connection drops, reopen the page to check the receipt before doing anything else. Verify the running version, anonymous Access denial and pool health after a switch. Checking versions does not call paid models.

| Component | Approval covers | What changes |
| --- | --- | --- |
| CPA Deck | This installation | Switch the program and matching assets. Restart Deck only. |
| CLIProxyAPI | All active pools | Switch the shared program once and verify every active pool. |
| Usage Keeper | All active pools | Each pool keeps its database and recovery point. Switch images one at a time. |
| Key Billing | All active pools | Check a ledger copy first, then switch each plugin. The corresponding CPA service may briefly restart. |

Standalone installations can update Deck. Managing CPA, Keeper or Billing requires a managed installation and a compatible adapter. Connecting to the native API alone grants no host control.

## Change a schedule

At the top of the page, choose **Edit schedule**. Pick an IANA time zone and local times. Preview the changes before saving. New times use five-minute steps. Existing seconds remain exact until you change that entry. Changing the zone affects every bound timer. Review actual next runs, especially near daylight saving transitions.

- Start with local off-peak slots about half an hour apart, with Deck last. Adjust the gaps to allow for downloads and snapshots on the actual host. Heavy work shares maintenance locks. Only acquisition of a busy lock is retried, with bounded delays.
- Editing times never enrolls a policy. Approve daily backups and auto-updates separately for each component. Updates alone create no point on a day without an upgrade. With both selected, a verified pre-switch point covers that run. An independent backup is still attempted when a check fails.
- Deck updates start off. Manual mode provides checks and installs from the console. Daily checks show a candidate in the console. Automatic installation also allows switching to a compatible release. Manual mode leaves Deck's timer disabled. A local socket wakes the updater as needed.
- If the timer state and the update mode disagree, check the service and select a mode again under **Manage** for Deck. Viewing the page never starts a timer.
- **Server-managed times** indicates that a compatible schedule binding is missing. A legacy combined timer still works. Follow the [handover procedure](DAILY_EN.md) before binding three separate timers. Keep only one trigger for each component.

**All-pool approval.** Check the complete active set, grants, versions and candidates before any switch. Skip pools already on target. Stop on a missing pool, conflicting release, changed revision or failed verification. If a sequential switch fails, keep completed changes and stop switching the remaining pools. Verify the actual releases in each pool before allowing automatic updates to resume. New pools never inherit previous maintenance grants. A program rollback preserves live databases.

## Connect the local update service

**New installation.** Choose **Deck updates** in [guided setup](GUIDE_EN.md). For on-demand updates select **Manual only**. Selecting component maintenance alone provides a schedule editor. Updating Deck itself still requires explicit approval.

**Existing host.** First use the normal upgrade procedure to install a release with updater support. Skip registration if the wizard already installed the updater. Choose **one** command below for a standard Linux systemd installation. Substitute a free local time. Managed mode uses the site time zone by default.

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

- Accept stable numeric versions only. Skip prereleases and drafts. Automatic switches stay in the same major series. Offers expire after 24 hours. Recheck the release and assets before downloading. Deck uses its fixed GitHub project ID. It verifies asset SHA-256 values, `SHA256SUMS`, source and wheel contents, RECORD, pinned dependencies and the [compatibility contract](../deploy/update-contract.json). These checks trust the upstream release account and hosting channel. They are not independent publisher signatures. Sites requiring offline approval can keep using [manual verification](OFFLINE_EN.md).
- Built-in activation requires the standard layout, release service unit and protected files. Managed mode also requires the standard static directories with matching assets. Preserve the previous release. The updater takes a private configuration and consistent state backup. Keep independent [offline recovery materials](OFFLINE_EN.md) and protect local bindings separately. Deck activation does not duplicate component ledgers or container images.
- Custom hosts can pass `--config`, `--runtime`, `--hook`, `--binding` and `--state`. Use absolute, root-controlled paths and prepare private parents first. The stable `--runtime` must invoke the active Deck Python environment and requires `--hook`. To bind existing timers, supply `--cpa-timer`, `--keeper-timer` and `--billing-timer` together. Each timer needs a matching service name, one daily calendar and a common effective zone. First confirm that these services only dispatch the corresponding Deck job.
- The external activation program reads one JSON object from standard input. Fields are `schema=1`, `op=activate`, `id`, `current`, `version`, `expected`, `directory` and `hashes`. See the [activation protocol](../cpa_deck/update_install.py). The request directory contains verified release assets, `source` and `wheelhouse`. The activator takes the deployment locks itself, rechecks the current job, permissions, artifacts, idle state and disk capacity, then backs up and switches the installation as a unit. If health checks fail, restore the program, assets and bindings together. Success requires exit code zero and one JSON object up to 4096 bytes with the same `id`, target `version` and the booleans `ok`, `healthy` and `backupVerified` all true. Keep logs and secrets out of this response.
- For versioned managed configurations, the activator can call `cpa_deck.update_setup.rebind_config(binding_path, previous_config, next_config)` under the same deployment locks. Retain both configurations. Identity, service, database and locking settings must match. Reverse the last two arguments to restore the previous pointer. Check the running and exported versions before declaring success.

## Troubleshooting and withdrawal

- **No update button.** Verify the global administrator role, local updater binding, last check and version compatibility. Review any local service or asset differences before replacing a release. Retain working rollback files.
- **Failure or disconnection.** Review the latest job in the console and the local systemd result. Default binding and protected receipt paths are `/etc/cpa-deck/update-agent.json` and `/var/lib/cpa-deck-updater/state.json`. Component jobs live in `paths.jobs/maintenance.sqlite3`. Keep them private. Reconcile live versions, backups and health before recovery. Do not replay an unclear job or clear the journal.
- **Schedule mismatch.** Compare effective calendars, `90-cpa-deck-clock.conf` and `clocks.json`. Clock records use `paths.jobs` with all three component timers bound, otherwise the updater state directory. A remaining `clocks.pending` requires reconciliation of both calendar sets and actual files. Do not remove it blindly or submit another change.
- **Registration interruption.** Only unchanged files created in this attempt are eligible for cleanup. Existing directories, other writers or a new receipt require review. Inspect all four units, private paths and ownership before retrying.
- **Return to a previous Deck release.** Pause automatic updates and wait for running tasks. Before returning to a release without updater support, run `sudo systemctl disable --now cpa-deck-update.timer cpa-deck-update.socket` and retain receipts and policies. Restore matching programs and assets via [standalone rollback](UPGRADE_EN.md) or [managed rollback](MANAGED_EN.md). Verify state compatibility and a single trigger per component before resuming operations.
