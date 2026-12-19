# First run

[中文](GUIDE.md) · [Upgrade an existing Deck](UPGRADE_EN.md)

Use this flow on a Linux host **without Deck**. The browser handles the two installation paths, review, progress and results. A server terminal establishes the initial Access identity and holds any existing management key. For a local preview see the [offline demo](../README.en.md#try-it-locally).

<img src="images/setup-mobile.png" width="280" alt="First-run choices on a phone">

| Choice | What gets installed | What stays under your control |
| --- | --- | --- |
| Existing CPA | Unprivileged Deck, one read-only pool and an owner | Local CPA v8, keys, accounts, services, plugins and gateways stay in place. No plugins required |
| New host | Managed Deck, CPA, CPAMC, Billing, Keeper, a local relay and a dedicated portal | Opt in to management writes and the daily trigger. Provide your own domains, TLS and upstream accounts |

## 1. Establish a trusted entry

1. Prepare a trusted Linux host with Python 3.11–3.14, venv, CA certificates, timezone data, systemd, bash, flock, runuser and user management utilities. Initial installation requires root. With an existing CPA, verify its port and management key before proceeding. Already running Deck? Use the [upgrade guide](UPGRADE_EN.md).
2. **New host** also requires Linux x86-64, Docker Engine, Compose 2.30+, socat, Nginx with auth_request, gzip_static, sub and `-e` support, and the www-data user. The defaults target a Debian-style layout. Use a private IPv4 Docker bridge and isolate untrusted containers. Allow access to PyPI, GitHub, GHCR and the Access public keys as needed. See [first-pool details](SETUP_EN.md) for ports.
3. Configure an [Access application](INSTALL_EN.md) protecting the entire admin hostname. Allow only your verified identity. Temporarily route the Tunnel to `http://127.0.0.1:18742` with the original Host, forwarded HTTPS and Access JWT. Keep the port private and disable bypass rules. The loopback wizard checks signature, audience, issuer, time claims and administrator identity.
4. Download the three matching release artifacts to a new root-owned, private directory. Verify provenance, version and digests before running the following in a root terminal there. Use the project's release bundle with no extra files.

```bash
sha256sum --check SHA256SUMS &&
tar -xzf cpa-deck-0.5.0.tar.gz &&
cd cpa-deck-0.5.0 &&
python3 -I -B tools/first_run.py
```

The launcher downloads pinned dependencies and verifies the wheel in a temporary environment. Enter the admin hostname, Access team slug, application audience and first administrator email. Within 15 minutes visit `/ops/setup/?lang=en` on that hostname with the same identity. Each confirmation expires after two minutes. Reload if needed. Keep the terminal open. There is no local password or default account.

## 2A. Existing CPA

- Choose **Connect an existing CPA** and name your pool, for example `spruce`. This name is local to Deck.
- Review read-only access. After confirmation enter the local port and type the verified management key twice at the hidden terminal prompt. Client keys, hashes and Access tokens do not work here. The browser receives no secret and cannot choose an arbitrary upstream host.
- The installer reads the loopback CPA v8 key listing once. It stops on failure. Success stages standalone Deck, writes a protected credential file, initializes the administrator and starts, verifies and enables Deck. An older, short credential is accepted only for the corresponding pool in compatibility mode. The upstream key stays untouched.
- Switch the Tunnel to `http://127.0.0.1:8740`. Native keys can be inspected. Billing is needed for budgets and concurrency, Keeper for history and cached quotas. Add more pools or existing plugins via [configuration](CONFIGURATION_EN.md). This profile does not manage host backups or upgrades.

## 2B. New host

- Select **Start on a new host**. Enter a pool ID and planned API hostname distinct from the admin domain. Review the pinned versions, local ports and access level. The default is read-only.
- The management option enables account, member, key, budget and administrator changes and provisions one daily trigger. Each backup and automatic update policy starts off and requires a global administrator. No banked resets or paid requests are submitted.
- The installer checks the bridge and destination, stages managed Deck, initializes the owner and proxy proofs, verifies pinned upstream programs and image, creates services, checks CPA, Keeper and the ledger, then installs the portal. A dedicated loopback Nginx instance leaves existing gateways alone. Public API access remains private until configured.
- On completion switch the Tunnel to `http://127.0.0.1:18743`. Keep the backend port 18741 private and preserve Access protection and Host. For public API, usage pages, pricing, additional pools and custom gateways consult [managed deployment](MANAGED_EN.md). Do not duplicate the private listener on another Nginx instance.

## 3. Verify and use Deck

Open `/ops/` to verify identity, pool and grants. An anonymous visit should meet Access. For standalone, inspect existing keys. For managed with writes enabled, import credentials in the pool's CPA page, delegate members and pools in Deck and review [daily maintenance](DAILY_EN.md). The default adapter never installs an unreviewed Internet release.

Closing the tab does not cancel a task. The wizard exits about five minutes after completion, or exit in the terminal once the task ends. On failure preserve the stopped phase, files and data. Verify ports, Access, components and services. Avoid repeated authentication attempts or removing files. A portal activation failure may leave an installed pool, staged release and inactive units. Inspect `/etc/cpa-deck`, `cpa-deck.service` or `cpa-deck-managed.service` and `cpa-deck-portal.service` before recovery. Never share credentials, databases, configuration, cookies or full logs.

Verification uses synthetic identities, browser interaction and simulated services. Test a clean Linux host, real upstream operations and reboot behavior separately.
