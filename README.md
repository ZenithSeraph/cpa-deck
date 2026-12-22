# CPA Deck

**A lightweight, native-first console for [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) on Linux.**

[简体中文](README.zh-CN.md) · [Try the demo](#try-it-on-linux) · [First install](docs/GUIDE_EN.md) · [Domains & access](docs/ACCESS_EN.md) · [Upgrade](docs/UPGRADE_EN.md) · [Releases](https://github.com/ZenithSeraph/cpa-deck/releases/latest)

Run one pool for friends, give each research project its own pool, or keep personal and team use separate. A **pool** is one CPA instance with its own upstream accounts and client keys.

![Pool overview with quota by plan in the offline demo](docs/images/console-en.png)

- **Keep the request path short.** Clients call your gateway and CPA directly. Deck manages pools through native interfaces. Restarting Deck leaves the model request path alone.
- **Start small.** Connect an existing CPA in read-only mode. The standalone console runs as one unprivileged service with local SQLite state. The browser UI ships with the package and needs no Node.js build.
- **Delegate one pool at a time.** One owner controls the site. Pool admins can manage assigned pools. Members use their own client keys without a Deck login.

## Try it on Linux

Extract the [source archive](https://github.com/ZenithSeraph/cpa-deck/releases/latest). From its root, use Python 3.11–3.14 and a virtual environment.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

Explore three read-only views with fictional data. The demo works offline after installation and skips identity verification. [Quick start](http://127.0.0.1:8741/ops/?lang=en#guide) lets you compare views for the same pool.

1. In the [owner console](http://127.0.0.1:8741/ops/?lang=en), expand **Account quotas** and select **Limited**. Demo 08 has exhausted its five-hour allowance.
   Open **View details** to see an earlier burst of errors after the latest 100 requests succeeded. In **Usage**, select a model and open **Stream timing** to compare first-token and completion times.
2. Open the [pool admin's member list](http://127.0.0.1:8741/ops/pools/demo/?lang=en#members). Only one pool is visible. [Site maintenance](http://127.0.0.1:8741/ops/?lang=en#maintenance) stays with the owner.
3. Check the [public report](http://127.0.0.1:8741/demo/?lang=en). Visitors can see usage without upstream account details or admin controls.

**Trying it on a remote server?** Keep the demo on loopback. On your computer, run `ssh -N -L 127.0.0.1:8741:127.0.0.1:8741 user@server.example.com` with your SSH destination. Open the links above using `127.0.0.1:8741` exactly. Press Ctrl+C in each terminal to stop.

## Choose a starting point

Both live modes require [Cloudflare Access](docs/ACCESS_EN.md) on the admin hostname. The setup wizard runs as root. Start with a fresh extraction in a private, root-owned directory, separate from the demo and its virtual environment.

| What you have | Where to start | What changes |
| --- | --- | --- |
| A working CPA v8 on the same host | [Connect an existing CPA](docs/GUIDE_EN.md#2a-existing-cpa) | Run Deck as an unprivileged service. Keep your accounts, keys and gateway. Select only the add-ons you use. |
| A new Linux x86-64 host | [Install the full stack](docs/GUIDE_EN.md#2b-new-host) | Managed Deck runs as root and installs CPA, its management UI, Billing and Keeper. Review the optional writes. |
| A running Deck | [Check the upgrade path](docs/UPGRADE_EN.md) | Keep the existing owner and state. Check legacy grants before switching. |

**CPA alone works.** [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) enforces budgets and concurrency. Connect its ledger for recorded costs and 24/72-hour reports. [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) supplies cached account quotas. Each is optional when connecting an existing CPA.

## Give someone their first key

1. **Set up the owner.** [Protect the management hostname with Cloudflare Access](docs/ACCESS_EN.md). Pin one verified email in the installer. Signing in alone grants no Deck permissions.
2. **Prepare a pool.** In **Pool overview**, add a Codex account if the pool needs one and sign-in is enabled. For other providers, use the native CPA panel. Keep working accounts as they are.
3. **Delegate if needed.** In **Administrators**, assign specific pools. Allow the same email in Access and verify the pool list. Granting every current pool still leaves site settings with the owner.
4. **Issue and limit a key.** With writes enabled, use **Members & keys**. Confirm any limits before sharing. In **Quick start**, copy the instructions for the selected pool. Send the verified Base URL, an available model ID and the member's own key through a private channel. The copy button excludes the key.
5. **Verify the handoff.** Follow the [client and permissions checks](docs/ACCESS_EN.md#5-test-the-client). Publishing aggregate usage is optional and off by default.

![Owner quick start with an example pool and client handoff](docs/images/quick-start-en.png)

[Setup on a phone](docs/images/setup-mobile.png) · [Pool admin view](docs/images/pool-guide-en.png) · [Public view on a phone](docs/images/usage-en-mobile.png) · [Role and route walkthrough](docs/ACCESS_EN.md)

## Maintain the site

Choose backups, component updates and reference price refreshes separately. The owner can stagger jobs in the site's time zone and review results per pool. Deck itself supports manual updates, daily checks or automatic installation with a compatible updater. Automation requires explicit approval.

<details>
<summary>View the maintenance screen</summary>

![Component versions, task times and update controls](docs/images/maintenance-en.png)

</details>

| Run | Operate | Verify |
| --- | --- | --- |
| [Standalone](docs/INSTALL_EN.md) · [Configuration](docs/CONFIGURATION_EN.md) | [Schedules](docs/SCHEDULES_EN.md) · [Updates](docs/UPDATES_EN.md) | [Compatibility](docs/COMPATIBILITY_EN.md) · [Security](SECURITY.md#security) |
| [Managed](docs/MANAGED_EN.md) · [First pool](docs/SETUP_EN.md) | [Backups & recovery](docs/DAILY_EN.md) · [Adapters](docs/MAINTENANCE_EN.md) | [Offline checks](docs/OFFLINE_EN.md) · [Changes](CHANGELOG.md) |

Use `?lang=en` or `?lang=zh` to open either language, or switch in the page header. Screenshots use fictional data. Follow the access terms of your upstream providers.

## Acknowledgments

CPA Deck is an independent project. Thanks to [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI), [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center), [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) and [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper).

[MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Contributing](CONTRIBUTING.md#contributing)

If Deck helps you run a pool, a star on GitHub helps others find it.

<details>
<summary>☕ Buy me a coffee</summary>

Optional support via Alipay. Check the recipient in Alipay before you pay.

<img src="docs/images/coffee.png" width="260" alt="Optional Alipay support QR code">

</details>
