# Install CPA Deck for the first time

For a first installation, use the [setup guide](GUIDE_EN.md) to connect to existing CPA in read-only mode or install the full stack on a new host. The manual steps follow.

[简体中文](INSTALL.md) · [Overview](../README.md) · [Configuration](CONFIGURATION_EN.md) · [Upgrades](UPGRADE_EN.md)

**No CPA yet?** Use the [first-pool installer](SETUP_EN.md) on a clean host to install the full stack. Connecting an existing instance requires neither Billing nor Keeper.

This guide connects one existing CLIProxyAPI instance to the unprivileged **standalone** service. Start with private, read-only access. For a host that already has a pool registry, Nginx routes and maintenance tools, see [managed mode](MANAGED_EN.md). To explore the UI without a server, use the [offline demo](../README.md#try-it-on-linux).

## 1. Check prerequisites

- A Linux host with systemd, glibc, Python 3.11–3.14 and compatible binary wheels. The reference environment is Debian 13 on x86-64.
- A working [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) v8 instance on the same host. Verify the management port on `127.0.0.1`, the existing management secret and at least one valid client key. Keep the management endpoint private.
- A dedicated HTTPS hostname such as `deck.example.com`, an accurate system clock and outbound HTTPS access to Cloudflare's signing keys.
- A local Cloudflare Tunnel or equivalent controlled ingress. Keep the route closed until local verification passes.

Use a private working directory and a single Bash session as a regular user with sudo access. Check installed tools first. Some systems place `runuser` in `/usr/sbin`.

```bash
python3 --version
systemctl --version
command -v runuser flock sha256sum
```

If needed, install missing prerequisites on Debian.

```bash
sudo apt-get update
sudo apt-get install python3 python3-venv ca-certificates util-linux passwd
```

## 2. Prepare Cloudflare Access

1. Follow [Deck's recommended sign-in setup](ACCESS_EN.md#2-protect-the-entire-admin-hostname). Create a single email rule group with just the owner to start. Allow this group into App Launcher. Sign in to the portal and enroll an authenticator under **Account**.
2. Create a self-hosted application covering all admin paths, including the API, assets and `/ops-access`. Use the same group in two Allow policies. Require a passkey in one and an email PIN plus an authenticator code in the other. Keep the group-only policy on the portal. Check overlapping paths. Avoid Bypass, Everyone and service tokens.
3. Record the short team name before `.cloudflareaccess.com` and the application's 64-character hexadecimal audience tag (AUD). Keep tokens, cookies and private keys out of the configuration.
4. Leave the ingress disabled until step 7. Deck also checks its own owner and pool assignments.

See [application token fields](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/application-token/) and [origin verification](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/).

## 3. Verify and stage the release

Download the two named artifacts and `SHA256SUMS` from the **same GitHub Release** into an empty directory. Choose the project archives listed below. The automatically generated source archives have different hashes. Check the publisher, repository and version separately. A checksum from the same source verifies consistency.

- `cpa-deck-0.15.1.tar.gz` contains the guide, source, tools and configuration templates.
- `cpa_deck-0.15.1-py3-none-any.whl` contains the server, dashboards and translations.

```bash
sha256sum --check SHA256SUMS
tar -xzf cpa-deck-0.15.1.tar.gz
cd cpa-deck-0.15.1
python3 -m venv .venv
.venv/bin/python -m pip download --only-binary=:all: --require-hashes \
  -r requirements-linux.txt -d wheelhouse
python3 -I -S -B tools/verify_release.py wheelhouse --checksums ../SHA256SUMS \
  --wheel ../cpa_deck-0.15.1-py3-none-any.whl &&
sudo bash deploy/stage.sh ../cpa_deck-0.15.1-py3-none-any.whl wheelhouse
```

Both files must report `OK`. Stop if either fails. For an offline host, prepare the wheelhouse on a compatible machine with the same architecture and Python version. Transfer the complete wheelhouse and verified release files. Start with an empty wheelhouse for each release.

The staging script installs from local files, creates the dedicated service account and release directory, and places a template for a first install. Check for name conflicts before running it. Expect `Staged 0.15.1`. The service remains stopped at this point.

## 4. Connect a pool

Use `spruce` as the first pool ID or replace it consistently. Enter the **existing plaintext management secret** twice when prompted. A client API key, bcrypt hash or Access token will fail. The helper only creates a new file. It leaves existing credentials and the upstream service untouched.

```bash
sudo python3 -I deploy/credential.py spruce.management
sudoedit /etc/cpa-deck/deck.toml
```

Keep the paths and switches in the [sample](../examples/deck.toml). Set `site.admin_host` to the lowercase hostname alone, `site.team` to your short team name, and `site.audience` to the lowercase AUD. Check the pool name, management port and absolute `management_file` path. Keep the configuration owned by `root:cpa-deck` with mode `0640`.

Leave `keys_write`, `billing` and `billing_write` off. Omit `public_host` and the pool's public fields. See [existing credentials](CONFIGURATION_EN.md#existing-credentials) if the previous installation uses a different format.

## 5. Bootstrap one owner

Replace `owner@example.com` with the email allowed in step 2. Check the spelling. Initialization runs once against an empty state database. Run Deck as its service account.

```bash
DECK=/opt/cpa-deck/releases/0.15.1/bin/cpa-deck
sudo -u cpa-deck "$DECK" init --owner owner@example.com
sudo -u cpa-deck "$DECK" check
sudo -u cpa-deck "$DECK" probe
```

`check` validates local settings, files and database structure. `probe` uses real configured credentials for upstream reads. Run it once after confirming the secrets. It sends no inference requests. Expect `CPA v8=True`, with `None` for unconfigured options. Investigate any `False` before trying again.

## 6. Start and verify the login boundary

```bash
sudo bash deploy/activate.sh 0.15.1
sudo systemctl is-active cpa-deck
sudo -u cpa-deck /opt/cpa-deck/current/bin/cpa-deck verify
```

Expect `active` and `OK verify 0.15.1`. The local check requires a **401** from the current version for an unauthenticated admin request. Keep port 8740 bound to IPv4 loopback.

## 7. Connect the hostname

Merge the admin rule in the [tunnel example](../deploy/tunnel.example.yml) before the existing catch-all, or apply equivalent settings for a remotely managed tunnel. See [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/) and [origin parameters](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/).

Route the admin hostname to `http://127.0.0.1:8740`. Pin the origin Host header to the configured hostname. Pass the Cloudflare-issued `Cf-Access-Jwt-Assertion`. Never construct it from visitor-supplied identity headers. Disable caching for pages and APIs. Public usage, if enabled later, needs a separate hostname and a matching fixed Host.

Open `https://deck.example.com/?lang=en` in a private window using your own hostname. Sign in as the owner and check **Site admin** and **Members & keys**. Assign a pool in **Administrators**. Have the new admin [verify access](ACCESS_EN.md#4-assign-and-check-a-pool) from the same root URL. An identity that passes Access without a Deck assignment must be denied.

Once access and data look correct, enable startup at boot.

```bash
sudo systemctl enable cpa-deck
sudo systemctl is-enabled cpa-deck
```

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing wheels or mismatched hashes | Check Python, architecture, glibc and download source. Obtain matching files without disabling hash verification. |
| Path or permission error | Verify the configuration name, directory traversal permissions, file modes and state owner as the service account. |
| `state already exists` | Preserve the state. Verify the configured directory and run `check` instead of initializing again. |
| 401 after a successful sign-in | Check the Host header, application paths, team, AUD, clock and outbound HTTPS to the signing keys. A local 401 with no assertion is expected. |
| 403 or 421 | Review the email and pool grants, request origin for writes, and the fixed Host header. |
| Authentication error or rate limit | Stop retries and follow [upstream recovery](CONFIGURATION_EN.md#upstream-recovery). |
| Missing costs or quota | Check the optional data sources, permissions and freshness. See [compatibility](COMPATIBILITY_EN.md). |
| Failed startup | Inspect `sudo systemctl status cpa-deck` and `sudo journalctl -u cpa-deck -n 40 --no-pager` locally. Keep logs private and follow the [rollback guide](UPGRADE_EN.md). |
