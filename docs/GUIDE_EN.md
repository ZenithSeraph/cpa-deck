# First run

[中文](GUIDE.md) · [Domains and permissions](ACCESS_EN.md) · [Upgrade an existing Deck](UPGRADE_EN.md)

**First install only.** Use a fresh root-owned directory. For the [local demo](../README.md#try-it-on-linux), keep the exact Host `127.0.0.1:8741` even when forwarding the port. The demo bypasses authentication.

![Choose a new host or an existing CPA](images/setup-en.png)

| Choice | What gets installed | What stays under your control |
| --- | --- | --- |
| Existing CPA | Unprivileged Deck, one pool with read-only defaults and a single owner | Keeps local CPA v8, keys, accounts, services and gateway. Add-ons are optional. |
| New host | Managed Deck, CPA, CPAMC, Billing, Keeper, a local relay and a dedicated portal | Opt in to management writes and the daily trigger. Provide your own domains, TLS and upstream accounts |

## 1. Establish a trusted entry

1. **Both paths** require Linux, Python 3.11–3.14 with venv, CA certificates, time zone data, systemd, bash, flock, runuser and user management tools. Run setup as root. For an existing CPA v8, verify the local port and management key first.
2. **New host** also requires Linux x86-64, Docker Engine, Compose 2.30+, socat, Nginx with auth_request, gzip_static, sub and `-e` support, and the www-data user. The defaults target a Debian-style layout. Use a private IPv4 Docker bridge and isolate untrusted containers. Allow access to PyPI, GitHub, GHCR and the Access public keys as needed. See [first-pool details](SETUP_EN.md) for ports.
3. Follow [Deck's recommended Cloudflare Access setup](ACCESS_EN.md#2-protect-the-entire-admin-hostname). Start with just the owner in the shared email group. Enroll an authenticator in the portal. Protect the entire admin hostname with a passkey or an email PIN plus an authenticator code. Point the Tunnel temporarily to `http://127.0.0.1:18742`. Preserve Host, forwarded HTTPS and the Access JWT. Keep the origin private and disable bypass rules.
4. Use a trusted, clean extraction separate from the demo. The launcher rejects links and checks root ownership and write permissions on the tree and its parents. Shared directories such as `/tmp` fail this check.

**Release files (recommended)**

Verify the source tarball, wheel and `SHA256SUMS` from [one release](https://github.com/ZenithSeraph/cpa-deck/releases/latest) in the same directory.

```bash
sha256sum --check SHA256SUMS &&
tar -xzf cpa-deck-0.15.5.tar.gz &&
cd cpa-deck-0.15.5 &&
python3 -I -B tools/first_run.py
```

<details>
<summary>Alternative · build from a GitHub source ZIP</summary>

Verify the commit before running as root. This example uses the main branch ZIP. Prefer a fixed revision for deployment.

```bash
umask 077 &&
unzip -q cpa-deck-main.zip &&
cd cpa-deck-main &&
python3 -I -B tools/first_run.py --source
```

Source mode builds with pinned dependencies. It requires neither Git nor the release assets. Failed release verification stops the launcher.

</details>

**Open the wizard**

In the terminal, enter the admin hostname, team slug, application AUD and sole owner email. Sign in as that owner at `/ops/setup/?lang=en`. Keep the launcher running. The session expires after 15 minutes. Each step has a two-minute confirmation. Review expired forms again before confirming. Setup creates no default login.

[Deck updates](UPDATES_EN.md) default to off. Both paths support manual updates, daily checks or automatic installation when enabled.

**Optional Codex notices**

Check **Deck time zone** on either setup path, even if updates are off. It applies to the dashboard, public pages, reset notices and scheduled tasks. See [changing your time zone](CONFIGURATION_EN.md#deck-time-zone) for existing sites.

**Allow TiboSay lookups** is unchecked for both new installations and connections to existing CPA instances. If selected, the server looks up public announcements on demand. TiboSay sees its outbound IP. Each pool starts with notices on and its admins can turn them off. Go back to revise your choice before confirming. See [frequency and privacy](CONFIGURATION_EN.md#extra-codex-reset-notices).

## 2A. Existing CPA

1. Choose **Connect an existing CPA** and set a pool ID such as `spruce`. Deselect missing add-ons. Setup installs no plugins on this path.
2. Optional Codex sign-in lets the owner and assigned admins add accounts to this pool. Key writes, resets and host access stay off.
3. After confirmation, enter the local CPA port and management key in the terminal. Deck reads the v8 key list once. Authentication failure stops setup.
4. Billing requires an active plugin. For Keeper, supply its port, optional `APP_BASE_PATH` (e.g. `8080/usage`) and password. Use `SKIP` to omit an add-on.
5. Enter absolute SQLite paths. Deck checks read access and schema as the service user. Skipping the ledger retains Billing limits. Skipping the Keeper database drops that connection.
6. Point the Tunnel at `http://127.0.0.1:8740`. Verify connections in **Pool overview**. Key management and Banked Reset require separate `keys_write` and `banked_reset` grants. Keep your current maintenance setup. For [Auto-pause & resume](MAINTENANCE_EN.md#auto-pause--resume), connect Keeper and enable protection in Deck.

[Optional connections](CONFIGURATION_EN.md)

| Feature | Connection |
| --- | --- |
| Per-key budgets and concurrency limits | Key Billing. Editing requires `billing_write` |
| 24/72-hour request counts, tokens, costs and usage by member and model, optional public rankings | Read-only Billing `ledger`. Plugin writes are optional. Public rankings require separate authorization and can show one member |
| Bulk account quotas, a weighted weekly estimate and optional sharing | Usage Keeper quota cache. Set `keeper_port`, `keeper_file` and `keeper_db` |

## 2B. New host

Choose **Start on a new host**, enter a pool ID and a separate API hostname, then check the time zone and ports. Setup checks the loopback and bridge ports before staging and generates distinct CPA and Keeper credentials for each pool.

| Option | Effect |
| --- | --- |
| Members, keys and budgets | Issue keys, sync Billing and set budgets. To connect upstream accounts or manage providers, also enable **Add accounts and edit panel settings**. |
| Administration and host status | The owner assigns admins and sees host metrics. Enabling host status also reads CPA logs for [pool incident summaries](MANAGED_EN.md#request-history). |
| Quotas | Deck uses Keeper to check quota for auto-pause and resume. Banked Reset lets an authorized pool admin spend a reset credit after confirmation. |
| [Maintenance](SCHEDULES_EN.md) | Choose backups and upgrades per component. Price refresh and Deck updates are independent. With upgrades alone, no candidate means no backup. |

Optional policies default to off. Setup uses no reset credits or paid model calls. The existing gateway stays in place.

Switch the Tunnel to `http://127.0.0.1:18743`. Preserve Access and Host. Keep backend port `18741` private. See [managed deployment](MANAGED_EN.md) for gateway routing and additional pools. When upgrading a wizard installation, check the [private portal](MANAGED_EN.md#private-portal-installed-by-the-wizard).

## 3. Verify and use Deck

1. Sign in as the owner at the root of the admin hostname, for example `https://deck.example.com/?lang=en`. Check **Site admin**, your current pool and **Quick start**. Signed-out visitors must reach Access first. Open **Sign-in security**, check your own sign-in methods, then select CPA Deck in the team portal to return.
2. Site owners managing multiple pools can use **Current pool** in the sidebar or tap the pool name in the phone header. **Pool overview** shows only the selected pool. Open **Manage upstreams** in the sidebar. Add an account under [Upstream accounts](MANAGED_EN.md#upstream-sign-in) or open [Provider keys](MANAGED_EN.md#provider-keys), select an endpoint, enter the key and click **Fetch models**. Choose **Models for clients**, review and save. In standalone mode, enable the corresponding [pool settings](CONFIGURATION_EN.md#pool-settings).

   If the callback page fails to load during sign-in, paste the full local callback URL into the original dialog. Enter a device code only on the provider’s site.
3. [Delegate a pool and issue a key](ACCESS_EN.md#4-assign-and-check-a-pool) with the required write permissions. Verify the budget, concurrency limit and [client settings](ACCESS_EN.md#5-test-the-client) before delivery.
4. Verify [maintenance schedules](DAILY_EN.md) and [public pages](ACCESS_EN.md#6-decide-whether-to-share-usage) if enabled.

**Appearance.** Choose Light, Dark or System in the admin sidebar, pool chooser or public page. Deck initially follows the system. The browser remembers your selection for each site.

**Members & keys.** Choose a pool before issuing a key or linking an existing native key. Each member can have one key in that pool. Matching names in other pools remain separate. Before daily admins issue new keys, have an authorized admin set both a budget and a concurrency cap in the pool defaults.

**What counts.** Deck reads requests with a client key identifier from the Billing ledger. Internal checks without one do not count toward usage, timing or rankings. Rankings combine a member’s keys within each pool. After revocation, attributable usage in the selected window stays marked as historical. Unmatched records count toward totals only. An enabled public ranking can show one member. Published aliases also apply to historical rows.

**Compare usage.** For more than 40 rows, search the full list by display name or jump to a range. Switching between 24 and 72 hours keeps a name search. Public numbers can refer to different people in a new report, so switching periods clears a number search. Totals and shares still cover the entire period for the selected model. If that model disappears from the latest data, the page keeps your selection and filter. Choose **All models** to see overall figures.

Turning off **Usage ranking** on the public page hides individual usage and clears the settings for sharing member limits. Totals, model breakdowns and costs keep their own visibility settings. “Individual usage is not shown” means the period has recorded requests. If records are incomplete, check again after the next update.

**Latency and errors.** In **Usage**, select a pool, model and 24 or 72 hours, then open **Stream timing**. P50 and P95 use valid positive server measurements from successful streams. The time window follows Billing’s recording time. Responses can precede ledger commits. For errors before billing, see [CPA request history](MANAGED_EN.md#request-history).

## If setup stops

Closing a tab leaves the job running. After completion the wizard exits in about five minutes. A late failure can leave a working pool and staged files. Preserve the failed phase, `/etc/cpa-deck` and state. Check `cpa-deck.service` or both `cpa-deck-managed.service` and `cpa-deck-portal.service` before [recovery](UPGRADE_EN.md#recover-from-a-failure).

For storage errors, check free space and inodes on the indicated filesystem. Preflight checks minimum requirements without reserving space for downloads, images or backups. Resolve authentication errors before retrying. Keep credentials, logs and databases private.

[Compatibility](COMPATIBILITY_EN.md) · [Standalone installation](INSTALL_EN.md) · [Offline verification](OFFLINE_EN.md) · [Mobile setup](images/setup-mobile.png)
