# Compatibility and shared dashboards

New hosts can use [guided setup](GUIDE_EN.md). Existing hosts should review the adapter and [timer handover](DAILY_EN.md). The separate portal created by the guide listens on loopback. Configure the full gateway and reload mechanism before enabling pool creation.

[Optional maintenance and account resets](MAINTENANCE_EN.md)

[简体中文](COMPATIBILITY.md) · [Standalone](INSTALL_EN.md) · [Managed](MANAGED_EN.md) · [Upgrades](UPGRADE_EN.md)

## Supported integrations

| Component | Integration and reference versions |
| --- | --- |
| Deck | Python 3.11–3.14, systemd, one service process. Standalone state schema 1. Managed mode requires the [host layout](MANAGED_EN.md). Server support is limited to Linux. |
| [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI/blob/main/docs/management-api-v8.md) | Reference version 8.1.31. Writes to `/v8/management/config/access/api-keys` require a strong ETag, If-Match and readback. |
| [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center) | Independently authenticated HTTPS links in standalone. Optional authenticated per-pool proxy in managed mode. |
| [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) | Reference version 1.5.6. Uses keys, sync, concurrency, plans and unbind under the plugin-owned prefix `/v0/management/plugins/cpa-key-billing/*`. Supports `credentials/sync` with just `config_ref` as the reference. Optional read-only access to SQLite `request_events`. |
| [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) | Reference version 2.2.3. Login, cache and logout, using active Codex OAuth identities from `usage_identities`. Password login only. Interactive second factors for Keeper are unsupported. |
| Browser | Modern Chromium at desktop and mobile viewport sizes. Physical phones and Safari require separate testing. |

The minimal deployment needs a CPA management endpoint and Cloudflare Access. Bind to loopback and keep one writer. Deck changes keys through the native CPA API. It does not forward model traffic. Revocation might leave existing connections running.

## CPA v8 endpoints

[Upstream plans](https://github.com/router-for-me/CLIProxyAPI#readme) to retire built-in v0 management endpoints on January 1, 2027 at 00:00 UTC. Deck checks running plugins at `/v8/management/plugins` and reads Billing settings at `/v8/management/config/plugins/configs/cpa-key-billing`. Price refresh reads the client key array from `/v8/management/config/access/api-keys`. The separate `/v8/management/config/api-keys` endpoint lists upstream provider groups.

Keep the routes and resources registered by the plugin itself. Check external maintenance scripts and third-party panels during upgrades. The managed proxy translates only verified equivalents. Older clients that rely on other built-in v0 operations may fail.

## Statistics and quotas

- The ledger supplies currency, recorded cost and pricing source. The 24-hour and 72-hour intervals include their start and exclude the sampling instant, using nanosecond timestamps. Partial cost records are flagged. Unknown costs remain distinct from zero.
- Group by `billing_model` with `upstream_model` as fallback. Missing tables or columns, timeouts, invalid records and grouping limits may make data unavailable. Configured history and retention indicate coverage but cannot prove uninterrupted collection.
- General quota windows follow the cached plan and [shared usage rules](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-shared-usage-limits). Pro variants and Business Premium show the weekly general window. Plus and Business Standard can show both five-hour and weekly windows. A generic Business label alone does not identify Premium. Separate feature windows remain distinct. Deck groups accounts by plan and reports the available sample count.
- Billing defines the budget window. A 30-day period is a fixed interval. Use the native plugin for complex or shared limits. A change to the amount in an existing window retains its ID and anchor. A concurrency limit of zero removes the cap.
- Both views use the [Deck time zone](CONFIGURATION_EN.md#deck-time-zone). Browsers without that zone fall back to labeled UTC. Usage intervals stay absolute.

## Export the dashboards

Standalone already serves the assembled assets. For an existing compatible backend or managed host, run the exporter from the matching release with Python 3.11+. A named time zone needs IANA time zone data.

```bash
python3 tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com \
  --timezone Etc/UTC --timezone-label UTC \
  --access-group "Example Team"
```

`--public-origin` supplies the bare HTTPS public origin for links and previews. `--timezone` sets the initial IANA zone for static pages. The first successful status response supplies the Deck time zone. `--timezone-label` remains for older assets. `--access-group` only changes help text and cannot change Access policy. Keep credentials out of the arguments.

Expect 14 files in `internal/` and three in `public/`. Asset version parameters derive from the combined content. The exporter prints each SHA-256 digest with its relative path. The same commit and settings produce the same export. Keep deployments with real settings private.

Deploy both complete directories together. Retain the previous pair. Protect admin pages, assets, APIs and native proxy paths at both ingress and origin. Never expose the internal tree anonymously.

[Asset assembly](../cpa_deck/assets.py) combines each entry point with a local language runtime and its phrases. The public entry uses common and visitor text only. An explicit `?lang=en` or `?lang=zh` takes precedence over `cpa-deck-language` in same-origin browser storage. The default is Simplified Chinese. No translation service or extra route is needed.

## API contract

The application version, admin UI revision `2.1.0-portal` and public UI revision `2.0.0-portal` change independently. See [routing](../cpa_deck/http.py), [service](../cpa_deck/service.py), [public projection](../cpa_deck/metrics.py) and [synthetic fixtures](../cpa_deck/demo.py).

**Fast compatibility** Version 0.12.0 added the `fast` grant. Tests with CPA 8.1.38 covered strong version checks, conflicts and readback for `PUT /v8/management/config/requests/payload/filter`. The UI checks the capabilities returned by the server and the pool assignment.

| Route | Contract |
| --- | --- |
| `/`, `/admin/`, `/pools/`, `/pools/<slug>/` | Admin root, Site admin, pool selector and workspace with current pool grants. Managed sites must [migrate the admin gateway](MANAGED_EN.md#migrate-the-admin-entry). The workspace uses the internal slug. Public links use the public code. |
| `/account/` | Same-origin **Sign-in security** link to the verified team root with no query parameters. The old `/ops-api/account-security` alias still checks access and origin. |
| `/ops/`, `/ops/pools/`, `/ops/pools/<slug>/` | Old admin pages return 404 without redirecting after the standalone upgrade or the managed gateway switch. Bookmark only the admin root `/`. |
| `GET /ops-pool-api/<slug>/workspace/` | The previous managed gateway uses this document until migration. The new gateway returns 404 without a redirect and serves only the on-demand `upstream.js` and `upstream.css` under this prefix. |
| `GET /ops-access` | `role`, `sessionActor`, `accessMode`, `pools[]`, `canManagePools`, personal `permissions` and `accessRevision`. Each pool has a string ID, slug, name and role. |
| `/ops-api/` and `/ops-pool-api/<slug>/` | Global and scoped API prefixes. The server verifies the active grant and target on every request. |
| `GET status?compact=2` and `GET operations` | Authorized `cliproxyStacks`, sampling time and events. Scoped responses also identify `scope.pool`. |
| `GET latency?pool=…&hours=24` | On demand, for one authorized pool and 24 or 72 hours. `latency` contains availability and aggregate counts with first-token and completion percentiles. No individual events. |
| `GET keys?pool=…` and `GET keys/limits?pool=…` | Pool members, masked keys and versions. Reading budgets and concurrency requires individual limit permission. |
| `POST members/update`, `members/delete`, `keys/create`, `keys/delete`, `keys/rotate`, `keys/limits` | Supply the operation ID and applicable versions. Standalone requires same-origin HTTPS, JSON and `X-Deck-Request: 1`. |
| Standalone `POST members/update` | From 0.13.0, send `expectedVersion` and the local `expectedProfile` captured when editing began. Include the original `alias`, `fullname`, `inactiveSince` (`null` while active), `generatedName` and `linkRequired` (default both flags to `false`). Reopen the form if the profile or recovery state changed. The original confirmed request still returns its receipt. Omit `expectedProfile` in managed mode. |
| `GET/POST keys/template` and `POST operations` | Check the key defaults version. Query a lost issuance or rotation result by its original ID. Readback never repeats the write or reveals a raw key. |
| `POST upstream` and `POST keys/reveal` | Scoped operations and on-demand reveal of one client key. Tests require preview and confirmation. Standalone requires `upstream` and `keys_write` respectively. |
| `POST upstream` with `fast` or `fastSet` | Requires the `fast` grant. When `GET /ops-access` returns `capabilities.fastControl`, read the pool with `fast`. The `fastSet` action accepts only `pool`, `action`, the returned `version` and a Boolean `enabled`. A custom policy has no editable version. On a lost reply read again without resending the change. |
| `GET/POST admins` and `GET/POST pools` | Global prefix only. `admins` supports `Batch` to grant or revoke actions for existing admins against one version. Standalone supports delegated roles and previewing a change to an existing pool before applying it. |
| `POST quota/reset` | Pool prefix only. Both profiles support `banked_reset`. |
| `POST quota/refresh` | Request a Codex quota refresh through Keeper. Standalone requires `keeper_refresh`. Acceptance does not confirm completion. |
| `POST quota/guard` | Standalone requires `quota_guard` and the pool prefix. Auto-pause and resume requires credit protection permission. Immediate recovery also requires permission to enable and disable accounts. |
| `GET/POST /ops-api/maintenance` | Owner only. Both profiles can update Deck with a bound local updater. Managed installations can also enable maintenance for CPA, Keeper and Billing. |
| `/<code>/` and `/ops-public-api/<code>/status?compact=1` | Public host only, GET. Expect `public=true` and one stack with a coarse `poolStatus` in 0.15.0. When the pool hides detailed quota, omit `weeklyQuota` and clear any previous values. Optional `weeklyQuota`, `usageSummary`, `modelUsage`, `keyUsage24h` and `keyUsage72h`. Legacy `keyUsage` remains supported. |

Standalone reports `capabilities.standalone=true` and pool-level `links`, `billing`, `limits`, `writable`, `bankedReset`, `codexLogin`, `upstream`, `keeperRefresh` and `quotaGuard`. Combine these flags with the current operator’s permissions. A pool admin needs confirmed standalone mode or the `deckWorkspace` capability. If neither is available, return to the admin root to recheck access. Managed features can add host metrics, events, pricing, lifecycle tasks, diagnostics and a native proxy. Standalone has no privileged host API.

`portal-native-scope.js` scopes browser paths and storage for a protected proxy. Its public marker has no authentication value. The proxy must check Access, identity, grants and the upstream target, and handle secrets on the server.

The signed-in person's `permissions` apply to every assigned pool. Only the owner can retrieve `profiles`, `basicPermissions`, `permissionOptions` and assignments with `GET /ops-api/admins`. See [access instructions](ACCESS_EN.md#4-assign-and-check-a-pool).

From 0.14.0, effective permissions for active admins include `providerAdd`, `oauth` and `refresh` even for an old empty assignment. Pool scope, availability and feature checks still apply. These three actions belong to `basicPermissions`. Omit them from editable selections. The other four basic actions still depend on the profile or saved grant.

Daily admin, Advanced admin and Pool lead have 1, 9 and 16 adjustable actions respectively. Advanced admin keeps `limits` and adds `deleteMember` and `template`. Both modes include the policy revision in the roster version. Reload stale forms and review changes again after a version conflict (HTTP 409). Upgrading leaves the stored roster intact.

In managed mode the owner can clean up revoked entries only when the response includes `canDeleteRevoked: true`. Send only `action: "Delete"`, `email` and the current roster `version` to `POST /ops-api/admins`. The service rechecks ownership, roster version and explicit revocation. Older servers without this capability get no Delete button. Standalone revocation already removes the entry. Both modes leave Cloudflare unchanged.

- Modern Add and Set clients supply the current roster version and a `profile` of `daily`, `advanced` or `lead`. List distinct selected IDs from the 16 switches in `permissions`. Omit the list for preset defaults or send an empty list for basic actions only. Omitting both fields on Add selects Daily admin.
- Keep an existing `legacy` profile to retain earlier restrictions. Previously read-only admins also gain the three actions above. Legacy Set preserves separately stored historical switches when editing an existing valid assignment. Batch rejects individual changes to those switches. Explicitly select a profile on reassignment. Omit both fields for owner edits and revocation.
- For `Batch` with `profile=adjust`, supply at least one action in `add` or `remove`. An action cannot appear in both arrays. To replace the full preset, set `profile` to `daily`, `advanced` or `lead` and supply two empty arrays. If the version or targets changed, preview the whole batch again.

### Repeat reads and model rankings

Admin clients can send the last `snapshotId` as `since` on the same authenticated route. Reuse the previous stacks only when `unchanged=true`, the ID matches and the identity, role and pool scope are still current. Apply any fresh operations separately. Drop cached views when access changes. A forced refresh requests a full result. Treat a changed `accessRevision` as a signal to recheck access, even on an unchanged snapshot. The server still checks each request.

Both modes use `keyUsage.byMember` for member rankings. Within one pool snapshot, look up each `keyId` in the main directory to obtain its `memberId`. Group only keys with requests for the selected period and model. Unattributable usage counts toward totals only. The legacy per-key format may use `keyUsage.modelIdle` for idle rows. Never infer zeros from an unavailable ledger. Public responses are grouped on the server and omit member and key IDs.

Managed clients use `compact=2&modelRows=summary` for per-model rankings. Each row keeps the key ID, label, history flag and both periods. A period with complete recorded USD costs can use `recordedUsd` alongside requests and success statistics. For other periods and older servers, read the full `money` object.

## Verification boundaries

For 0.13.0, isolated Nginx checks with signed test identities cover the previous, current and wizard-specific admin gateways. Model selection and member interfaces were checked with simulated data. Verify browser redirects, Access sign-in and permissions on the target deployment before rollout.

0.12.0 uses synthetic identities and ledgers to test permissions, resets, manual overrides and failure recovery. Release downloads were checked against official hashes. Setup tests use simulated services. End-to-end installation on a clean live host, real credit redemption, a production rollback and a full reboot remain untested. [Offline verification](OFFLINE_EN.md) complements host-specific health and recovery checks.

The 0.3.0 suite covers Chinese and English, role changes, synthetic writes, mobile layouts, preferences, filters and public ranks. It uses the same deployment format and dependencies as 0.2.0.

Earlier system tests on an isolated Debian 13 x86-64 host with Python 3.13 covered standalone installation, retries, initial failure recovery, upgrades from 0.1.0, rollback, restarts and a cold boot. Managed checks covered separate installation, preflight, compatibility scripts, startup and interrupted diagnostics. A full host cold boot was not repeated for 0.3.0.

Previous component checks covered an empty ledger, disposable keys, synchronization, concurrency, budgets and Keeper cache access. Usage samples, plan combinations, signing keys and credentials used by automated tests are synthetic. Verify your own Access policy, tunnel and panel login. Paid inference, provider enforcement, other architectures and third-party versions require separate validation.
