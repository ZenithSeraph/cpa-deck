# First run

[中文](GUIDE.md) · [Domains and permissions](ACCESS_EN.md) · [Upgrade an existing Deck](UPGRADE_EN.md)

Use this flow on a Linux host **without Deck**. The browser handles the two installation paths, review, progress and results. A server terminal establishes the initial Access identity and holds any existing management key. For a local preview see the [offline demo](../README.md#try-it-on-linux).

![Choose a new host or an existing CPA](images/setup-en.png)

| Choice | What gets installed | What stays under your control |
| --- | --- | --- |
| Existing CPA | Unprivileged Deck, one pool with read-only defaults and a single owner | Keeps local CPA v8, keys, accounts, services and gateway. Add-ons are optional. |
| New host | Managed Deck, CPA, CPAMC, Billing, Keeper, a local relay and a dedicated portal | Opt in to management writes and the daily trigger. Provide your own domains, TLS and upstream accounts |

## 1. Establish a trusted entry

1. Prepare a trusted Linux host with Python 3.11–3.14, venv, CA certificates, timezone data, systemd, bash, flock, runuser and user management utilities. Initial installation requires root. With an existing CPA, verify its port and management key before proceeding. Already running Deck? Use the [upgrade guide](UPGRADE_EN.md).
2. **New host** also requires Linux x86-64, Docker Engine, Compose 2.30+, socat, Nginx with auth_request, gzip_static, sub and `-e` support, and the www-data user. The defaults target a Debian-style layout. Use a private IPv4 Docker bridge and isolate untrusted containers. Allow access to PyPI, GitHub, GHCR and the Access public keys as needed. See [first-pool details](SETUP_EN.md) for ports.
3. Configure an [Access application](ACCESS_EN.md#2-protect-the-entire-admin-hostname) protecting the entire admin hostname. Allow only your verified identity. Temporarily route the Tunnel to `http://127.0.0.1:18742` with the original Host, forwarded HTTPS and Access JWT. Keep the port private and disable bypass rules. The loopback wizard checks signature, audience, issuer, time claims and administrator identity.
4. From a new, private directory owned by root, verify the repository, version and provenance. Choose one of the following paths for your download. Both open the same wizard for a new stack or an existing CPA. Keep your demo directory separate.

**Release files (recommended)**

Place the source tarball, wheel and `SHA256SUMS` from one release together. Verify the digests before you run the launcher as root.

```bash
sha256sum --check SHA256SUMS &&
tar -xzf cpa-deck-0.6.11.tar.gz &&
cd cpa-deck-0.6.11 &&
python3 -I -B tools/first_run.py
```

**Full GitHub source**

If you chose **Code → Download ZIP**, verify the corresponding commit and make sure `unzip` is available. The example uses the main branch archive. For production, prefer a reviewed, fixed revision. Adjust the filename and directory to match your download.

```bash
umask 077 &&
unzip -q cpa-deck-main.zip &&
cd cpa-deck-main &&
python3 -I -B tools/first_run.py --source
```

Source mode needs neither Git nor separate release assets. A temporary environment installs hash-pinned build tools, builds the wheel from a clean export and checks the code, assets, licenses and package manifest against that export. Local checks establish consistency only. Run code from trusted sources. If release verification fails, the launcher stops without falling back to source mode.

**Open the wizard**

Enter the admin hostname, Access team slug, application audience and sole owner email in the terminal. Sign in as that same person at `/ops/setup/?lang=en` on the admin host. Keep the terminal open. The session lasts 15 minutes. Each step has a two-minute confirmation. If a form expires, reopen the guide and check your inputs. Review the plan again before confirming. Changing language or refreshing cannot extend the session or authorize installation. No default login is created.

**If setup stops for storage.** The wizard checks the known space and inode needs of each filesystem before staging Deck. Directories on one device share its budget. Leave headroom for downloads, image layers, temporary files and backups. The check reserves no space. If it fails before staging, free space on the indicated filesystem and reopen setup. If a later step fails, preserve existing data and check which steps ran before retrying. See [recovery](UPGRADE_EN.md#recover-from-a-failure).

## 2A. Existing CPA

Both paths offer **Deck updates**, off by default. Select **Manual only** for future updates from the console, **Check daily and ask before installing** for notifications in the console, or **Check and install daily** for automatic switching. Choose a local time in five-minute steps. See [updater setup](UPDATES_EN.md).

1. Choose **Connect an existing CPA** and give this local instance an ID such as `spruce`. CPA is required. Both **Key Billing** and **Usage Keeper** start selected. Uncheck either or both if absent. This path never installs add-ons into an existing service.
2. Optionally allow adding Codex accounts. Off by default, this grants the owner and assigned pool admins native sign-in for this pool. It does not grant key writes, resets or host access.
3. Confirm and return to the original terminal for the local CPA port and the verified management secret. Enter the secret twice at the hidden prompts. Never use a client key, hash or Access token. Deck reads the CPA v8 key list once and stops on authentication failure.
4. Selecting Billing checks that its plugin is active. For Keeper, enter the local port (e.g. `8080`) in the terminal. If Keeper uses `APP_BASE_PATH=/usage`, enter `8080/usage`. Confirm the existing password in the terminal. Enter `SKIP` at the add-on or port prompt to skip a connection. Deck never changes the password or probes other login paths.
5. After staging, enter absolute paths to the requested SQLite files. Deck verifies read access and schema as its service user. Correct the path or permissions without exposing whole data directories. Enter `SKIP` for the ledger to keep Billing limits only. Skipping Keeper's database omits Keeper.
6. Review the connected features and point the Tunnel at `http://127.0.0.1:8740`. Key management and per-account Banked Reset require separate `keys_write` and `banked_reset` grants. Standalone does not take over host maintenance, backups or automatic account protection.

**First visit.** Check the pool name and service status on the overview, then open Members & keys. Empty pools and read-only connections are supported. With writes enabled, create a replacement for the last key and switch your clients before revoking the old key. If you see “Waiting for Billing sync”, wait for the plugin to recognize the key before setting limits.

**Connect more later.** See [pool configuration](CONFIGURATION_EN.md) to add these features while retaining your services, grants and client keys.

| Feature | Connection |
| --- | --- |
| Per-key budgets and concurrency limits | Key Billing. Editing requires `billing_write` |
| 24/72-hour request counts, tokens, costs and usage by member and model, optional public rankings | Read-only Billing `ledger`. Plugin writes are optional. Public views require separate authorization and sufficient samples |
| Bulk account quotas, breakdowns by plan and optional public weekly quotas | Usage Keeper quota cache. Set `keeper_port`, `keeper_file` and `keeper_db` |

## 2B. New host

- Select **Start on a new host**. Enter a pool ID and separate API hostname. Review the timezone, versions and ports. The installer sets up the complete stack and generates independent random CPA and Keeper management secrets for each pool. Use the native links in Deck with Access and pool permissions.
- **Access**. To add your first Codex account and issue keys in Deck, enable member and key writes plus native management writes. Writes also allow budgets and Billing sync. Administrator assignments and host status are separate global-only options.
- **Quotas**. Automatic refresh gets quota data from Keeper. **Auto-pause & resume** relies on automatic refresh. Deck pauses Codex accounts with exhausted quota and resumes them once recovery is confirmed. Banked Reset lets pool administrators confirm spending a reset credit for one account. Setup consumes no resets and sends no paid model requests.
- **Maintenance**. The owner can choose backups, automatic upgrades and local times per component. Upgrades alone create no new recovery point without a candidate. Daily Billing reference prices are optional and independent. See [Schedules and maintenance windows](SCHEDULES_EN.md).
- Review your selections on the confirmation screen or go back to edit them. Every optional control starts off. Only confirmed policies are enrolled before timers are started.
- The installer checks the bridge and destination, stages managed Deck, initializes the owner and proxy proofs, verifies pinned upstream programs and image, creates services, checks CPA, Keeper and the ledger, then installs the portal. A dedicated loopback Nginx instance leaves existing gateways alone. Public API access remains private until configured.
- On completion switch the Tunnel to `http://127.0.0.1:18743`. Keep the backend port 18741 private and preserve Access protection and Host. For public API, usage pages, pricing, additional pools and custom gateways consult [managed deployment](MANAGED_EN.md). Do not duplicate the private listener on another Nginx instance.

## 3. Verify and use Deck

1. Open `/ops/?lang=en#guide` to verify the owner identity, pool and permissions. Check that Access challenges an anonymous visitor. Follow the [step-by-step guide](ACCESS_EN.md#4-assign-and-check-a-pool) to delegate a pool, issue a key and verify the public view.
2. A new pool needs an upstream account. Choose **Pool overview → Add first Codex account**, check the pool, sign in with OpenAI and consent. Paste the entire local callback URL from your address bar into the original dialog, even if the local page cannot connect. Never share the URL. Wait for CPA to confirm readiness. You can also add upstream accounts in the native CPA panel. Existing accounts need no new sign-in.
3. Issue a key in **Members & keys**. Set a budget and concurrency limit as needed. Configure the API hostname, TLS and routing before securely handing the pool Base URL and key to a user. After the first requests, review **Usage** for pools with a ledger.
4. Check selected policies and times using [Daily maintenance](DAILY_EN.md). See [Managed mode](MANAGED_EN.md) before adding pools or changing public codes.

**Investigate a slow or failed call.** In **Usage**, select a pool, model and 24 or 72 hours. Open **Stream timing** for the median (P50) and 95th percentile (P95) of time to first token and completion. Each metric uses its own valid positive timings among successful streams. A dash means no valid samples. The clock is Billing's recording time and the measurements are server-side. A request that failed before billing may be absent. On managed hosts, check [request history](MANAGED_EN.md#request-history) for errors.

Closing the tab does not cancel a task. The wizard exits about five minutes after completion, or exit in the terminal once the task ends. On failure preserve the stopped phase, files and data. Verify ports, Access, components and services. Avoid repeated authentication attempts or removing files. A portal activation failure may leave an installed pool, staged release and inactive units. Inspect `/etc/cpa-deck`, `cpa-deck.service` or `cpa-deck-managed.service` and `cpa-deck-portal.service` before recovery. Never share credentials, databases, configuration, cookies or full logs.

Verification uses synthetic identities, browser interaction and simulated services. Test a clean Linux host, real upstream operations and reboot behavior separately.
