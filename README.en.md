# CPA Deck

[简体中文](README.md) · [First install](docs/INSTALL_EN.md) · [Configuration](docs/CONFIGURATION_EN.md) · [Managed hosts](docs/MANAGED_EN.md) · [Upgrades](docs/UPGRADE_EN.md) · [Compatibility](docs/COMPATIBILITY_EN.md) · [Security](SECURITY.md#security)

**Manage multiple [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) instances from one dashboard.** Delegate pools to different operators, manage native API keys and track spending. Readers can check usage on a separate, opt-in public site.

![Pool overview with account quotas](docs/images/console-en.png)

## Try it locally

Download the source archive, extract it and run these commands in the project directory with Python 3.11–3.14.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

On Windows, run the following in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m cpa_deck demo
```

Open the [console](http://127.0.0.1:8741/ops/?lang=en) or [public dashboard](http://127.0.0.1:8741/demo/?lang=en). The read-only demo uses fictional data and runs offline after dependency installation. Keep it on loopback. Press Ctrl+C to stop.

## Switch languages

Select **EN** in the console, pool selector or public dashboard. Select **中文** to return to Simplified Chinese. Links with `?lang=en` or `?lang=zh` set the preference on that site. Without a preference, the initial language is Chinese. Translations ship with Deck and work offline.

Try switching between pools, expanding the health details and filtering 72-hour usage by model. The public page switches languages on the current snapshot. The console verifies access again. Finish any open dialogs and save a newly issued key before switching. User-entered names, notes, model IDs and third-party panels retain their original language.

## Choose a deployment

- **Standalone** runs as an unprivileged service on Linux. Connect existing pools, optionally add CPA Key Billing and Usage Keeper, and configure separate HTTPS links for native panels. Start with the [installation guide](docs/INSTALL_EN.md).
- **Managed** is an opt-in profile in the same wheel. It integrates with an existing Linux host, systemd and Nginx. It requires root privileges and extra dependencies. Follow the [managed guide](docs/MANAGED_EN.md), review [the example configuration](examples/managed.toml) and enable only the capabilities you need.

[Check offline installation files](docs/OFFLINE_EN.md) before switching releases. Verify Deck, pinned dependencies and optional files without starting a service.

Both profiles require Cloudflare Access for administrators. Pool permissions are checked on the server. Publishing usage statistics requires explicit configuration. Existing clients continue to use their CPA endpoints and keys.

## What you can do

- Issue and revoke native keys, assign members and set per-key budgets and concurrency.
- Compare 24-hour and 72-hour usage by model. Review weekly quotas separately for each subscription in a mixed pool.
- Share aggregate usage without distributing admin credentials.

![Public usage on a phone](docs/images/usage-en-mobile.png)

[Desktop usage in Chinese](docs/images/usage.png) · [Mobile console](docs/images/console-mobile.png) · [Member management](docs/images/members.png)

CPA Deck is an independent third-party project. External services and panels retain their own licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and the [MIT license](LICENSE).

If CPA Deck helps you run your pools, a ⭐ on GitHub helps other operators find it. [Feedback and contributions](CONTRIBUTING.md#contributing) are welcome.

<details>
<summary>☕ Buy me a coffee</summary>

Optional support via Alipay. Check the recipient in Alipay before you pay.

<img src="docs/images/coffee.png" width="260" alt="Optional Alipay support QR code">

</details>
