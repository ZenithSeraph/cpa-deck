# CPA Deck

[简体中文](README.md) · [First install](docs/INSTALL_EN.md) · [Configuration](docs/CONFIGURATION_EN.md) · [Managed hosts](docs/MANAGED_EN.md) · [Upgrades](docs/UPGRADE_EN.md) · [Compatibility](docs/COMPATIBILITY_EN.md) · [Security](SECURITY.md#security)

**Manage multiple [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) instances on Linux.** Give each operator access to their own pools, keys and quota reports. Global admins handle updates, backups and rollback.

Connect an existing CPA and keep its API endpoint and keys, or use the setup wizard to install CPA, Key Billing and Usage Keeper on a new server. The server runs on Linux with systemd. The full guided stack requires x86-64. Admins sign in with Cloudflare Access from a desktop or mobile browser.

[Guided setup](docs/GUIDE_EN.md) · [Updates & maintenance](docs/UPDATES_EN.md) · [Daily backups and recovery](docs/DAILY_EN.md) · [Account resets and adapters](docs/MAINTENANCE_EN.md)

![Pool overview with account quotas](docs/images/console-en.png)

## Who is Deck for?

- **Friends sharing an instance** can each use a separate key with its own budget and concurrency limit. Revoke a lost key without interrupting everyone else.
- **Research groups** can use one pool per project. Each lead manages their own members and can check usage by key and model after an experiment.
- **Individuals and small teams** can separate day-to-day work from tests and check quotas, component updates and backups in one place.

Members need only their own API key and endpoint. [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) enforces budgets and concurrency. [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) provides cached account quotas. Follow the access terms of each upstream service.

## Try it on Linux

Download the source archive, extract it and run these commands in the project directory with Python 3.11–3.14.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

Open the [console](http://127.0.0.1:8741/ops/?lang=en) or [public dashboard](http://127.0.0.1:8741/demo/?lang=en). The read-only demo uses fictional data and runs offline after dependency installation. Keep it on loopback. Press Ctrl+C to stop.

Try the [updates preview](http://127.0.0.1:8741/ops/?lang=en#maintenance). Expand a component or edit its schedule to preview the affected pools. The demo cannot install or save anything.

## Switch languages

Select **EN** in the console, pool selector or public dashboard. Select **中文** to return to Simplified Chinese. Links with `?lang=en` or `?lang=zh` set the preference on that site. Without a preference, the initial language is Chinese. Translations ship with Deck and work offline.

Try switching between pools, expanding the health details and filtering 72-hour usage by model. The public page switches languages on the current snapshot. The console verifies access again. Finish any open dialogs and save a newly issued key before switching. User-entered names, notes, model IDs and third-party panels retain their original language.

## Choose a deployment

Start [guided setup](docs/GUIDE_EN.md) with the release files or a fresh GitHub **Download ZIP** archive. Choose whether to connect an existing CPA or install a new stack.

- **Standalone** runs as an unprivileged service on Linux. Connect existing pools, optionally add CPA Key Billing and Usage Keeper, and configure separate HTTPS links for native panels. Start with the [installation guide](docs/INSTALL_EN.md).
- **Managed** uses the same wheel and dashboard. Root access lets Deck create or operate local services. On a new Linux x86-64 host, [install Deck and the first pool](docs/GUIDE_EN.md) from a temporary, Access-protected page. For existing deployments, see [managed mode](docs/MANAGED_EN.md). Adding a pool reuses local artifacts. A normal Deck upgrade downloads no components.

**CPA alone works.** In Pool overview, copy the configured base URL. Authorized admins can add a Codex account or confirm a per-account Banked Reset. Issue native API keys in Members & keys. Key Billing adds budgets and concurrency limits. Connect the same plugin's ledger for 24/72-hour usage, costs and rankings. Usage Keeper adds cached account quotas and totals by plan.

Global administrators make one update decision per component for all active pools. Opt into backups, upgrades and Billing reference refresh separately. Set [local times and a maintenance window](docs/SCHEDULES_EN.md). Deck updates are off by default. Choose manual updates, daily checks or automatic installation.

Global admins manage roles, pools and components. In Pool overview, admins of a pool can turn on **Auto-pause & resume**. Deck pauses each Codex account when its quota runs out and resumes it when quota returns. Pool admins can also manage credentials, change an account’s status manually or confirm a single reset. Every operation requires the corresponding server-side grant and feature.

[Check offline installation files](docs/OFFLINE_EN.md) before switching releases. Verify Deck, pinned dependencies and optional files without starting a service.

Both profiles require Cloudflare Access for administrators. Pool permissions are checked on the server. Publishing usage statistics requires explicit configuration. Existing clients continue to use their CPA endpoints and keys.

## What you can do

- Issue and revoke native keys, assign members and set per-key budgets and concurrency.
- Compare 24-hour and 72-hour usage by model. Review weekly quotas separately for each subscription in a mixed pool.
- Share aggregate usage without distributing admin credentials.

![One page for version checks, schedules and per-pool details](docs/images/maintenance-en.png)

![Public usage on a phone](docs/images/usage-en-mobile.png)

[Desktop usage in Chinese](docs/images/usage.png) · [Mobile console](docs/images/console-mobile.png) · [Member management](docs/images/members.png)

CPA Deck is an independent third-party project. External services and panels retain their own licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and the [MIT license](LICENSE).

## Acknowledgments

Thank you to the maintainers and contributors of [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI), [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center), [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) and [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper). Deck uses CPA’s own interfaces first and relies on Billing and Keeper for their specialized features.

If CPA Deck helps you run your pools, a ⭐ on GitHub helps other operators find it. [Feedback and contributions](CONTRIBUTING.md#contributing) are welcome.

<details>
<summary>☕ Buy me a coffee</summary>

Optional support via Alipay. Check the recipient in Alipay before you pay.

<img src="docs/images/coffee.png" width="260" alt="Optional Alipay support QR code">

</details>
