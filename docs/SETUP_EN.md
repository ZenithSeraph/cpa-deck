# Install the first pool on a clean host

For a first installation, use the [setup guide](GUIDE_EN.md) to connect to existing CPA in read-only mode or install the full stack on a new host. The manual steps follow.

[简体中文](SETUP.md) · [Managed guide](MANAGED_EN.md) · [Existing CPA](INSTALL_EN.md)

For hosts with CPA, a registry, members, jobs or existing data, use the connection or [upgrade guide](UPGRADE_EN.md). On a new managed host the owner can confirm the following fixed releases in a temporary Deck page. The installer retrieves and verifies them, creates the pool and checks its services.

Manual pool setup keeps the validated site configuration. It leaves [TiboSay lookups](CONFIGURATION_EN.md#extra-codex-reset-notices) unchanged. Use the [setup guide](GUIDE_EN.md) to choose this option at first installation.

[CLIProxyAPI 8.1.31](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.31) · [Key Billing 1.5.6](https://github.com/haowang02/cpa-plugin-key-billing/releases/tag/v1.5.6) · [CPAMC 1.29.8](https://github.com/router-for-me/Cli-Proxy-API-Management-Center/releases/tag/v1.29.8) · [Usage Keeper 2.2.3](https://github.com/Willxup/cpa-usage-keeper/pkgs/container/cpa-usage-keeper)

## 1. Prepare the host

Use a dedicated Linux x86-64 host with Python 3.11–3.14, venv, systemd, Docker Engine, Compose 2.30+, socat, Nginx, CA certificates and time zone data. You need root, a local Docker engine and HTTPS access to GitHub and GHCR. The default Docker bridge must use a private IPv4 address. Isolate untrusted containers. Allow Keeper to reach CPA through its local relay. Block public access to the relay, Docker and management ports.

```bash
sudo /usr/bin/docker compose version
sudo /usr/bin/docker network inspect --format '{{(index .IPAM.Config 0).Gateway}}' bridge
```

First [enable App Launcher and configure a Cloudflare Access application](ACCESS_EN.md#2-protect-the-entire-admin-hostname) covering the entire admin host. Share one email group and require a passkey or an email PIN plus an authenticator code for Deck. Run only the first command block of [section 2 in the managed guide](MANAGED_EN.md) to verify and stage the release. Keep the `deck_managed` function in this terminal. **Leave the registry absent.** Run this block only if both directories are unused.

```bash
sudo install -d -m 0700 /etc/cpa-deck /var/lib/cpa-deck-managed
sudo install -m 0600 examples/managed.toml /etc/cpa-deck/managed.toml
sudoedit /etc/cpa-deck/managed.toml
```

Fill in the portal and API hosts, Access issuer and audience. Under `[site]` uncomment `bridge` and enter the actual address above. Omit `existing_ports`. Leave optional features disabled until the deployment is verified. Make sure that all derived ports are free. The default first pool uses 8400, 8410, 8870 and 18400.

## 2. Confirm installation in Deck

Route the admin host through the Tunnel to `http://127.0.0.1:18742`. Preserve the original Host, `X-Forwarded-Proto: https` and the Access JWT. The temporary installer uses this loopback port until the permanent Nginx portal takes over. Never expose the port or connect the Tunnel to the backend on 18741. Replace `spruce` with your pool slug, 2–20 lowercase letters or digits starting with a letter. Initialize the owner only once.

```bash
read -r -p 'Access owner email: ' DECK_OWNER
deck_managed init "$DECK_OWNER"
unset DECK_OWNER
deck_managed setup spruce
```

1. Within 15 minutes, visit `/ops/setup/?lang=en` on the admin host. Sign in as the global administrator you created. Pool admins and anonymous visitors cannot install components.
2. Verify the host, pool, port and versions. Check the confirmation box and select **Download and install**. Refresh if the two-minute confirmation expires. The [installer pins](../cpa_deck/managed/seed.py) cover release hashes, exact archive members and the Keeper image digest.
3. Leave the terminal running. Closing the page does not start another job. The page shows download, install and verification progress. Deck creates credentials, CPA and relay systemd units, the Billing database and a Keeper container. It checks the first key and service readiness before publishing the registry.
4. The temporary listener exits after setup. This workflow leaves Nginx, certificates and account import to the operator and sends no paid requests.

## 3. Connect the production dashboard

```bash
deck_managed pools
deck_managed check
deck_managed render-includes /etc/cpa-deck/new-private-includes
```

Install the two private proxy snippets per the [managed guide](MANAGED_EN.md). Continue with sections 3 and 4 to configure the gateway, static files, permanent service and acceptance checks. Confirm CPA and Keeper health. Add accounts through an authorized native panel. Check prices and unpriced model policy before relying on Billing. To create additional pools set up a price source and enable lifecycle operations per section 5. Additional pools reuse installed artifacts and images.

## Failure recovery

Identify the failing stage. Check architecture, ports, directory ownership, network, free space, the Docker bridge and Access session. The installer refuses to overwrite existing programs, services, registry or state. On failure it attempts to undo only the new services. Failed resources may remain under `paths.backups/failed-pools`. Empty directories and locally cached images can remain. Power loss, termination, cross-filesystem moves and failed rollback require inspection. Keep recovery material private. Preserve all state and the existing owner. Repeat only `deck_managed setup spruce` once conflicts have been ruled out.

Check downloads and image manifests. Rehearse installation and rollback in isolation. Verify service startup, startup after a reboot and entry permissions separately on the target system.
