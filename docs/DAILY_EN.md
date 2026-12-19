# Daily maintenance and recovery points

[中文](DAILY.md) · [First run](GUIDE_EN.md) · [Manual actions and adapter protocol](MAINTENANCE_EN.md)

## Use the portal

Under **Maintenance** in managed mode, only global administrators can view and change policies. Confirmation binds the administrator, target, active pools and plan. The guided management option provisions one daily trigger. Each policy starts off. Existing installations should complete the handover below first. Standalone Deck does not own host operations.

| Target | Daily backup | Automatic upgrade | Guided installation contents |
| --- | --- | --- | --- |
| CPA | All active pools together | One shared program | Binary, configurations, account files, CPAMC pages and service units. Records Billing schemas |
| Usage Keeper | Each active pool | Each active pool | Image export, Compose, environment and consistent SQLite copy |
| Key Billing | Each active pool | No automatic upgrades | Plugin and ledger including committed WAL transactions |

**Enable the backup policy for each component that needs daily coverage.** Updates alone skip backup when there is no change. Upgrading prepares its own verified point, so a separate backup is skipped for that target. A failed check never switches to a stale candidate. An independent backup can still succeed. An uncertain switch suspends updates for review. Manual rollback pauses automatic upgrades for that target.

Points contain sensitive material. Protect their directories and offline copies. They exclude inactive pools, unrelated services, host state, the Deck offline installer, site gateways, Deck settings and its operations databases. Preserve those [settings, records and release materials](UPGRADE_EN.md) separately when updating Deck. Never write an old database over a newer live one. These component actions neither require nor trigger a host-wide snapshot.

## Guided hosts

The management option prepares a root-only `/etc/cpa-deck/releases.json`, an adapter and `cpa-deck-daily.timer`. The default runs at 03:30 UTC with up to five minutes of jitter. Adjust the timer for a different schedule. A target is claimed once per UTC day. Lock contention gets three short retries. Continued contention fails the unit without replaying an action. Inspect the global portal and the systemd result.

```bash
sudo systemctl list-timers cpa-deck-daily.timer
sudo systemctl show cpa-deck-daily.service -p ActiveState -p Result -p ExecMainStatus
```

The built-in adapter checks a **local catalog of approved versions** initialized with the first installation. It will not execute an unreviewed Internet release as root. Stage approved candidates through a trusted channel. A CPA `versions` entry needs the version, its `file` next to the stable link with the link name followed by a hyphen, and its file `sha256`. For Keeper, use the verified local image ID without the sha256 prefix. The remote manifest digest is different. Set the component's `candidate` to a registered version and retain the current and fallback records, files and images. Test data compatibility in isolation before publishing the catalog atomically. Only newer numeric releases in the same major series can auto-upgrade. No candidate means check only. Sites with a trusted upstream checker can use the adapter protocol below without running a separate upgrade timer.

## Capacity and reuse

Suggested `retention` defaults follow. The 5 GiB budget is shared across component files. Allow extra staging space. Adjust for database and image sizes, pool count and desired history.

```json
{"keep":3,"limit_bytes":5368709120,"free_bytes":1073741824,"reuse_seconds":21600}
```

- Normally retain three points per target. Under pressure, reclaim the oldest eligible points by recorded creation order. Protect each target's latest verified point, usable rollback source and in-flight points even if this exceeds the normal count. Only indexed points with matching target, contents, manifest and hashes are eligible. Unknown files count toward usage but are left alone. Links and corrupted files do not become reclaimable space.
- Reuse requires identical target, pool mapping, purpose, version, exact program identity and all data fingerprints. A point must be under six hours old and pass full file and component verification. Verification does not extend the creation time. Changes during capture stop the action. Set `reuse_seconds` to zero to disable reuse. A new backup preserves the separate rollback source.
- Stage, verify, flush and plan on the same filesystem. Persist in-flight references before switching. Expire eligible points only after successful activation and health checks. Budget separately for SQLite, WAL and image exports. `capacity` means insufficient safe space. A failed replacement must not cost an existing valid point. `protected` and `review` require investigation.
- Keep `paths.backups/components` private at 0700. Preserve `deck-points.json` and its 32-character point directories including `.deck-manifest.json`. Records identify covered objects, creation time, versions and digests. `latest` and `rollback` are distinct. `pending` means the switch needs verification. Roll back only the program or image, keeping live data. Missing images and changed environments or schemas can prevent rollback.

## Takeover and withdrawal

1. Inventory the existing CPA and Keeper schedules, updaters, failure notifications, locks, fallback sources and unfinished tasks. Check for host-wide snapshot calls before switching. Keep the old configuration and points. The new adapter must not invoke the old updater, a shared backup or locks already held by Deck.
2. Set `features.maintenance=true`, `features.scheduled_updates=true` and a protected `paths.maintenance_adapter` in the existing managed settings. In isolation, test synthetic changes, failures and rotation. Run the read-only deployment checks. An older adapter without capability flags will not offer schedule controls.
3. Generate units without starting them. Use your real interpreter and configuration. The output directory must be new. Use a stable interpreter path or regenerate when upgrading. Verify the timezone, precision, jitter, missed-run behavior and failure notification wiring. Keep sensitive logs off the browser.
4. **One trigger only.** Drain and disable previous CPA and Keeper jobs. Confirm that processes and locks are gone and catch-up runs are accounted for. Avoid repeating work already done that day. Install and enable the new pair or point one existing trigger to the same `maintenance-daily` command. Enable individual targets in the portal. Check versions, health, backups and any failures after the first cycle.

```bash
VENV=/opt/cpa-deck/managed-current
CONFIG=/etc/cpa-deck/managed.toml
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" check
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-units /root/deck-units
sudo systemd-analyze verify /root/deck-units/cpa-deck-daily.{service,timer}
```

Run the following only when the old trigger has stopped and no same-named units exist. Skip this step when the guide already installed the units.

```bash
sudo install -m 0644 /root/deck-units/cpa-deck-daily.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cpa-deck-daily.timer
```

To withdraw, disable portal policies first and stop and disable `cpa-deck-daily.timer`. Drain services, workers and writes. Verify live versions and data, then restore the old configuration and its single trigger. Check its backup dependencies first. Never delete history, clear locks, rewrite live databases or replay uncertain actions.

## Adapter contract

Keep the [existing protocol](MAINTENANCE_EN.md). Optional per-target `status` fields are `automatic: true` for CPA and Keeper, `snapshots: true` for independent backups and `latest` with `version, created, verifiedAt, bytes, reused`. Both times are Unix seconds. Preserve original creation time on reuse. Keep `point, pointVersion, backupAt` bound to the actual rollback source. A program-only point cannot certify data protection.

Under the maintenance and pricing locks, run `status → run/check → status → run/upgrade → status`. Each run gets a fresh ID, current revision and full active pool list. Status is local and read-only. Publish a candidate only after a successful check. Recheck artifacts, data and recovery eligibility before switching. Additional reasons include `capacity protected review forbidden candidate_incompatible`. Fail if the switch, expected version or health cannot be verified.

Custom adapters can call [recovery.Store](../cpa_deck/managed/recovery.py) in their own process. Use `writer()` only on a new dedicated component directory. Provide complete state fingerprints, creation and verification callbacks to `capture`. Identities and successors are 64 lowercase hexadecimal characters. For image IDs, validate the `sha256:` prefix and full digest before removing the prefix. Pass `switching=True` for a switch. Call `begin` before and `finish` after read-back. Keep old directories and pointers protected separately until a replacement is verified. The symlink adapter accepts an optional top-level `[recovery]` with a dedicated `directory` and the four budget options above. Each target needs `coverage` and `snapshot_bytes`. The `fingerprint` hook returns a JSON map of all mutable object names to SHA-256 digests. Never mix legacy pointers with the new store.

`paths.jobs/maintenance.sqlite3` contains the action journal, `daily` policies and daily claims. Preserve the operations database and `deck_resets` as well. Stopping the web service does not stop independent jobs. After recovery, verify services, locks, actual versions, recent actions and pending points. An unfinished action older than 990 seconds appears interrupted. That does not prove it did nothing. Unconfirmed daily work pauses for review. Never reset claims or remove files to retry.
