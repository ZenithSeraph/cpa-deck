# Daily maintenance and recovery points

[中文](DAILY.md) · [First run](GUIDE_EN.md) · [Manual actions and adapter protocol](MAINTENANCE_EN.md)

## Start in the console

[Schedules and maintenance windows](SCHEDULES_EN.md) covers switch deadlines, per-pool results, reference refresh and safe clock edits.

In managed mode open **Site admin → Updates & maintenance**. Only the owner can view and change backup and update policies. Each component decision covers all active pools. Grants and outcomes stay per target. Reconfirm after changing pool membership. New pools never inherit grants. Standalone installations can [update Deck](UPDATES_EN.md) without taking over CPA.

| Target | Daily backup | Automatic upgrade | Guided installation contents |
| --- | --- | --- | --- |
| CPA | All active pools together | One shared program | Binary, configurations, account files, CPAMC pages and service units. Records Billing schemas |
| Usage Keeper | Each active pool | Approve once, roll out sequentially | Image export, Compose, environment and consistent SQLite copy |
| Key Billing | Each active pool | All active pools with verified switching support | Plugin and ledger including committed WAL transactions |

**Enable the backup policy for each component that needs daily coverage.** Updates alone skip backup when there is no change. Upgrading prepares its own verified point, so a separate backup is skipped for that target. A failed check never switches to a stale candidate. An independent backup can still succeed. An uncertain switch suspends updates for review. Manual rollback pauses automatic upgrades for that target.

Points contain sensitive material. Protect their directories and offline copies. They exclude inactive pools, unrelated services, host state, the Deck offline installer, site gateways, Deck settings and its operations databases. Preserve those [settings, records and release materials](UPGRADE_EN.md) separately when updating Deck. Never write an old database over a newer live one. These component actions neither require nor trigger a host-wide snapshot.

## Guided hosts

Selecting maintenance installs a private catalog at `/etc/cpa-deck/releases.json`, a local adapter and three split timers. Choose an IANA zone and local off-peak times. Start with half an hour between jobs. These settings are for first setup. Use [Edit schedule](UPDATES_EN.md) once installed. Editing TOML alone does not change active systemd calendars.

```toml
[site]
timezone = "Europe/Paris"
maintenance_times = { cpa = "03:30:00", keeper = "04:00:00", billing = "04:30:00" }
```

Supply three distinct `HH:MM:SS` values. Split timers use one-second accuracy without jitter. Each target is claimed once per site calendar day. Avoid local times that may be skipped or repeated at daylight saving transitions. `Persistent=true` can catch up after downtime. Jobs share locks. Three short retries are allowed on contention before the unit fails without replaying an action. Inspect the portal, next runs and service results. The commands below use Bash.

Without `maintenance_times` the single `cpa-deck-daily.timer` still runs `maintenance-daily` without a component, by default at 03:30 UTC with up to five minutes of jitter. After changing the time zone or schedule, regenerate or synchronize the timers, reload the units and have Deck read the new configuration. Verify actual calendars and recent claims before crossing a day boundary.

```bash
sudo systemctl list-timers 'cpa-deck-daily-*.timer'
sudo systemctl show cpa-deck-daily-{cpa,keeper,billing}.service -p ActiveState -p Result -p ExecMainStatus
```

**New guided installations.** With component maintenance selected, the bundled adapter uses `channel: "github"`. An explicit or scheduled update check queries the official stable feeds. CPA and Billing use Linux x86-64 release archives and checksum files. Keeper pins the matching platform manifest and image ID. Results expire after 24 hours. Recheck before staging. A different major version, republished candidate, missing digest or conflicting pool versions blocks the switch.

**Existing local catalogs.** Upgrading preserves your current source. A catalog without `channel` continues to use pre-staged releases. A CPA `versions` entry needs the version, its `file` next to the stable link with the link name followed by a hyphen, and its file `sha256`. For Keeper, store the verified local image ID in `sha256` without the `sha256:` prefix. Pin the `linux/amd64` manifest when pulling. Classic engines use its config digest. If the containerd engine returns the platform manifest digest, also set `image_config` to that manifest's config digest in the same format. A multi-platform index ID is unsupported. Set the component's `candidate` to a registered version and retain the current and fallback records, files and images. Test data compatibility in isolation before publishing the catalog atomically. Only newer numeric releases in the same major series can auto-upgrade. No candidate means check only. Sites with a trusted upstream checker can use the adapter protocol below without running a separate upgrade timer.

New Billing catalogs include `verified_switch: true`. Older catalogs without this opt-in support backups only. For local releases, test the candidate plugin and ledger in isolation first. Register its version under `billing.versions` with `file` set to `/etc/cpa-deck/billing-X.Y.Z.so` and its `sha256`. Keep verifiable artifacts for current and fallback versions. A probe must confirm compatibility with a ledger copy at the exact candidate version. A switch replaces only that pool's plugin and verifies the loaded version, digest and health. Automatic upgrades always require a successful fresh check.

## Capacity and reuse

Suggested `retention` defaults follow. The 5 GiB budget is shared across component files. Allow extra staging space. Adjust for database and image sizes, pool count and desired history.

```json
{"keep":3,"limit_bytes":5368709120,"free_bytes":1073741824,"reuse_seconds":21600}
```

- Normally retain three points per target. Under pressure, reclaim the oldest eligible points by recorded creation order. Protect each target's latest verified point, usable rollback source and in-flight points even if this exceeds the normal count. Only indexed points with matching target, contents, manifest and hashes are eligible. Unknown files count toward usage but are left alone. Links and corrupted files do not become reclaimable space.
- Reuse requires identical target, pool mapping, purpose, version, exact program identity and all data fingerprints. A point must be under six hours old and pass full file and component verification. Verification does not extend the creation time. Changes during capture stop the action. Set `reuse_seconds` to zero to disable reuse. A new backup preserves the separate rollback source.
- Stage, verify, flush and plan on the same filesystem. Persist in-flight references before switching. Expire eligible points only after successful activation and health checks. Budget separately for SQLite, WAL and image exports. `capacity` means insufficient safe space. A failed replacement must not cost an existing valid point. `protected` and `review` require investigation.
- Keep `paths.backups/components` private at 0700. Preserve `deck-points.json` and its 32-character point directories including `.deck-manifest.json`. Records identify covered objects, creation time, versions and digests. `latest` and `rollback` are distinct. `pending` means the switch needs verification. Roll back only the program or image, keeping live data. Missing images, a changed environment or a schema signature mismatch can prevent rollback. Check the [rollback requirements](MAINTENANCE_EN.md#check-whether-rollback-is-available).

## Takeover and withdrawal

1. Inventory the existing CPA, Keeper and Billing schedules, updaters, failure notifications, locks, fallback sources and unfinished tasks. Check for host-wide snapshot calls before switching. Keep the old configuration and points. The new adapter must not invoke the old updater, a shared backup or locks already held by Deck.
2. Set `features.maintenance=true`, `features.scheduled_updates=true` and a protected `paths.maintenance_adapter` in the existing managed settings. In isolation, test synthetic changes, failures and rotation. Run the read-only deployment checks. An older adapter without capability flags will not offer schedule controls.
3. Set the site time zone and three times as shown above. Generate units without starting them. Use your real interpreter and configuration. The output directory must be new. Use a stable interpreter path or regenerate when upgrading. Verify the timezone, precision, jitter, missed-run behavior and failure notification wiring. Keep sensitive logs off the browser.
4. **One trigger per component.** Drain and disable previous jobs. Confirm that processes and locks are gone and account for missed runs and jobs already completed that day. Install the three unit pairs or keep the existing calendars and change the service commands to `maintenance-daily cpa`, `maintenance-daily keeper` and `maintenance-daily billing` respectively. Never run an additional all-component timer. Confirm policies per target, then verify versions, health, backups and failures after the first cycle.

```bash
VENV=/opt/cpa-deck/managed-current
CONFIG=/etc/cpa-deck/managed.toml
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" check
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-units /root/deck-units
sudo systemd-analyze verify /root/deck-units/cpa-deck-daily-{cpa,keeper,billing}.{service,timer}
```

Only run this for a split schedule with all old triggers stopped and no same-named units present. Skip it if the guide installed the units or if retaining existing calendars.

```bash
sudo install -m 0644 /root/deck-units/cpa-deck-daily-{cpa,keeper,billing}.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cpa-deck-daily-{cpa,keeper,billing}.timer
```

To withdraw, disable policies first and stop and disable the corresponding timers. Drain services, workers and writes. Verify live versions and data, then restore the old configuration with a single trigger per component. Check its backup dependencies first. Never delete history, clear locks, rewrite live databases or replay uncertain actions.

### Local owner enrollment

Prefer the portal for routine changes. On a trusted host, root can use isolated Python to enroll policies for the unique active owner. This is audited separately and creates no web session. Prepare the inputs in a root-only directory with mode 0600 on both files. Keep credentials and tickets out of logs.

```bash
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-policy preview < request.json
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-policy apply < confirmed.json
```

- `request.json` is a JSON object up to 64 KiB. Supply numeric `schema` 1, `ownerMemberId` from the existing owner and a nonempty `targets` array. Each entry has exactly `component`, `scope`, `updates` and `backups`. Use `cpa` with `all` and `all` to expand `keeper` or `billing` to today’s active pool set. Legacy tooling can list slugs individually. Enabling updates requires every active pool for that component. Both switches must be booleans. List each target once. Omitted targets stay unchanged.
- Verify `targets`, `previous`, `changed` (number of changed targets) and `expires`. For `confirmed.json` add only the returned `ticket` to the original request. It expires in 120 seconds. A new preview replaces the previous one. Preview again after any change to authority, configuration, pool mapping or policy. Expect `ok=true`, `schema=1`, `changed` and exit code 0 on success. Stop and investigate nonzero exits. Enrollment itself runs no component actions.
- For a backup-only first run, prevent other triggers and concurrent policy changes. Confirm `updates=false` on **all** targets of the component and select `backups=true` for the intended targets. Invoke `maintenance-daily <component>`. This consumes the day's claim. Verify exit status, `daily` and the latest successful point before separately authorizing upgrades. The daily command executes any authorized upgrades too.

## Adapter contract

Keep the [existing protocol](MAINTENANCE_EN.md). Optional per-target `status` fields are `automatic: true` (Billing also requires snapshots), `snapshots: true` for independent backups and `latest` with `version, created, verifiedAt, bytes, reused`. Both times are Unix seconds. Preserve original creation time on reuse. Keep `point, pointVersion, backupAt` bound to the actual rollback source. A program-only point cannot certify data protection.

Under the maintenance and pricing locks, run `status → run/check → status` on all targets first. Freeze the reviewed revisions. Run `run/upgrade → status` one pool at a time for pools below the common release. A failed check rules out every switch. Independent authorized backups still run. Each run gets a fresh ID, matched approved revision and full active pool list. Status is local and read-only. Publish a candidate only after a successful check. Recheck artifacts, data and recovery eligibility before switching. Additional reasons include `capacity protected review forbidden candidate_incompatible`. Fail if the switch, expected version or health cannot be verified.

Custom adapters can call [recovery.Store](../cpa_deck/managed/recovery.py) in their own process. Use `writer()` only on a new dedicated component directory. Provide complete state fingerprints, creation and verification callbacks to `capture`. Identities and successors are 64 lowercase hexadecimal characters. For image IDs, validate the `sha256:` prefix and full digest before removing the prefix. Pass `switching=True` for a switch. Call `begin` before and `finish` after read-back. Keep old directories and pointers protected separately until a replacement is verified. The symlink adapter accepts an optional top-level `[recovery]` with a dedicated `directory` and the four budget options above. Each target needs `coverage` and `snapshot_bytes`. The `fingerprint` hook returns a JSON map of all mutable object names to SHA-256 digests. Never mix legacy pointers with the new store.

`paths.jobs/maintenance.sqlite3` contains the action journal, `daily` policies and daily claims. Preserve the operations database and `deck_resets` as well. Stopping the web service does not stop independent jobs. After recovery, verify services, locks, actual versions, recent actions and pending points. An unfinished action older than 990 seconds appears interrupted. That does not prove it did nothing. Unconfirmed daily work pauses for review. Never reset claims or remove files to retry. `daily_audit` records the source and time of policy changes. `daily_preview` stores only the pending proof digest and timestamp.
