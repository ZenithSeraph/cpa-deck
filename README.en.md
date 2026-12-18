# CPA Deck

[简体中文](README.md) · [Installation](docs/INSTALL.md) · [Upgrades](docs/UPGRADE.md) · [Security](SECURITY.md)

**Manage multiple [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) instances from one dashboard.** Delegate pools to different operators, manage native API keys and track spending. Readers can check usage on a separate, opt-in public site.

![Pool overview with account quotas](docs/images/console.png)

## Try it locally

Download the source archive, extract it and run these commands in the project directory with Python 3.11–3.14.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

Open the [console](http://127.0.0.1:8741/ops/) or [public dashboard](http://127.0.0.1:8741/demo/). The read-only demo uses fictional data and runs offline after dependency installation. Keep it on loopback. Press Ctrl+C to stop.

## Choose a deployment

- **Standalone** runs as an unprivileged service on Linux. Connect existing pools, optionally add CPA Key Billing and Usage Keeper, and configure separate HTTPS links for native panels. Start with the [installation guide](docs/INSTALL.md).
- **Managed** is an opt-in profile in the same wheel. It integrates with an existing Linux host, systemd and Nginx. It requires root privileges and extra dependencies. Follow the [managed guide](docs/MANAGED.md), review [the example configuration](examples/managed.toml) and enable only the capabilities you need.

Both profiles require Cloudflare Access for administrators. Pool permissions are checked on the server. Publishing usage statistics requires explicit configuration. The interface is in Simplified Chinese.

## What you can do

- Issue and revoke native keys, assign members and set per-key budgets and concurrency.
- Compare 24-hour and 72-hour usage by model. Review weekly quotas separately for each subscription in a mixed pool.
- Share aggregate usage without distributing admin credentials.

[Public dashboard](docs/images/usage.png) · [Mobile console](docs/images/console-mobile.png) · [Member management](docs/images/members.png)

CPA Deck is an independent third-party project. External services and panels retain their own licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and the [MIT license](LICENSE).

If CPA Deck helps you run your pools, a ⭐ on GitHub helps other operators find it. [Feedback and contributions](CONTRIBUTING.md) are welcome.
