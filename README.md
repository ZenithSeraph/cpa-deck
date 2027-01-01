# CPA Deck

**A lightweight, native-first console for [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) on Linux.**

[简体中文](README.zh-CN.md) · [Demo](#try-it-on-linux) · [Install](docs/GUIDE_EN.md) · [Domains & access](docs/ACCESS_EN.md) · [Upgrade](docs/UPGRADE_EN.md) · [Releases](https://github.com/ZenithSeraph/cpa-deck/releases/latest)

Share one pool with friends or give each research team its own CPA instance. The owner assigns pools and picks a starting role for each admin. Adjust individual actions or review a batch before saving. Members use individual API keys and keep calling CPA through your gateway, even when Deck restarts.

**New in 0.15.4** · Manage upstreams on a dedicated page. Site owners can switch pools from the mobile header. Public page settings show which options depend on each other, and the console defers work on hidden views. **Coming from 0.14.0 or earlier?** [Review the change to pool admin permissions](docs/UPGRADE_EN.md#steps-for-this-upgrade).

**Upgrading from before 0.14.0?** [Check pool assignments](docs/UPGRADE_EN.md) first. All current admins, including those previously read-only, can add provider keys, connect upstream accounts and refresh quotas in assigned active pools where enabled.

![Pool overview with account quotas in the read-only demo](docs/images/console-en.png)

*Earlier read-only demo. Use **Site admin** for site-wide tasks and **Public page settings** to review what visitors can see.*

## Try it on Linux

Run from the [source archive](https://github.com/ZenithSeraph/cpa-deck/releases/latest) with Python 3.11–3.14. The read-only demo uses fictional data and skips authentication. Keep it on loopback.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m cpa_deck demo
```

[Site admin](http://127.0.0.1:8741/?lang=en) · [Pool workspace](http://127.0.0.1:8741/pools/demo/?lang=en#members) · [View public page](http://127.0.0.1:8741/demo/?lang=en)

On a deployed site, give every admin the **root of the admin hostname**. Deck opens the owner’s console, a single assigned pool or a pool selector. Share only links from **View public page** with visitors. Keep the model client’s Base URL unchanged.

## Deploy

| Starting point | Installation |
| --- | --- |
| Existing CPA v8 | [Connect read-only](docs/GUIDE_EN.md#2a-existing-cpa) on the same host. Deck runs as one unprivileged service with local SQLite storage. |
| New Linux x86-64 host | [Install the stack](docs/GUIDE_EN.md#2b-new-host) with CPA, its management UI, Billing and Keeper. Managed Deck runs as root. |
| Running Deck | [Upgrade in place](docs/UPGRADE_EN.md) and keep your existing owner and state. |

Follow [Deck’s recommended Cloudflare Access setup](docs/ACCESS_EN.md#2-protect-the-entire-admin-hostname). The team portal and Deck use one email group. Set the Access policies for Deck to accept a passkey or an email PIN plus an authenticator code. Keep the origin private. For first installs, run the wizard as root from a clean directory.

On an existing CPA, add [Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) for budgets, concurrency limits and usage reports, or [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) for account quotas. Both are optional. Set a default budget and concurrency per pool for new keys. Usage reports combine each member’s keys within a pool while Billing enforces limits per key. Use [Bulk limits](docs/ACCESS_EN.md#4-assign-and-check-a-pool) to update budgets and concurrency for up to 50 existing keys in a pool.

[Add an account](docs/GUIDE_EN.md#3-verify-and-use-deck) · [Delegate a pool and issue keys](docs/ACCESS_EN.md#4-assign-and-check-a-pool) · [Set up a client](docs/ACCESS_EN.md#5-test-the-client) · [Allow Fast](docs/MAINTENANCE_EN.md#allow-fast) · [Maintenance](docs/DAILY_EN.md) · [Changelog](CHANGELOG.md)

## Acknowledgments

CPA Deck is an independent project built for [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) and [CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center). Screenshots use fictional data. Follow your providers’ terms.

Thanks to [TiboSay](https://tibosay.com/) for making extra Codex reset announcements available through its public JSON feed.

[MIT](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Security](SECURITY.md#security) · [Contributing](CONTRIBUTING.md#contributing)

<details>
<summary>☕ Buy me a coffee</summary>

Optional support via Alipay. Check the recipient in Alipay before you pay.

<img src="docs/images/coffee.png" width="260" alt="Optional Alipay support QR code">

</details>
