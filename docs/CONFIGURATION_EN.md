# Standalone configuration

[简体中文](CONFIGURATION.md) · [First install](INSTALL_EN.md) · [Managed profile](MANAGED_EN.md)

Begin with [examples/deck.toml](../examples/deck.toml). The standalone systemd service reads `/etc/cpa-deck/deck.toml`. Use absolute paths. Store credentials, configuration and state outside the release and source trees. The managed service uses a different file.

## Site

| `[site]` field | Meaning |
| --- | --- |
| `admin_host` | Required lowercase DNS name. The only Host allowed on admin routes. |
| `public_host` | Optional, distinct hostname for read-only anonymous routes. |
| `team` | Short Access team name, such as `example-team`. Signing keys and Sign-in security use this team's `cloudflareaccess.com` hostname. [Set up the portal, shared email group and both Deck sign-in methods](ACCESS_EN.md#2-protect-the-entire-admin-hostname) first. |
| `audience` | The 64 lowercase hexadecimal characters of the single admin application's AUD. |
| `state` | Private directory owned by the service user, mode `0700`. Keep `/var/lib/cpa-deck` for the supplied unit. |
| `port` | IPv4 loopback port, default `8740`. Update the ingress when changing it. |
| `timezone` | Optional IANA name such as `Europe/Paris`. Defaults to UTC. A confirmed maintenance time zone takes precedence. |
| `tibosay` | Optional boolean, off by default. Allow Deck to look up extra Codex reset announcements on demand. Each pool controls display separately. |

### Deck time zone

The dashboard, public pages and reset notices share a single time zone. Both setup paths offer this choice even with updates disabled. If a schedule is bound, the owner can change **Deck time zone** under **Updates & maintenance → Scheduled tasks → Edit schedule**. Changing the zone changes the actual run times. Check the next run for each task.

Without a bound schedule, set `timezone = "Europe/Paris"` in `[site]`, validate the configuration and restart Deck. Update any installer-managed configuration digest using the installer's procedure. Changing languages leaves the time zone in place. The offset on each notice reflects daylight saving time on the date of the expected reset. Rolling usage windows, budget cycles and ledger timestamps stay intact.

### Extra Codex reset notices

**On first installation**, select **Allow TiboSay lookups** in the [setup guide](GUIDE_EN.md) on a version that supports it. Both setup paths leave the box unchecked. Deck v0.13.0 and earlier do not recognize this option.

**For existing deployments**, add `tibosay = true` to the active `[site]` section. Remove the line to disable lookups site-wide. After either change, validate the configuration and restart the corresponding Deck service. If an installer tracks the configuration digest, update and verify it through that installer. Public access and permissions stay unchanged.

Once the site opts in, **each pool starts with notices on**. Open **Public page settings** in the sidebar and toggle **Extra Codex reset**. Any admin assigned to the pool can do this. The owner can manage all pools. No separate grant is needed. The change appears on the admin dashboard and any existing public usage page for that pool at the next normal refresh. Visitors have read-only access. Deck keeps each pool's preference and hides all notices while site permission is off.

**Enabled pools share one lookup.** Suppose pools A and B are on and C is off. Admin and public status views for A and B use the same [TiboSay result](https://tibosay.com/cli). Pool C neither displays notices nor triggers a request. Each Deck service process allows one lookup at a time and waits at least 10 minutes after completion before another. A restart clears the announcement cache. The first status response does not wait for TiboSay. A valid notice appears on a later refresh.

Allow the server to reach `https://tibosay.com/api/codex/v1/status`. TiboSay sees the server's outbound IP address. Deck sends no accounts, keys, pool names, usage or visitor data. Usage pages include no source link. Visitors’ browsers make no requests to the feed.

A notice such as **Extra Codex reset　Expected by Dec 31, 20:00 GMT+8** gives the announced deadline in the Deck time zone. Natural resets remain separate. Actual availability may differ. Missing, failed or expired notices stay hidden. Deck ignores prediction scores and never uses notices to refresh quotas, change account status or affect billing.

## Pool settings

Add one `[[pools]]` table per pool. Configure 1–32 pools with at least one enabled. Use distinct ports from 1024 to 65535 and separate credentials, databases, IDs and links for each pool.

| Field | Meaning |
| --- | --- |
| `id` | Required. Start with a lowercase letter. Use lowercase letters, digits and hyphens, up to 36 characters. Grants, profiles, operations and the default billing namespace depend on this stable identifier. |
| `name` | Required admin display name, up to 48 characters. Edit it in this file in standalone mode. In-app pool profile editing requires managed mode. |
| `port` | Required local CPA management port. Compatibility APIs use its decimal string as the pool number. |
| `management_file` | Required file holding the existing plaintext management secret. |
| `enabled` | Initial state at registration, default true. Subsequent state changes in Deck take precedence. |
| `api_url` | Optional HTTPS API base shown with a newly issued key. The path must end in `/v1`. Omit user information, query and fragment. |
| `keys_write` | Default false. Allow issuing, revoking, rotating and revealing client keys by permission. Editing a member profile is independent. |
| `codex_login` | Default false. Allow authorized admins to add Codex accounts via CPA OAuth. Enable `upstream` as well for [other sign-in services](MANAGED_EN.md#upstream-sign-in). Never share or log a callback URL containing a one-time code. |
| `upstream` | Default false. Enable built-in account, [Fast forwarding](MAINTENANCE_EN.md#allow-fast), provider key, model list and test operations. Review CPA and Billing versions and delegated access first. A test may incur charges. |
| `banked_reset` | Default false. Either `resetCheck` or `reset` allows checking available Codex resets for an account. Redeeming one requires `reset`. Uses CPA v8 independently of Billing, Keeper and `keys_write`. See [account resets](MAINTENANCE_EN.md). |
| `billing` | Default false. Read plans and concurrency from the pool's CPA Key Billing plugin. |
| `billing_write` | Default false, requires `billing`. Set a per-key budget of USD 0.01–1,000,000 with up to two decimals or an integer concurrency limit from 0 to 10,000. Key changes synchronize the confirmed nonempty key set and check retained policies. |
| `billing_namespace` | Optional legacy namespace, for example `"8317"`. Defaults to `id`. Deck edits matching exclusive plans only and leaves other plans in place. |
| `ledger` | Optional read-only Billing SQLite path. Usage reads work independently of plugin write permissions. |
| `history_start`, `retention_days` | Set together with `ledger`. Use an RFC 3339 timestamp with offset and 1–3650 days. These describe coverage without deleting data. Omit both when coverage is unknown. |
| `keeper_port`, `keeper_file`, `keeper_db` | Set all three to read the Usage Keeper cache using the local port, existing password file and read-only SQLite database. |
| `keeper_refresh` | Default false. Requires all three Keeper options. When enabled, any active admin of this pool and the site owner can request a manual Codex quota refresh. Keeper updates its cache separately. This leaves scheduling unchanged. |
| `quota_guard` | Default false. Requires `upstream` and `keeper_refresh`. In the sidebar, open **Manage upstreams → Protection and forwarding** and enable [Auto-pause & resume](MAINTENANCE_EN.md#auto-pause--resume) to start scheduled Codex quota checks. |
| `keeper_base_path` | Optional Keeper `APP_BASE_PATH`, e.g. `"/usage"`. Defaults to the root. Omit the host, `/api/v1` suffix and query string. Without an eligible Codex account, Deck reads the database without attempting a Keeper login. |

**Pool grants** are configured separately in **Admin permissions**. These switches control feature availability. Choosing Advanced admin in one pool leaves that person's other assignments unchanged. In-app diagnostics and pool profile editing require managed mode. See [Assign and check a pool](ACCESS_EN.md#4-assign-and-check-a-pool).

**Disabling a pool** hides it and blocks access through Deck. Existing CPA clients, panels and plugins continue running. Deck retains assignments and resumes the saved per-pool grants when you enable it again. After an upgrade to 0.15.x, legacy admins assigned exclusively to disabled pools transition to Daily admin on reactivation. To retire a pool permanently, revoke its grants, reconcile pending changes and then remove its configuration. Do not reuse the ID.

## Existing credentials

Prefer separate random credentials. By default each file holds a single line with 16–4096 visible ASCII characters, no spaces and at least eight distinct characters. Use `sudo python3 -I deploy/credential.py spruce.keeper` to create a Keeper password file. The helper refuses to overwrite an existing file.

Only when connecting a legacy service that cannot meet those rules, set `legacy_credentials = true` in its own pool table. This accepts a nonempty single line of printable ASCII up to 4096 bytes. It leaves upstream passwords, Access, file permission checks and role checks unchanged. Turn it off after rotation.

## Native panels

Add any subset of these links inside the matching pool before starting the next pool.

```toml
[pools.links]
CPAMC = "https://panel.example.com/management.html"
Billing = "https://panel.example.com/management.html#/plugin-pages/cpa-key-billing/0"
Keeper = "https://keeper.example.com/"
```

Use HTTPS DNS addresses and simple paths. Credentials, queries, path traversal and arbitrary fragments are rejected. The Billing plugin route shown above is the allowed fragment. Each destination must enforce its own login and pool permissions. When revoking access, also check the panel sessions and Access policy.

## Public usage

Public access starts disabled. Configure `public_host = "usage.example.com"` under `[site]` and choose which pools to publish. Put the following in a pool table **before** `[pools.links]`.

```toml
ledger = "/var/lib/example-billing/ledger.db"
public_slug = "demo"
public_name = "Example"
public_models = ["example-lite", "example-pro"]
public_quota = false
public_ranking = false
```

- Set both `public_slug` and `public_name`. The slug follows the pool ID rules and may differ from it. Provide a ledger or explicitly enable weekly quotas with Keeper.
- A ledger supplies pool totals for requests, failures, tokens and historical charges. `public_models` limits the named breakdowns. Totals still include all models. The summary, models, rankings and charges have separate switches. Hiding charges orders the rankings by request count.
- When shown, **Pool status** uses the same criteria on both pages. Standalone mode uses available quota samples. A ready account gives **Codex likely available**. If every account has a current sample showing a limit, the status is **Codex quota limited**. Insufficient evidence gives **Unknown status**. Access to the management API alone cannot confirm model availability.
- `public_quota = true` allows separate choices for estimated weekly quota, account counts and plan names. **Show exact weekly quota** displays one weighted percentage. All three choices start off for new pools. Existing public pools retain the old sample floor until the first change to the weekly switch. A single eligible account can then determine the percentage.
- `public_ranking = true` allows pools to publish usage rankings. When enabled, rankings group usage by member within each pool, period and model, even for one member. Attributable usage of revoked keys remains visible as historical usage within the window. Unmatched records count toward totals only.
- `public_aliases = true` requires rankings. It permits published aliases, including historical ones. Leave it off for temporary numbers.
- The public response omits full names, account identities, raw keys, key identifiers, management links and private diagnostics. Check the aliases for private information. Even anonymized totals can reveal individual behavior in a small group.

**How the pool estimate works**

Deck multiplies the weekly percentage left on each eligible account by its estimated plan weight, then divides the sum by the total weight. Plus, Pro 100, Pro 200 and Pro 500 carry weights of 1, 10, 20 and 50 respectively. For example, a Plus account with 100% left and a Pro 200 account with 20% left give about 23.8% overall. These weights are only for display. They cannot predict an exact token allowance or balance.

An exhausted week contributes zero. Missing, expired or conflicting samples and tiers with no known weight are skipped. The bar marks partial coverage and shows no percentage without a usable weekly window. A five-hour limit is assessed separately.

Open **Public page settings** in the sidebar. New pools preselect the allowed status and usage sections. Review the preview first. The owner or an admin with **Enable or disable the public page** can then allow anonymous access. Turning off **Usage ranking** hides individual usage. Totals, model breakdowns and costs keep their own visibility settings. Closing the page or hiding rankings clears member limit disclosures. Review and enable them individually after reopening.

In a signed-out window, open `https://usage.example.com/demo/?lang=en` using your hostname. Visitors read usage and quota snapshots without triggering model requests or quota refreshes. With extra reset notices enabled, a status read can start a shared server-side forecast lookup. Expect 503 until the first snapshot or when it is older than 120 seconds. Check that both `/ops-access` and `/admin/app.js` return 404 on the public host. On that host, `/<team>/` may show only an enabled public page.

## Read-only databases

Grant only directory traversal and read access to necessary files. For WAL databases, check the existing `-wal` and `-shm` files and review permissions after rotation. Avoid copying an active main file alone. If stable read access is impractical, use a restricted, consistent SQLite backup with a defined refresh interval. Assess the other sensitive columns in a Keeper database before granting file access.

## Apply changes

Back up working configuration and secrets first. Close affected ingress routes before changing hosts, policies or publication. Run each command only if the previous step succeeded.

```bash
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck check
sudo systemctl restart cpa-deck
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

systemd may report active before the socket accepts connections. If needed, confirm process status, wait briefly and rerun the local `verify`. Configure Cloudflare separately.

## Key budget cycles

In either deployment mode, open **Members & keys**. Each key has its own budget and spending. Choose a fixed interval of 24 hours, 7 days or 30 days.

- **Per key** (default). The first allowed request starts the cycle. After it expires, the next allowed request starts a new cycle.
- **Aligned** requires a [compatible Billing plugin](COMPATIBILITY_EN.md). Choose a future reset date and time within one period using the [Deck time zone](#deck-time-zone). The first cycle runs from activation to that reset and may be shorter. Subsequent resets follow a fixed interval in seconds. Avoid skipped or repeated times during daylight saving transitions. The local reset hour may shift when the clocks change.

For example, suppose the first request on a 24-hour budget is allowed at 10:00 today and the next at 11:00 tomorrow. With **Per key**, the new cycle starts at 11:00 tomorrow. With **Aligned** set to 10:00 tomorrow, the budget resets at 10:00 and every 24 hours thereafter, regardless of when the key is used.

For one key, open **Limits → Reset schedule**. Changing only the amount preserves spending and the current end time. Choosing another point on the same repeating schedule also preserves them. **Changing the reset mode, period length or recurring reset times clears spending for the current cycle.** Removing and re-enabling a budget also starts fresh. Billing history stays intact.

For a first per-key budget, select a period length. Changing an existing cycle or aligning reset times requires the additional cycle permission. Removing a budget or concurrency limit requires the corresponding extra permission.

In **Bulk limits**, select up to 50 members in this pool, each with one linked key. **Change period only** keeps each amount and skips keys without budgets. To keep resets in sync, use the same period length and aligned reset time. Review changes, usage resets and skipped keys before confirming. Deck saves one change at a time and stops on a conflict or uncertain result. Completed changes stay in effect. [Check pending operations](UPGRADE_EN.md#unconfirmed-operations) by their original IDs without resubmitting. Preview any remaining changes again.

**Key defaults** apply only to first issuance in this pool. If the saved reset date has passed, Deck advances it by whole periods to the next scheduled reset. Authorized issuers can adjust **Limits for this key** without changing the defaults. Rotation and reissuance skip the template. Billing cannot transfer spending or in-flight requests between keys. Deck stops replacement if a prior plan or limit remains, or the old records cannot be verified.

## Upstream recovery

A 429 triggers a temporary delay of about 60 seconds. A 401 or 403 stops further attempts by that client for the lifetime of the Deck process. Check credentials, lockout policy and remaining attempts before restarting Deck. Never loop over `probe`.

Issuing or revoking keys and editing Billing limits require a strong CPA ETag, even if only `billing_write` is enabled. Refresh after a version conflict. Avoid concurrent edits through multiple panels because CPA and Billing have separate transactions. If a write needs review, follow the [reconciliation steps](UPGRADE_EN.md#unconfirmed-operations) before retrying.

If `probe` reports a readable Keeper database but an unverified cache login, there are no eligible accounts yet. Check cache access in the overview after adding the first account.
