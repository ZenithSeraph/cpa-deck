# Managed mode

New hosts can use [guided setup](GUIDE_EN.md). Existing hosts should review the adapter and [timer handover](DAILY_EN.md). The separate portal created by the guide listens on loopback. Configure the full gateway and reload mechanism before enabling pool creation.

[Optional maintenance and account resets](MAINTENANCE_EN.md)

[简体中文](MANAGED.md) · [Overview](../README.md) · [Standalone install](INSTALL_EN.md) · [Shared UI](COMPATIBILITY_EN.md)

**On a clean host, start with the [first-pool installer](SETUP_EN.md)** and leave the registry absent. Use this profile for an existing multi-pool CPA, Billing and Keeper host that needs system-level integration. **The managed service runs as root.** Prefer the standalone profile for basic key management and usage. Both profiles use the same wheel and UI. They have separate settings and state. Keep one writer per pool. Additional capabilities start disabled.

## 1. Check the host

The regular server needs one working pool. The [first-pool installer](SETUP_EN.md) can create it. You need Linux with systemd, glibc, Python 3.11–3.14, Nginx and a dedicated admin hostname protected by Cloudflare Access. The example gateway needs HTTP/2, SSL, `auth_request`, `sub_filter` and `gzip_static`. Operators manage ingress restrictions, certificates, backups, log rotation and third-party components. Back up an existing installation before continuing.

Review [examples/managed.toml](../examples/managed.toml). Set absolute paths under `[paths]`. Preserve the unit name in `site.unit` and existing ports and credentials.

| Area | Requirements |
| --- | --- |
| Hostnames | Use separate `portal_host`, `api_host` and optional `public_host`. Leave the public hostname empty for a private installation. |
| Access | [Use one email group for the team portal and Deck](ACCESS_EN.md#2-protect-the-entire-admin-hostname). Require a passkey or an email PIN plus an authenticator code for the entire admin hostname. Use the team's HTTPS origin without a trailing `/` for `issuer`. Use the admin application's 64-character lowercase hex AUD for `audience`. Require a user identity with email. |
| `paths.config_root/<slug>/config.yaml` | CPA v8, `config-version: 8`, `server.host` set to `127.0.0.1`, `server.port` matching the registry and a nonempty `access.api-keys` list. |
| `paths.data_root/<slug>/` | Accounts under `auths/`, ledger at `billing/key-billing-v1.db` and installed plugin at `plugins/cpa-key-billing.so`. |
| `paths.keeper_root/cpa-usage-keeper-<port>/` | Running Keeper with `.env`, `data/app.db` and `compose.yaml`. The protected environment file provides `CPA_MANAGEMENT_KEY` and `LOGIN_PASSWORD`. Base path is `/cpa-usage-<port>`. |
| Native panels | Provide a trusted, compatible `paths.native_root/<slug>/management.html` before enabling `native`. |
| Permissions | Protect configuration, secrets, proofs, rosters, member files and operation data as root. Use `0600` files and `0700` private directories. Keep checked files and parents free of symlinks and group or world writes. Web server logs may keep their normal ownership. |

Keep `paths.cpa_binary` pointing to the stable executable maintained by your updater. A version symlink is supported for that entry. `paths.jobs` is created when the first pool job is submitted. Set `site.interface` if monitoring a specific network interface.

### Registry

```json
{
  "version": 1,
  "pools": [
    {
      "slug": "spruce",
      "name": "SPRUCE",
      "enabled": true,
      "port": 8317,
      "externalPort": 8787,
      "containerPort": 8327,
      "relayPort": 18317,
      "billingIntroducedAt": "2024-01-01T00:00:00Z",
      "summary": "Example pool"
    }
  ]
}
```

Use a stable 2–20 character lowercase alphanumeric slug starting with a letter. Check the [reserved names](../cpa_deck/managed/pool_registry.py). The display name is its uppercase form. Keep an existing CPA on its port P. P+10 is for Keeper and P+10000 for its local relay to CPA. P+470 is reserved in the registry and checked for conflicts at creation. Keep it private. Avoid collisions with Deck and all other pools. New CPA ports default to 8400–8499. Use `site.new_port_first` and `site.new_port_last` to change the range. The decimal port string identifies historical budgets, operations and pause records. Never renumber or reuse it.

## 2. Stage and check

Verify the publisher, version, source archive, wheel and checksum list from the same release. Work in an empty, trusted directory. Stop on the first failure.

```bash
sha256sum --check SHA256SUMS
tar -xzf cpa-deck-0.15.1.tar.gz
cd cpa-deck-0.15.1
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-managed.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel ../cpa_deck-0.15.1-py3-none-any.whl --managed &&
sudo bash deploy/stage.sh ../cpa_deck-0.15.1-py3-none-any.whl wheelhouse --managed
VENV=/opt/cpa-deck/managed-releases/0.15.1
CONFIG=/etc/cpa-deck/managed.toml
deck_managed() { sudo "$VENV/bin/python" -I -B -m cpa_deck.managed --config "$CONFIG" "$@"; }
```

This stages the managed environment only. Keep the standalone `activate.sh` separate. For a custom configuration path, update `CONFIG`, the unit's `ConditionPathExists` and `ExecStart`, and the compatibility pointer.

**Fresh installation only** — Create the unused directories `/etc/cpa-deck` and `/var/lib/cpa-deck-managed` with restricted permissions. Install your configuration and registry as root with mode `0600`. Check all paths, ports and Access settings. Only initialize if the roster, both proof files, operation database and member files are absent.

```bash
read -r -p 'Access owner email: ' DECK_OWNER
deck_managed init "$DECK_OWNER"
unset DECK_OWNER
deck_managed render-includes /etc/cpa-deck/new-private-includes
```

`init` creates the initial owner and two independent random proofs. `render-includes` creates two Nginx snippets in a new private directory. Install them at `proxy_include` and `portal_include` as root with mode `0600`. The snippets overwrite `X-Ops-Proxy-Proof` and `X-Ops-Portal-Proof` respectively. Never send them to clients or log headers or expanded Nginx configurations. Reuse all existing proof and identity files during upgrades.

```bash
deck_managed pools
deck_managed check
```

Expect `Managed checks passed 0.15.1`. The strict check reads the registry, unique owner, grants, proofs, operation schema, pending writes, pause records and local files for active pools. It does not log in upstream or start and stop accounts. Preserve `quota_guard` and `quota_refresh` when there are existing pauses. Investigate discrepancies without clearing records.

For older releases or extra files, see [offline installation checks](OFFLINE_EN.md).

## 3. Export pages and review the gateway

Export [the matching UI](COMPATIBILITY_EN.md#export-the-dashboards) as a regular user. Omit `--public-origin` for a private site. Install `internal/` and `public/` under `paths.internal_root` and `paths.public_root`, respectively. Give the Web server read access. Keep configuration, secrets and source archives outside static roots.

```bash
.venv/bin/python tools/export_ui.py --output ./exported \
  --public-origin https://usage.example.com --timezone Etc/UTC --timezone-label UTC
deck_managed render-gateway /etc/cpa-deck/new-gateway
```

1. Review the new gateway directory for the API, portal and optional public site. The default bind is loopback. Only `gateway.wildcard=true` permits wildcard API and public listeners. Configure TLS, origin restrictions and the firewall before enabling it.
2. For the full gateway, point the admin Tunnel at the default Nginx portal on `127.0.0.1:18742` with a fixed portal Host and [Access policy](INSTALL_EN.md#2-prepare-cloudflare-access). Keep `127.0.0.1:18741` private to the gateway and approved local maintenance. Overwrite incoming proof and identity headers. Disable admin caching. The wizard’s [private portal](#private-portal-installed-by-the-wizard) listens on `127.0.0.1:18743`.
3. Check `paths.cert_root/<host>/fullchain.pem`, `privkey.pem`, `acme_root`, optional `origin_policy`, both private proof includes and `gzip_config`. The latter must be a valid location snippet and can contain only comments if unused. `gateway.extra_api_routes` accepts [allowlisted routes](../cpa_deck/managed/settings.py).
4. Compare with existing files before installing `gateway_api`, `gateway_portal` and `gateway_public`. Use `deck_managed verify-gateway` for an exact comparison. With `lifecycle` enabled the strict preflight also compares them. Keep lifecycle disabled for a different custom gateway. Run `sudo nginx -t` and reload Nginx only for an approved change.

### Migrate the admin entry

**Fresh installs** use the new gateway. **Existing sites** upgrade Deck and its 17 exported files first, then migrate the admin gateway separately. A program update leaves Nginx untouched. The old entry still works during this transition and editing a pool preserves the installed gateway layout. Reopen old tabs at the admin site's root `/`.

Follow the steps below for the full gateway. If `cpa-deck-portal.service` still serves the admin host on its own, follow [Private portal installed by the wizard](#private-portal-installed-by-the-wizard).

1. Pause pool edits. Check `deck_managed verify-gateway` and any gateway digests pinned by the installer. Back up the admin configuration, registry, permissions, manifests and previous program. Keep independent host access.
2. Use the new release with the **current registry**. Run `deck_managed render-gateway /etc/cpa-deck/preview-portal portal` with an unused destination. This checks all installed files byte for byte, then writes just the candidate for `gateway_portal`. Nothing is installed or reloaded. Skip replacement and reload if the files already match.
3. Review the diff. Check the listener, proofs, admin hostname and native console restrictions. Recheck the registry and original digests. With approval, replace only the admin file, preserving ownership and permissions. Run `deck_managed verify-gateway` and `sudo nginx -t` before a graceful reload. If the installer pins gateway files, approve the changed digest using the site's procedure and verify the complete manifest. Keep the API and public files unchanged.
4. Start at `/`. Expect `/admin/` for the owner, `/pools/<slug>/` for a single assigned pool and `/pools/` for several. Workspaces use the internal slug. Send an unauthenticated loopback GET with the admin Host. Both gateway generations must return 401 for `/`. Check that the old admin pages and workspace document return 404 without a `Location` header. Update monitors that still probe `/ops/` to use `/`. Verify that the on-demand workspace assets `upstream.js` and `upstream.css` still require access to that pool. Denied native consoles, API calls and assets must not redirect to other pages. Check **Sign-in security**, existing public links and the model endpoint.
5. Stop on any discrepancy. Check for intervening edits before restoring the matching admin file and manifest. Verify again and reload if needed. **Before reverting to 0.12.0 or earlier**, render the full set in a new directory using that version's `render-gateway` and the **latest registry**. Take only the admin file and follow the same review and activation procedure. Keep the API, grants and pool data unchanged. Preserve the current public gateway unless the target is 0.10.2 or earlier and the newer crawler rules are active. In that case also follow step 5 under [Crawler rules](#crawler-rules-for-the-public-site) to restore the matching public template separately. Wait for the target version’s full `verify-gateway` to pass before reverting the program and UI.

### Private portal installed by the wizard

Confirm that `cpa-deck-portal.service` uses `/etc/cpa-deck/nginx.conf` on `127.0.0.1:18743` with no public host or pool lifecycle changes enabled. Verify only `/etc/cpa-deck/portal.conf`. There are no model API or public virtual hosts to generate here. Sites converted to the full gateway use the procedure above.

1. Pause admin writes and keep independent host access. Point `deck_managed` at the new program and active configuration as in section 2. Run `deck_managed verify-gateway private`. Back up the current configuration, permissions, registry and digests in a restricted location.
2. Run `deck_managed render-gateway /etc/cpa-deck/preview-private private` with a new directory. Compare the two copies of `portal.conf`. Check the listener, proofs, disabled access log and native console permissions. For byte-identical files, verify the routes and skip replacement and reload.
3. Once the program and matching UI are active, recheck the registry and original digests. With approval, replace only this file, preserving ownership and permissions. Run `deck_managed verify-gateway private` and `sudo /usr/sbin/nginx -t -e stderr -c /etc/cpa-deck/nginx.conf`. After both pass, use `sudo /usr/sbin/nginx -e stderr -c /etc/cpa-deck/nginx.conf -s reload` for a graceful reload of the private master only. Repeat step 4 of the preceding section with the private listener and admin Host, skipping disabled sites. Use section 4 to check the service and installer digests. Skip first-install commands. Leave shared Nginx alone.
4. Before rollback, check for intervening registry and grant changes. Stop if the backup no longer matches and prepare an old template for the latest registry. Restore the approved file and digest. Run the new version's `verify-gateway private` and the syntax check above before reloading. Verify the previous routes before reverting the program and UI together.

### Crawler rules for the public site

With a public site configured, the new template serves `/robots.txt` on the main host and `www`, over HTTP and HTTPS. It accepts GET and HEAD only. GET returns `200 text/plain` with a final newline and no usage addresses.

```text
User-agent: *
Disallow: /
```

**Migrate public rules separately from the admin entry.** `verify-gateway` compares complete files against the current registry and prints each installed digest. A partial migration or an unrelated edit fails verification. Sites without a public host need no additional file.

1. Schedule a separate public gateway change. Pause pool edits and back up the registry, gateway files and permissions. Run `deck_managed render-gateway /etc/cpa-deck/preview-public public` with an unused destination. It produces only the public candidate. Skip the change if the files already match. Otherwise expect only two identical `location = /robots.txt` additions. Stop on any other difference.
2. Check that the registry and file digests still match the preview. With site approval, replace only `gateway_public`, preserving ownership and permissions. Run `deck_managed verify-gateway` and `sudo nginx -t` before a graceful reload. If a check fails, restore the matching pre-change file, protecting any subsequent edits. Verify it again before reloading.
3. Check the origin and visitor-facing responses on both hostnames. Verify the body, HEAD, HTTPS `X-Robots-Tag` and `Cache-Control`. Check existing pages, status requests and certificate challenges. Edge services may [add directives or comments](https://developers.cloudflare.com/bots/additional-configurations/managed-robots-txt/). Inspect the rules visitors receive.
4. If the site installer pins gateway digests, confirm that only the approved public file changed. Update its entry using the site procedure and verify the entire manifest. Keep both digests and use the one matching the active gateway during rollback.
5. Before reverting to 0.10.2 or earlier, render the matching older template against the **latest registry**. Verify the diff removes only these two rules. Restore and verify it as above. Wait for the old gateway check to pass before switching programs. Avoid overwriting newer pool edits with an old backup.

## 4. Start and verify

These commands assume the default paths and an unused service name. Existing operators should use [the upgrade procedure](#upgrades-and-rollback).

```bash
deck_managed check
sudo ln -sT "$VENV" /opt/cpa-deck/managed-current
sudo install -m 0644 "$VENV/cpa-deck-managed.service" /etc/systemd/system/cpa-deck-managed.service
sudo systemctl daemon-reload
sudo systemctl enable --now cpa-deck-managed.service
sudo systemctl is-active cpa-deck-managed.service
curl -fsS http://127.0.0.1:18741/healthz
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18741/ops-access
```

Wait for the loopback service to become ready. Expect `ok=true` from health and HTTP 403 from the anonymous admin check. From outside, a signed-out browser must hit Access. Test the owner and a single-pool administrator. Check both languages, roles, directory, panel links, denied cross-pool access and the next request after revocation. Inspect the public fields as an anonymous visitor. Test writes only in an isolated pool first.

## 5. Enable only the features you need

Recheck and restart Deck after changes under `[features]`. Review the gateway and exported UI when changing hosts, public scope, native entry points or static roots.

| Feature | Effect |
| --- | --- |
| `members`, `administrators` | Edit member profiles or assign pool admins. Only the owner can assign a role and adjust actions separately for each person and pool. The web UI cannot add, replace or disable the owner. [Check legacy grants before upgrading](UPGRADE_EN.md#permissions-and-configuration-during-upgrades). |
| `monitor`, `billing_sync` | Periodic collection and Billing membership synchronization. Sync writes to Billing and needs monitoring. Verify historical memberships and plans first. |
| `keys`, `billing` | Issue and revoke native keys, manage budgets and concurrency. Keys require synchronization. Changing only the amount preserves the current window and reset schedule. Manage complex shared plans in their original system. |
| `native`, `native_write` | Only the owner can use the CPA, Billing and Keeper panels with `native`. Upstream operations in Deck also require `native_write`, which depends on `native`, `keys` and `billing`. |
| `host`, `actions` | Host metrics and predefined global-admin operations. Actions require host metrics. Check Docker, unit names and systemd first. |
| `diagnostics` | Enable API checks using `site.diagnostic_model`. Viewing results and running checks have separate grants. **Running checks may incur charges.** |
| `quota_refresh`, `quota_guard` | Scheduled and manual Codex quota refresh. Auto-pause and resume requires automatic refresh. Enabling this feature keeps existing settings and turns it on for pools without a policy. Manual CPA changes take precedence. |
| `banked_reset` | Enable account-level Codex resets via CPA. Daily admins can check credits by default. Spending one needs an additional grant. Auto-pause and resume is independent. |
| `maintenance` | Owner only. Configure `paths.maintenance_adapter` as described in the [adapter guide](MAINTENANCE_EN.md). |
| `maintenance_checks` | Limited local health endpoints, described below. |
| `prices` | Requires a trusted HTTPS `site.price_source`. Use `deck_managed prices` when unbound. [Dedicated refresh](SCHEDULES_EN.md) uses `price-daily` and rejects the old command. |
| `lifecycle` | Create, edit, enable or disable pools. Requires `host`, `prices` and a private Docker bridge in `site.bridge`. Verify gateways, services and recovery files first. |

In **Pool overview**, the Advanced preset allows viewing this pool's sanitized API check results. The Lead preset also allows running checks. Viewing history makes no model requests. Running checks requires confirmation by the owner or an admin with both **View API check results** and **Run API checks**. Deck reads the catalog with the first client key in the pool. If the catalog is valid and lists the configured model, Deck may send one request each for a regular answer, a streamed answer and a tool call. These requests can use that key’s budget and upstream quota. Check usage if the outcome is uncertain. Older results retain their original checks.

Pool admins can have [independent grants](ACCESS_EN.md#4-assign-and-check-a-pool) in several enabled pools. Deck 0.15.x applies the new Daily preset to active legacy assignments. The owner can [preview and persist the migration](UPGRADE_EN.md#permissions-and-configuration-during-upgrades) separately. The server checks the feature, pool and action on each request.

**Lifecycle prerequisites** include a verified reference pool, trusted plugin and panel files, and a JSON-formatted Keeper `compose.yaml` with `services.keeper.image` pinned to an installed `sha256` image ID. Check Docker Compose, `systemd-run`, `socat`, Nginx, ports, private work paths and names `<slug>.service`, `<slug>-relay.service` and `cpa-usage-keeper-<port>`. New pools receive independent secrets. `gateway.disable_fast` and `filter_image_tools` set new-pool defaults. Existing per-pool settings are retained. Operations check registry versions, gateway changes and concurrent jobs. Applying a change can reload Nginx. Leave this off without a full test host.

### Key budget cycles

Set the [budget cycle](CONFIGURATION_EN.md#key-budget-cycles) in **Members & keys**. By default, each key's first allowed request starts its cycle. For **Aligned**, choose the next reset in the Deck time zone within one period. Each key keeps its own balance. Changing only the amount preserves spending. Changing the mode, period length or recurring reset times clears current spending and preserves billing history.

Budget and concurrency permissions are separate. Bulk edits, changing an existing cycle, aligning resets and removing caps each require the corresponding permission. Defaults apply only to initial issuance. With `members` enabled, an authorized admin can link an unassigned native key to a member in this pool. Each member can have one key per pool. Rotation and reissuance require both issue and revoke permissions. Deck stops if it cannot verify continuity of the old budget and concurrency limit. See [member and key management](ACCESS_EN.md#4-assign-and-check-a-pool).

### Optional summary edit receipts

A deployment with a custom whole-file check may need these receipts. Deck creates no journal by default. To opt in, independently preserve the verified registry and admin roster. Provision `summary-receipts.json` under the private `paths.jobs` directory. The worker's effective user must own both the directory and file. Only the owner may write the directory. Use a regular file with one link, mode 0600 and no symlinks in its path. Start with a JSON object containing only `schema` (integer 1), `baseSha256` and `head` (both set to the lowercase SHA-256 hex digest of the original registry bytes) and an empty `records` array.

A successful edit by the owner can append a receipt only when the exact bytes can be reproduced by changing one pool summary and the gateway is unchanged. Review delegated pool edits and name changes manually. Records contain a job ID, time and digests. They omit the original text, emails and keys. The limits are 1024 records and 1 MiB. If evidence cannot be recorded, a completed edit still stands. Check the directory before retrying.

Keep a trusted starting point, current head and any intermediate originals needed to reconstruct each step independently. The journal establishes internal continuity only. Verify its origin and freshness separately. Review gaps, renames, other field changes and mismatches manually. Receipts leave installation metadata and upgrade checks untouched.

### Extra Codex reset notices

Pages and reset notices follow the confirmed [maintenance time zone](SCHEDULES_EN.md). Without a bound schedule, they use the existing managed `[site].timezone`. Check all next run times when changing it.

**Allow TiboSay lookups** defaults to off in the [setup guide](GUIDE_EN.md). For an existing site, use the [managed configuration and privacy instructions](CONFIGURATION_EN.md#extra-codex-reset-notices). No standalone configuration is needed. Once enabled, pool admins can open **Public page settings** in the sidebar and toggle **Extra Codex reset**. Each pool has one setting for its dashboard and any existing public page.

### Accounts and pool settings

New pools get independent random CPA and Keeper management secrets. Only the owner can open the CPA, Billing and Keeper panels and their proxies. Pool admins open the admin root `/` and work in Deck. Keep management ports private. Standalone links require authentication on the target site.

- In **Pool overview**, copy the base URL beside the pool name. In the sidebar, open **Manage upstreams → Protection and forwarding** for **Auto-pause & resume**. Turning protection on and off requires separate grants. When turning it off, wait for quota recovery or obtain both the account re-enable and immediate recovery grants. Only pool leads can receive the latter. Manually disabled accounts stay disabled.
- [Allow Fast](MAINTENANCE_EN.md#allow-fast) is also under **Protection and forwarding**. The gateway option `disable_fast` sets the starting policy for newly provisioned pools only. Changing a pool in Deck leaves that default and Billing untouched.
- The relay connects Keeper's container to local CPA. Restarting it may briefly interrupt sync. Model requests go directly to the pool's CPA.

### Upstream sign-in

In the sidebar, open **Manage upstreams → Upstream accounts**. Check the pool, select **Add upstream account** and choose a provider. Enable `native` and `native_write` and their dependencies. Once enabled, the owner and every active admin assigned to the pool can add upstream accounts. On standalone sites with only `codex_login` enabled, the button reads **Add Codex account**. Also enable [`upstream`](CONFIGURATION_EN.md#pool-settings) in the same pool to select from all services below.

| Method | CPA providers | How to finish |
| --- | --- | --- |
| Browser callback | Codex, Claude, Antigravity, Devin, Google AI Ultra | Use the new window to sign in. Paste the full local callback URL into the original dialog even if the local page fails to load. Most links last five minutes. Google AI Ultra allows up to ten. |
| Device code | Kimi, Kimi.ai, xAI, GitHub Copilot, Meta | Check or enter the code only on the provider’s site. Approve the account and return to Deck immediately to check the result. No callback is needed. |

These are [CPA 8.1.38’s built-in options](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.38/internal/api/handlers/management/auth_files_v8.go). Availability depends on the installed CPA version, connectivity and account. Choose Kimi or Kimi.ai to match your account. Device codes expire within 30 minutes. Keep authorization links, codes and callbacks private.

**Google AI Ultra** requires the owner to set `client-id`, `client-secret` and `client-version` under `oauth.providers.google-ultra` in the pool’s [CPA configuration](https://github.com/router-for-me/CLIProxyAPI/blob/v8.1.38/config.example.yaml#L1440-L1445). CPA cannot issue a link if any of the three is missing. Paste only the callback URL into Deck. Keep the client settings private.

Deck allows one sign-in at a time per pool. After a reload or disconnect, the same person can choose that provider again to check the status or cancel an unsubmitted request. Deck never redisplays the original link or code. Closing the page does not confirm cancellation. If CPA reports only completion or the outcome is unclear, check the pool’s accounts before trying again. Sign-in does not send a model test.

### Provider keys

1. Select the pool and open **Manage upstreams → Provider keys → Add provider** in the sidebar. Choose the provider and check its endpoint. Keep the suggested group name if applicable. Switching providers clears the entered key and models.
2. Enter the **Provider key** and click **Fetch models**. Under **Models for clients**, select the models to offer. Click a model again to deselect it. Fetching the list sends no inference request and selects nothing. If the catalog is empty or unavailable, use **Enter manually** to type model IDs.
3. **Test an entered key** is optional. Choose **Test field only** before clicking a model, or enter the test model directly. Only **Test → Run test** sends a short model request that may incur charges. Testing leaves the client selection unchanged.
4. Click **Save**, review the endpoint, group and model changes, then **Save changes**.

For existing keys, expand the provider row and check the channel, group number and any visible key suffix. The count shows configured models. Expanding a row makes no provider request.

**Where does a second key go?** Suppose your DeepSeek group already has key A. If key B uses the same endpoint and group defaults, expand the first available row in the group, click **Add key to group**, enter B and confirm. A stays in place. B inherits the group defaults, excluding any models set specifically for A. To configure separate model lists for A and B, create a second group with **Add provider**. Groups do not assign keys to individual clients.

**Models for clients** covers this group in the current pool. Other groups can offer the same model. The catalog may be incomplete. Missing entries stay configured. Access still depends on provider permissions, quotas and price protection. The owner manages lists shared by multiple keys in the native CPA console.

DeepSeek Chat Completions and Codex (Responses) are separate routes. Specify at least one model when creating either group or editing its models. Without an explicit list, CPA may use Codex defaults for DeepSeek Responses. Adding or replacing a key preserves an existing empty configuration. Check that configuration first. Match keys to their actual Zhipu standard, Z.ai, Coding, Moonshot CN, Moonshot Global or Kimi Code endpoint.

| Entry | Model list | Optional test |
| --- | --- | --- |
| DeepSeek, GLM (BigModel or Z.ai), OpenAI, Kimi (including Moonshot), xAI · Chat Completions | Selected provider | Chat Completions |
| Codex, DeepSeek · Codex | OpenAI, DeepSeek | Responses |
| Claude, Gemini | Selected provider | Messages or GenerateContent |
| Upstream account | Models registered in CPA for that account | Billing uses the account's current test model |

Deck matches the CPA family and official API address. A key replacement preserves the selected DeepSeek API, native connection pooling, model aliases and individual settings. For existing Gemini Interactions, Vertex AI, Meta and recognized GLM Coding or Kimi Code groups, you can manage keys as permitted. Direct model lookup and tests are unavailable for these groups. See below for custom addresses and special transports.

All three presets allow fetching models and testing an entered key or a saved credential on supported APIs. This includes formerly read-only admins reset to Daily. Fetching models does not generate content. Review the pool, credential and model before confirming a potentially billable request. You can save without testing. A successful save does not verify model availability.

- All active admins can add provider keys in assigned pools where enabled. Set initial models on creation or append a key to an existing group. Replacing, revealing, deleting and editing existing models each require a [separate permission](ACCESS_EN.md#4-assign-and-check-a-pool).
- Deck uses fixed HTTPS destinations. Custom endpoints, proxies, special headers and shared routing may require the native console. The owner can open the pool's CPA provider page from the notice when connected. Otherwise check the pool's CPA configuration. Provider checks ignore environment proxies and never follow redirects or retry automatically.
- In **Manage upstreams → Upstream accounts**, view an account's models, run a test or manage its note, enabled state and removal as permitted. Only uniquely identified file-backed OAuth accounts qualify. Manually enabling or disabling an automatically paused account also requires credit protection permission. It cannot be tested or deleted while protected. To change priority or strategy, select [Request routing](MAINTENANCE_EN.md#upstreams-and-request-routing) in the same dialog.
- Reload after a configuration conflict. Check the current state before repeating any unconfirmed save or test. These forms target CPA v8 and compatible plugins. Verification uses simulated upstreams and cannot establish live availability.

### Edit a pool

With `lifecycle` enabled, admins with **Edit pool details** can select the edit button beside the name in **Pool overview**. This updates only the current pool's display name and summary. Preview before confirming. Check again after changing pools, editing the draft or changing grants. This action rejects gateway changes. If the installer pins the registry file, follow the host's review and registration procedure after an edit.

Only the owner can change the public code in **Pool management → Edit**. The owner can also edit the name and summary there. The gateway uses the approved host. Ports, internal `slug`, services, grants, keys, stored data and recovery identities stay the same. If the response is lost, refresh and check the job and current pool before taking further action.

Tell clients before changing a code. Once confirmed, the previous `/api/<old-code>/v1` and public usage paths stop accepting new requests **without a redirect period**. Distribute the new Base URL and check the model list, native access and any authorized public page. Only the original pool may reclaim a retired code. Adapt custom gateway checks, deployment and recovery tools for `code`, `displayName` and `retiredCodes` before the first edit. Management routes and grants continue to use `slug`. Review [downgrade requirements](UPGRADE_EN.md) first.

### Publication

Under `[public]` choose either `pools = ["spruce"]` or `all_pools = true`. The latter makes future pools eligible. Each new pool still starts with its public page closed. `models`, `weekly`, `ranking` and `aliases` allow model usage, weekly quota details, rankings and member aliases respectively. Review names and obtain consent before enabling aliases.

**Pool status** follows the same rules on both pages. A successful, nonempty model list gives **Service online**. A confirmed empty pool gives **No upstreams**. A model API 5xx response or a stopped CPA service with a confirmed missing listener gives **Service issue**. When all Codex accounts have reached their limits or have paused for quota, the status is **Codex quota limited**. Without recent service evidence, a ready account can give **Codex likely available**. Insufficient evidence gives **Unknown status**. These estimates cannot guarantee a successful request.

The public page reuses service checks from the last two minutes and existing quota data. It does not probe models. Individual issues with the native admin page, WebSocket setup, usage page, Keeper or relay appear in admin diagnostics. Maintenance and upgrades retain their own checks. Ports, diagnostic details and account identities stay private.

If you can edit **Public page settings**, open them in the sidebar. Choose status, exact weekly quota, counts, plans and usage independently within the site policy. New pools start with quota, counts and plans hidden. Review the preview before publishing, then select **Open public page** and check the result in a signed-out window. Without settings permission, select **View public page** in the sidebar. Hiding rankings hides individual usage. Totals, model breakdowns and costs keep their own visibility settings. Closing the page or hiding rankings clears member limit disclosures.

`minimum` defaults to 1. An explicit value filters weekly samples by plan and limits the counts and plan names shown. Without an explicit value, existing public pools retain the old floor of three samples until an admin first changes the exact weekly quota switch. Rankings combine each member's keys within a pool, separately per model and per 24-hour or 72-hour window. Previously linked usage remains marked as historical after key revocation or member removal. Enabled aliases also apply to historical rows. Review the audience first, since even one member can appear.

### Re-enabling a pool

The `lifecycle` option requires `/usr/bin/python3` 3.11 or later, `nobody:nogroup` and a `/var/cache` mount that allows execution of a temporary CPA copy. The `check` command checks the system interpreter. Before re-enabling a pool, Deck copies the ledger into a private temporary directory and tests that copy with the installed plugin in an isolated network. Allow enough free disk space. If the check fails, the pool stays disabled.

The probe starts a read-only bundle with `-I -S -B`. It uses only the standard library. Keep the release directory private. The system interpreter needs no third-party packages. For `probe-error`, check system Python, systemd isolation, mount options and plugin compatibility. Preserve the original ledger.

## Request history

Open **Pool overview → View details**. With `host` and `monitor` enabled, the existing monitor reads the registered pool's CPA service journal even when the dashboard is closed. It recognizes final POST records for responses, compact responses, chat completions, completions and messages. It never sends a test request. Keep the current journal permissions. An unsupported format, missing access or an incomplete sample limits what Deck can verify.

- Three 5xx responses in five minutes open an incident. Counts cover all recognized responses from the first to the last error, including intervening successes, 429s and 499s. Below a 10% error share the notice has lower severity. Three consecutive 2xx responses confirm recovery. A new burst within five minutes of the last error reopens the same incident. Its new success streak must extend at least five minutes past the last error. Silence or an expired wait cannot confirm recovery.
- Up to 24 incidents with an error in the last day remain visible. An incident that started earlier includes its full counts and carries a label. Backfill never sends alerts for old incidents.
- “Processed up to” shows approximate progress through a batch. “Checked through” shows the upper time bound of a completed read and advances even without traffic. Recovery stays unconfirmed during backfill, catch-up or read failures.
- If successive reads fall behind, Deck prioritizes the latest page. A missing overlap marks a gap. Deck never joins incidents or confirms recovery across a gap.
- Upstream events may include retries. When the sample hits its limit or timestamps are incomplete, the count is a lower bound. An overlap with the gateway sample (up to 100 recent POSTs) or CPA responses does not establish the cause. Keep these counts separate. A 200 stream can still be interrupted.

The monitor reads up to 1,024 rows and 1 MiB per pool per pass. It commits the journal cursor, counters and alert transitions together in the existing private operations database. It stores no request text, addresses, headers or account IDs from the journal. Keep this database private and retain it on rollback. Version 0.6.10 ignores the added `observations` table. The public page receives no incident or timing data.

**Stream timing** reads at most the latest 50,000 Billing events with a client key identifier, only when opened. The report flags a truncated sample. Both modes use indexed, read-only queries and can reuse a result for 20 seconds within a pool and period. Old or unindexed ledgers may lack timings. Each percentile uses the nearest rank among valid samples. See [the usage guide](GUIDE_EN.md#3-verify-and-use-deck).

**Price coverage** reflects the pool's model list at the last check. A paused upstream may shrink it. A protected unpriced model is listed separately. The last valid catalog is stale after 27 hours. Skips and failures do not extend its lifetime. An earlier release may have recorded only the batch time. Price checks do not test inference.

## Maintenance interfaces

Install the [registry entry point](../deploy/compat/pool_registry.py) and [probe entry point](../deploy/compat/management_check.py) in the existing protected directory. Place `deck-runtime.json` alongside them, owned by root with mode `0600`. Use absolute paths, pointing `venv` at the real version directory.

```json
{
  "venv": "/opt/cpa-deck/managed-releases/0.15.1",
  "config": "/etc/cpa-deck/managed.toml"
}
```

- `/usr/bin/python3 -B pool_registry.py [path]` prints active `slug port` pairs in registry order. Exports include `REGISTRY_PATH`, `load_registry`, `validate_registry`, `runtime_registry`, `active_pools`, `plan_change` and `registry_version`. System Python 3.11+ works without activating a virtual environment.
- `/usr/bin/python3 -B management_check.py cpa|billing|keeper [slug]` runs the pinned probe. Confirm credentials before contacting management endpoints. Alternatively use `deck_managed pools` and `deck_managed probe cpa spruce`.
- Direct loopback checks require the correct Host and private `X-Ops-Proxy-Proof` for `GET /ops-api/status?refresh=1`, `GET /ops-api/keys/limits?pool=8317` and `GET /ops-public-api/pools`. Use `site.maintenance_host`, defaulting to the public then API host. Do not send cookies, forwarding headers or browser identities. Health replies omit key lists.
- `POST /_ops/reload-pools` is for local lifecycle tasks with loopback Host including port, the same proof and `X-Ops-Registry-Version`. Keep these internal routes off external gateways.

## Upgrades and rollback

1. Record the release, commit, wheel digest, unit, drop-ins, current link, asset hashes and compatibility pointer. Freeze new writes and scheduled writers. Wait for diagnostics, lifecycle operations and refreshes to finish. Retain independent host access.
2. Privately back up configuration, both proofs, gateway files, registry, admins, members, credentials and operation records. Use a consistent online SQLite backup or a stopped-service snapshot. Preserve pending operations and automatic pauses. Include the verified wheel, dependencies, wrappers and pointer in recovery materials.
3. Stage the new release as in step 2. Preserve the unit name and paths. Skip `init`. Test in isolation, then validate existing state with `check`, `pools`, `verify-gateway` (add `private` for the wizard portal) and the matching UI. Resolve missing fields, dangling grants, owner problems, pending writes and gateway drift before switching.
4. Stop the management unit and confirm the process exited. Switch both static directories and the compatibility pointer. For the default link on one filesystem, use the following commands. Run `systemctl daemon-reload` only for unit changes. Keep custom service isolation.
5. Start Deck and repeat step 4's checks. Compare pool order, limits, quotas, pauses, denied anonymous access and role boundaries. Observe a complete refresh before reopening writes and maintenance. A routine Deck upgrade leaves CPA, Keeper, databases and the host running.
6. If the old admin gateway is still active, [migrate the admin entry](#migrate-the-admin-entry) and verify the routes. A program update completes only the first stage.

```bash
ACTIVE=/opt/cpa-deck/managed-current
OLD=$(sudo readlink -e "$ACTIVE")
printf 'Previous release %s\n' "$OLD"
# Record the old target, stop the unit and check the new release first.
sudo ln -sT "$VENV" "$ACTIVE.next" && sudo mv -T "$ACTIVE.next" "$ACTIVE"
```

**Rollback**. If verification fails, restrict writes. Before reverting to 0.14.0 or earlier, follow the [rollback checks](UPGRADE_EN.md#steps-for-this-upgrade) to protect hidden weekly quota details. In the current version, change every pool's aligned key defaults to **Per key** or remove the default budget. Save and reread each changed template. Existing keys keep their limits.

Before reverting to 0.13.0 or earlier, remove `tibosay` from `[site]` even if set to `false`. Verify the matching configuration digest and check the configuration with the target release. Retain pool preferences. Before returning to 0.12.0 or earlier, restore the compatible admin template and its approved digest using the [full gateway](#migrate-the-admin-entry) or [wizard portal](#private-portal-installed-by-the-wizard) procedure. Verify the old routes first. If the gateway did not change, skip replacement and reload.

Stop the new service. Confirm the previous version reads current state. Restore the recorded target, unit, matching UI and pointer, then start and verify again. For a first migration restore the original launch command and files. Avoid overwriting newer data. A program rollback cannot undo accepted upstream changes.

### Troubleshooting

- Outstanding diagnostics or key writes block deployment checks. After a crash, `serve` can mark interrupted diagnostics while preserving unresolved writes for review in the affected pool. Reconcile CPA, Billing, membership and operation records before resuming.
- For 403, check Access policy, AUD, clock, both proofs, Host, grants and configured features. Keep authentication enabled.
- On upstream 401 or 403, verify credentials before restarting Deck. A 429 uses `Retry-After` or a 60-second fallback. Wait on overload responses. Avoid blind write retries.
- Inspect startup status and local logs privately. For a gateway mismatch, compare freshly rendered output with the managed paths. Check listener scope, routes and options before replacing anything.
