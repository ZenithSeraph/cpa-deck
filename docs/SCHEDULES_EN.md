# Schedules and maintenance windows

[中文](SCHEDULES.md) · [Updates & maintenance](UPDATES_EN.md) · [Backups and upgrades](DAILY_EN.md)

The **owner** can open **Updates & maintenance → Scheduled tasks → Edit schedule** to select the Deck time zone, times and optional window. Preview your changes and verify the next dates after saving. Editing a clock never grants automatic installation. The preset for a disabled Deck timer can overlap a running timer. Choose a distinct time before enabling it. The dashboard, public usage pages and notices adopt the confirmed time zone on their next status read.

## When a task can start

- Managed sites use bound, separate timers. New or edited times use five-minute local steps. Untouched times keep their seconds. Changing timezone affects all bound calendars. [Migrate an old combined timer](DAILY_EN.md) first.
- A window can span midnight. Leave it blank for the existing behavior. It applies only to scheduled work controlled by Deck. Arrange manual actions and external schedules separately.
- **Actual start time plus the remaining budget must be earlier than the closing time.** Preview rejects schedules that cannot fit. Runtime checks use the actual clock, so lock contention, downloads and earlier pools consume available time. Leave headroom for daylight saving changes and dispatch delays.
- Generated split timers use one-second accuracy, no randomized delay and no boot catch-up. Expensive tasks share maintenance and pricing locks. A component retries a busy lock only a limited number of times before claiming work. Switches in progress finish safely. The budget cannot guarantee a particular finish time.

This example has two pools needing upgrades and Deck updates set to manual. Measure image downloads, database backups and health checks on your host. The example allows five extra minutes for prices.

```toml
# Merge these keys into the existing [site] table.
timezone = "Etc/UTC"
maintenance_times = { cpa = "02:05:00", keeper = "02:35:00", billing = "03:05:00" }
maintenance_window = "02:00-04:00"
maintenance_minutes = { cpa = 15, keeper = 10, billing = 10, prices = 10, deck = 15 }
```

| Target | Default reserve | Must start before, in this example |
| --- | --- | --- |
| CPA | 15 minutes total | 03:45 |
| Keeper and Billing | 10 minutes per pool for each component | 03:40 with two remaining, 03:50 with one |
| Reference prices | 5 minutes total | 03:50 with the extra reserve. Try 03:35. |
| Deck | 15 minutes total | No schedule in manual mode |

Use whole minutes from 1 to 180. Saved clocks and windows take precedence over initial settings. If a switch cannot fit, a separately authorized backup can still run with sufficient time. Open **Manage** to review checks, upgrades and backups by pool. A verified pre-upgrade recovery point can satisfy that day's backup. If the wave stopped after a partial upgrade, check versions and receipts before reauthorizing. Daily backup coverage is marked overdue after 27 hours without an effective point. Retiming does not replay a claimed day.

Custom component adapters must advertise `timeGuard=true` per target. Immediately before the first step that may interrupt service, check `switchBy` on scheduled upgrades. This Unix timestamp already deducts the budgets of this and subsequent targets. At or after the cutoff return `{"ok":false,"reason":"window"}` before switching. The original nine-field request remains unchanged without a window. External Deck activators need [verified and registered window support](UPDATES_EN.md) for scheduled installs within a window. Manual installation and scheduled checks remain available without it.

## Reading the latest run

**Automatic tasks** shows the most recently opened maintenance window in the site timezone. Overnight windows use their opening date. Only jobs scheduled by Deck count. A job first enabled after its scheduled time counts from the next window. While work is incomplete, the summary shows when the last task ended. When all jobs succeed, it shows how early or late they finished. It reports no component updates only when the checks support that conclusion.

Expand a component to see checks, backups and upgrades by pool. Elapsed time starts when work is claimed or a job is created. It excludes earlier lock waits and gaps between scheduled jobs. It does not measure downtime. A timer activation, a manual refresh or an earlier success cannot stand in for a scheduled result. After the window closes, missing results are marked as unconfirmed.

If an admin already requested a manual price refresh that day, the timer records a skip when it runs. The manual result remains visible. Repeated dispatches preserve an existing scheduled result. If a lock wait, preflight or earlier component runs past local midnight, unclaimed work skips that turn and leaves the new day's slot available. Work already claimed finishes safely under the original window rules.

## Billing reference prices

This permission is independent of plugin updates. It works on days without a release. A new host can opt in during setup. Existing schedules remain external until takeover. Deck can display existing receipts read-only. Controls require a verified, unique entry point.

1. Confirm the active Billing plugin, reference source, USD currency and blocking of unpriced calls. Retain custom rates and original units. For takeover enable `maintenance`, `scheduled_updates` and `prices` in `[features]`. Define the three `maintenance_times` in `[site]` and add the price fields below.
2. Follow [Daily maintenance](DAILY_EN.md) to render `maintenance-units` into a new private directory. Review and install only missing units. Check `cpa-deck-prices.service` and its matching timer. Require one `oneshot` command with the bound interpreter and configuration, exactly one matching trigger and no extra start commands. Do not nest an existing locking script.
3. Wait for old work to finish. Preserve the entry point, schedule and receipts. Check for catch-up and stop the old trigger before enabling the new price timer. Verify `systemctl list-timers --all` and the next time in Deck. If the old job already ran today, wait until the new time passes before granting daily execution. Never manufacture a claim. Review all units included in upgrades and rollback.
4. Verify the first result. To withdraw, pause daily refresh in Deck, wait for idle and disable the new trigger. Restore the matching configuration, clocks and original service together. Verify a single effective entry point and its next date. Keep receipts and avoid dispatching twice in one day.

```toml
price_unit = "cpa-deck-prices"
price_time = "03:35:00"
price_source = "https://models.dev/catalog.json"
```

Each pool receives one native refresh followed by readback. Deck does not run inference, change custom rates, recalculate old charges, restart CPA or add a backup. Lock contention returns 75. Native work is bounded to 195 seconds and the generated price service to 300 seconds. A confirmed manual refresh also claims the day for scheduling. Revocation, a changed target set or window expiry stops further refreshes. Each pool keeps its own last valid timestamp.

Coverage counts **currently advertised models**. A paused upstream can shrink the list. Protected missing prices appear only in details. Unknown counts show `—`. Currency, protection or readback errors are failures. Catalogs older than 27 hours are stale. An earlier valid catalog is not proof of success today.

## Local handover on an already bound host

The `maintenance-schedule` command lets root on a managed Linux host act for the single active registered owner with an existing split timer binding. The owner can also use the web interface. The command creates no login session and cannot install a release immediately, change the timezone or grant component upgrades.

Starting in 0.6.5, each of Deck's two settings has its own preview and confirmation. Use the same `schema` and `ownerMemberId` but replace `timing` and `prices` with one `deck` field. First use `"deck":{"at":"02:20"}` to change the preset alone, choosing a suitable local five-minute slot. Then use a fresh ticket for `"deck":{"mode":"upgrade"}`. The other modes are `check` for checks only and `manual` to stop scheduling. A clock edit never grants installation. A disabled updater must first be enabled in the console. The updater rechecks authorization on scheduled runs. Old price receipts without a source count only when the same local job ID confirms the source, status and times.

Wait for idle tasks and verify the running release, configuration and binding. To reuse an existing price timer, keep its name and current time and install the matching generated `price-daily` service command. Set `price_time` to the actual original time, including seconds. The agent discovers it without adding `prices` to the binding. Retire the old executor before proceeding. Switch and restore the service interpreter and config with each release. If the old task ran today, authorize the new one only after both times have passed.

Use private files with mode 0600. Replace the example `ownerMemberId` with the ID from the administrator roster. Supply `timing` or `prices` or both. Include just the clocks to change under `times`. Omitted clocks keep their seconds. Keep `timezone` equal to the live timezone. Omit `window` to keep it or use an empty string to clear it. The optional `prices` boolean controls only reference refresh. A request with `prices` set to `false` and no `timing` can withdraw the grant even if the service is unavailable.

```json
{"schema":1,"ownerMemberId":"member-00000000000000000000000000000000","timing":{"timezone":"Etc/UTC","times":{"cpa":"02:05","keeper":"02:35","billing":"03:05","prices":"03:35"},"window":"02:00-04:00"},"prices":true}
```

```sh
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-schedule preview "$BINDING" < request.json
# Review the preview. Add its ticket to the original request in confirmed.json.
sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" maintenance-schedule apply "$BINDING" < confirmed.json
```

Use the active protected updater binding for `BINDING`. Preview is read-only. Review `previous`, `proposed`, `pools`, `deckActive` and `changed`. Skip confirmation if nothing changes. Tickets last 120 seconds. Keep them out of logs and chat. On `ok=true`, verify the full next dates, unique triggers, grants, invocation counts and daily claims. Check for leftover guards or `clocks.pending`. The audit source is `local-root`. Preview again after any change. Investigate a `review` response before retrying.

### Lock waits and price sources

Scheduled components with a window wait up to 300 seconds. Other component schedules and reference refresh wait up to 50 seconds. Both locks share the budget. Each failed attempt releases any partial locks. A new date or changed schedule stops the dispatch. A missed lock leaves `<component>-skip.json` without a claim, a new backup or any change to today's completed results. Started operations are never retried automatically. A first catalog still missing 27 hours after enrollment is also overdue.

Refresh only updates the native Billing reference catalog. Check the configured source and actual matches. A rate may belong to a different provider than expected. Existing custom prices keep priority. Save them and test removal in isolation before changing anything. An unmatched model may become unavailable and future charges may change. Deck does not delete or rewrite those prices.

## Interrupted edits

`Persistent=false` alone does not prevent an elapsed calendar from firing on reload. Edits require `systemctl`, JSON-capable `busctl` and the system bus. Deck checks for idle services, adds temporary negative conditions and verifies that they are loaded before changing calendars. Both commit and rollback check invocation IDs, actual process start times and the next date before lifting protection. Retry later if a trigger is imminent.

On a review warning stop editing. Preserve `clocks.json`, `clocks.pending`, `maintenance.sqlite3`, `prices.json` and optional `prices-skip.json` under `paths.jobs`. A Deck-only binding uses the updater state directory for its clocks. Inspect timer override `90-cpa-deck-clock.conf` and `/run/systemd/system/<unit>.service.d/zz-cpa-deck-retime.conf`. While protected, compare the original calendars, timezone, receipts and trigger history. Restore consistent files and accurate future dates. Verify idle services and no extra invocations before removing only this operation's temporary conditions. Reload, recheck the next dates and only then resolve the pending marker. Do not reset other conditions, rewrite trigger history or reboot to clear an unverified change.
