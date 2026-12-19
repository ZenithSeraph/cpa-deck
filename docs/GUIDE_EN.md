# First run

[中文](GUIDE.md) · [Upgrade an existing Deck](UPGRADE_EN.md)

Use this flow on a Linux host **without Deck**. The browser handles the two installation paths, review, progress and results. A server terminal establishes the initial Access identity and holds any existing management key. For a local preview see the [offline demo](../README.en.md#try-it-on-linux).

<img src="images/setup-mobile.png" width="280" alt="First-run choices on a phone">

| Choice | What gets installed | What stays under your control |
| --- | --- | --- |
| Existing CPA | Unprivileged Deck, one read-only pool and an owner | Local CPA v8, keys, accounts, services, plugins and gateways stay in place. No plugins required |
| New host | Managed Deck, CPA, CPAMC, Billing, Keeper, a local relay and a dedicated portal | Opt in to management writes and the daily trigger. Provide your own domains, TLS and upstream accounts |

## 1. Establish a trusted entry

1. Prepare a trusted Linux host with Python 3.11–3.14, venv, CA certificates, timezone data, systemd, bash, flock, runuser and user management utilities. Initial installation requires root. With an existing CPA, verify its port and management key before proceeding. Already running Deck? Use the [upgrade guide](UPGRADE_EN.md).
2. **New host** also requires Linux x86-64, Docker Engine, Compose 2.30+, socat, Nginx with auth_request, gzip_static, sub and `-e` support, and the www-data user. The defaults target a Debian-style layout. Use a private IPv4 Docker bridge and isolate untrusted containers. Allow access to PyPI, GitHub, GHCR and the Access public keys as needed. See [first-pool details](SETUP_EN.md) for ports.
3. Configure an [Access application](INSTALL_EN.md) protecting the entire admin hostname. Allow only your verified identity. Temporarily route the Tunnel to `http://127.0.0.1:18742` with the original Host, forwarded HTTPS and Access JWT. Keep the port private and disable bypass rules. The loopback wizard checks signature, audience, issuer, time claims and administrator identity.
4. From a new, private directory owned by root, verify the repository, version and provenance. Choose one of the following paths for your download. Both open the same wizard for a new stack or an existing CPA. Keep your demo directory separate.

**Release files (recommended)**

Place the source tarball, wheel and `SHA256SUMS` from one release together. Verify the digests before you run the launcher as root.

```bash
sha256sum --check SHA256SUMS &&
tar -xzf cpa-deck-0.6.1.tar.gz &&
cd cpa-deck-0.6.1 &&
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

The launcher downloads pinned dependencies and verifies the wheel in a temporary environment. Enter the admin hostname, Access team slug, application audience and first administrator email. Within 15 minutes visit `/ops/setup/?lang=en` on that hostname with the same identity. Each confirmation expires after two minutes. Reload if needed. Keep the terminal open. There is no local password or default account.

## 2A. Existing CPA

Both paths offer **Deck updates**, off by default. Select **Manual only** for future updates from the console, **Check daily and ask before installing** for notifications in the console, or **Check and install daily** for automatic switching. Choose a local time in five-minute steps. See [updater setup](UPDATES_EN.md).

- Choose **Connect an existing CPA** and name your pool, for example `spruce`. This name is local to Deck.
- Review read-only access. After confirmation enter the local port and type the verified management key twice at the hidden terminal prompt. Client keys, hashes and Access tokens do not work here. The browser receives no secret and cannot choose an arbitrary upstream host.
- The installer reads the loopback CPA v8 key listing once. It stops on failure. Success stages standalone Deck, writes a protected credential file, initializes the administrator and starts, verifies and enables Deck. An older, short credential is accepted only for the corresponding pool in compatibility mode. The upstream key stays untouched.
- Switch the Tunnel to `http://127.0.0.1:8740`. Inspect native keys first. Enable `keys_write` or `banked_reset` per pool for key management or individual Codex resets. Neither requires additional components. This connection does not take over upgrades, backups or automatic account suspension.

**Recommended add-ons are optional.** Read-only setup does not probe plugins, ask for additional passwords or change existing services. Connect any existing add-ons explicitly in the [Deck pool settings](CONFIGURATION_EN.md).

| Feature | Connection |
| --- | --- |
| Per-key budgets and concurrency limits | Key Billing. Editing requires `billing_write` |
| 24/72-hour request counts, tokens, costs and usage by member and model, optional public rankings | Read-only Billing `ledger`. Plugin writes are optional. Public views require separate authorization and sufficient samples |
| Bulk account quotas, breakdowns by plan and optional public weekly quotas | Usage Keeper quota cache. Set `keeper_port`, `keeper_file` and `keeper_db` |

## 2B. New host

- Select **Start on a new host**. Enter a pool ID and planned API hostname distinct from the admin domain. Select a site time zone and review pinned versions, local ports and permissions. Start with read-only access. Use the connection path above if CPA already exists.
- **Access**. Member, key and budget changes enable Billing synchronization. Select native management writes separately to change accounts in native panels. Admin access and host status are separate global administrator options.
- **Quotas**. Automatic refresh gets quota data from Keeper. Quota protection requires refresh and pauses exhausted accounts until recovery is confirmed. Banked Reset lets pool administrators confirm spending a reset credit for one account. Setup consumes no resets and sends no paid model requests.
- **Maintenance**. Global administrators can select daily backups and automatic upgrades separately for CPA, Keeper and Billing. Suggested local times are half an hour apart and editable. With upgrades alone, a day without an update produces no new backup. Each component action covers every active pool.
- Review your selections on the confirmation screen or go back to edit them. Every optional control starts off. Only confirmed policies are enrolled before timers are started.
- The installer checks the bridge and destination, stages managed Deck, initializes the owner and proxy proofs, verifies pinned upstream programs and image, creates services, checks CPA, Keeper and the ledger, then installs the portal. A dedicated loopback Nginx instance leaves existing gateways alone. Public API access remains private until configured.
- On completion switch the Tunnel to `http://127.0.0.1:18743`. Keep the backend port 18741 private and preserve Access protection and Host. For public API, usage pages, pricing, additional pools and custom gateways consult [managed deployment](MANAGED_EN.md). Do not duplicate the private listener on another Nginx instance.

## 3. Verify and use Deck

Open `/ops/` to verify identity, pool and grants. An anonymous visit should meet Access. With a read-only connection, inspect the existing keys. On a new host, import accounts and delegate members as authorized. If you selected [daily maintenance](DAILY_EN.md), verify the policies, time zone and system timers. The built-in adapter on new installations queries the official stable channels during a check. Upgrades preserve existing sources.

Closing the tab does not cancel a task. The wizard exits about five minutes after completion, or exit in the terminal once the task ends. On failure preserve the stopped phase, files and data. Verify ports, Access, components and services. Avoid repeated authentication attempts or removing files. A portal activation failure may leave an installed pool, staged release and inactive units. Inspect `/etc/cpa-deck`, `cpa-deck.service` or `cpa-deck-managed.service` and `cpa-deck-portal.service` before recovery. Never share credentials, databases, configuration, cookies or full logs.

Verification uses synthetic identities, browser interaction and simulated services. Test a clean Linux host, real upstream operations and reboot behavior separately.
