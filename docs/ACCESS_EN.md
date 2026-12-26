# From a domain to the first client

[English home](../README.md) · [简体中文](ACCESS.md) · [First install](GUIDE_EN.md) · [Existing Deck](UPGRADE_EN.md)

**Installing Deck?** Start at step 1. **Invited to a pool?** Start at [step 4](#4-assign-and-check-a-pool). **Received a client key?** Go to [step 5](#5-test-the-client). All names, addresses and screenshots in this walkthrough are examples.

## 1. Plan three separate routes

```mermaid
flowchart LR
  A["Owner or pool admin"] --> B["deck.example.com · Access"]
  B --> C["Deck · check local role and pool"]
  C -->|management| P["CPA pool"]
  U["Client with personal API key"] --> G["api.example.com · gateway"]
  G -->|model traffic| P
  V["Visitor"] --> H["usage.example.com · optional"]
  H --> S["Published pool summary"]
```

| Hostname | Who uses it | What to verify |
| --- | --- | --- |
| `deck.example.com` | Owner at `/ops/` and pool admins at `/ops/pools/` | Sign-in covers **every path**, including management APIs, assets and native panels. Deck checks each grant. |
| `api.example.com` | Model clients | A client key works on the intended pool. The gateway never serves management routes. Keep an existing working API URL. |
| `usage.example.com` | Visitors, if you opt in | Only the selected public view and its data are available. No admin session is necessary. |

Use a domain you control. For a new Cloudflare zone, [activate DNS](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/) and verify existing records before changing delegation. Preserve existing clients. Start with the private console. The wizard does not change DNS or provision a public model gateway.

## 2. Protect the entire admin hostname

1. Choose one operator with a verified, individual email. In **Zero Trust → Access controls → Applications**, create a [self-hosted application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/). Select **Self-hosted and private** and add the public hostname `deck.example.com` with the **path empty**. Check for overlapping rules on subpaths.
2. Add an **Allow** policy for that exact email. Use an identity provider with MFA. Avoid Everyone, Bypass and shared mailboxes. Save before exposing the route.
3. Find your Zero Trust team domain and this application's [audience tag (AUD)](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/). For `my-team.cloudflareaccess.com`, the wizard needs `my-team`. The AUD identifies this Access application. Keep the connector token and signing material out of forms and screenshots.
4. In **Networking → Tunnels**, [connect a tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/) on the Linux host. Use **Routes → Add route → Published application** for the admin host. During guided setup only, point it to `http://127.0.0.1:18742`. Check the [origin Host header](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) matches `deck.example.com`. Keep the original HTTPS indication and the Access JWT. Keep origin ports private.
5. From a signed-out browser, open `https://deck.example.com/ops/setup/?lang=en`. Access should challenge you before anything reaches Deck. Until the launcher starts, an authenticated request may reach an unavailable origin. If an anonymous request reaches setup, remove the route and fix Access first.

Deck verifies the signed assertion, issuer, audience and time limits. A forwarded email header alone is insufficient. The installer binds the **one owner** you name in the terminal. A visitor cannot claim ownership by signing in first.

## 3. Install and finish the handover

Follow the [launcher steps](GUIDE_EN.md#1-establish-a-trusted-entry) on the server. Use the admin hostname, team slug, AUD and owner email from step 2. Sign in as that same person. Leave the terminal open for private prompts.

![The setup choice between an existing CPA and a new host](images/setup-en.png)

| Wizard path | Choose in the wizard | Replace the temporary admin origin with |
| --- | --- | --- |
| Existing local CPA v8 | Uncheck absent plugins. Keep read-only defaults until you verify the connection. Use `SKIP` at supported optional prompts. | `http://127.0.0.1:8740` |
| New Linux x86-64 host | To issue keys and connect accounts, enable **Members, keys and budgets** and **Add accounts and edit panel settings**. Enable administrator assignments if delegating. Automation is separate. | `http://127.0.0.1:18743` |

**Edit the existing admin route** after setup succeeds. Preserve Access and the Host header. Leave backend port `18741` private. For a manually built portal use its configured port in the [managed guide](MANAGED_EN.md). Never run two portals on the same listener.

Open `https://deck.example.com/ops/?lang=en#guide`. Confirm **Global admin**, the intended pool and the expected shortcuts. Repeat in a signed-out window to check the sign-in challenge. The old setup URL must no longer offer an installer.

![Owner quick start on an example managed site](images/quick-start-en.png)

**Prepare the pool.** Keep existing working upstreams. For an empty pool with Codex sign-in enabled, open **Pool overview → Add your first Codex account**. Check the pool name, follow the provider sign-in and paste the full local callback URL into the original Deck dialog. Never share that URL. Wait for CPA to confirm. Use the native CPA panel for other providers.

You can copy the address even if the local page fails to load. If parameters are missing or the URL belongs to another sign-in, paste the full address from this attempt in the original dialog. If submission is unconfirmed, check the account in CPA before starting over. Never resend or share the callback.

**Prepare the model address.** With an existing gateway, verify its external HTTPS URL and set [`api_url`](CONFIGURATION_EN.md) for that pool. On a new managed site, arrange DNS and TLS for the API hostname. [Render and review the gateway](MANAGED_EN.md#3-export-pages-and-review-the-gateway) before enabling it. Route only approved model paths to CPA. Keep native management ports private. The display name **Spruce** in these screenshots has code `demo`, so the managed example ends in `/api/demo/v1`. A displayed URL is not a connectivity test.

## 4. Assign and check a pool

**Owner** — In **Administrators → Add pool admin**, enter the person's sign-in email and profile. Assign **Spruce**, review the selected actions and save. Add the same email to your Access policy. Managed sites must enable the `administrators` feature first.

<img src="images/pool-admin-en.png" width="520" alt="Owner assigning Spruce and a personal set of operations">

One set of permissions applies to all pools assigned to a person, now or later. Site restrictions still apply. Search the admin list for “issue keys” to find who has that permission, or “Spruce issue keys” to narrow the search to admins assigned to Spruce.

- **Read-only** lets the admin view pools, members and usage.
- **Daily tasks** is the default for new admins. In managed mode it adds model lookup, OAuth sign-in, account editing and pausing, quota refreshes, member editing and client key issuance.
- **Custom** opens the action list. Find an action, review its effects and choose **Allow action** or **Remove permission**. Searching or collapsing the list preserves the selection. Choosing **Read-only** or **Daily tasks** replaces it. You can restore your previous custom selection before saving.

Check the email and pools, then open **Review changes** to see which actions you’re adding or revoking. Paused pools use the saved permissions when they resume. To remove all access, choose **Revoke access** in the admin list. If the admin or pool list changed, reload it before editing. If a save was interrupted, verify the current grants before submitting again.

| Task | Suggested access |
| --- | --- |
| Issue a client key | Choose **Read-only**, then **Custom**. Search for “issue keys” and allow **Issue client keys**. The new key appears once. Revealing existing keys, revoking them and setting limits are separate actions. |
| Add a provider in [CPA’s panel](MANAGED_EN.md#provider-keys) | **Manage provider keys** allows reading and changing the pool’s provider keys. Add **Fetch model list** or **Test an entered key** as needed. Saving requires neither. Testing can incur charges. |
| Link a new OAuth account | **Add OAuth accounts**. Editing or pausing, exporting and deleting existing accounts have their own controls. |
| Protect Codex credits | **Manage credit protection** determines what happens when quota runs out. Refreshes follow the existing policy. When resets are enabled, the overview loads the reset directory only for admins with **Reset account quota**. A manual reset may consume a reset credit. |

<details>
<summary>Managed mode · action reference by task</summary>

A check mark indicates an action included in **Daily tasks**. Granting one action never grants another automatically.

| Group | Action | Daily tasks | Effect |
| --- | --- | :---: | --- |
| Provider keys | Manage provider keys | – | View, add, edit or delete provider keys in the CPA panel. Listing models and testing keys require separate grants. |
| Provider keys | Fetch model list | ✓ | List available models with the entered key. No text is generated. |
| Provider keys | Test an entered key | – | Send a short request with the provider key entered on the form. Charges may apply. |
| Accounts | Add OAuth accounts | ✓ | Sign in to add an account. Reauthorizing a specific account also requires Edit and pause accounts. |
| Accounts | Edit and pause accounts | ✓ | Edit accounts, refresh sign-ins, pause or resume accounts. Overriding an automatic pause also requires Manage credit protection. |
| Accounts | Test saved credentials | – | Run a Billing test with credentials already in this pool. Charges may apply. |
| Accounts | Import credentials | – | Upload credential files. Imports may replace accounts and also require Edit and pause accounts. |
| Accounts | Export credentials | – | Download full credential files. They may contain reusable sign-in tokens. |
| Accounts | Delete linked accounts | – | Remove an account from the pool. Accounts under automatic pause protection remain protected. |
| Account quotas | Refresh account quotas | ✓ | Check quotas or balances and update stored readings. Existing auto-pause rules still apply. No reset credits are used. |
| Account quotas | Schedule quota checks | – | Configure periodic Keeper quota checks. Auto-pause rules stay unchanged. |
| Account quotas | Manage credit protection | – | Control whether Codex accounts pause when quota runs out and resume when it returns. Turning this off may spend credits. |
| Account quotas | Reset account quota | – | Spend a reset credit to renew account quota. Existing refresh rules may run afterwards. |
| Account quotas | Delete quota history | – | Delete an account’s quota cycle history in Keeper. Current quota stays unchanged. |
| Members & keys | Edit member profiles | ✓ | Edit member names, aliases and key labels. Statistics stay intact. |
| Members & keys | Issue client keys | ✓ | Create a key for a new or existing member. Deck shows it once when issued. |
| Members & keys | Revoke client keys | – | Stop a key from being used. Its usage history is retained. |
| Members & keys | Reveal existing client keys | – | Read existing client keys in full. Replacing the entire list also requires permission to issue and revoke keys. |
| Members & keys | Set budgets & concurrency | – | Set or remove spending and concurrency limits for client keys. |
| Members & keys | Reset budget usage | – | Reset the amount spent in the current client key or plan period. Upstream quota is unchanged. |
| Billing & usage | Manage subscriptions | – | Set up, renew, undo or remove member subscriptions in Keeper. |
| Billing & usage | Edit prices and routes | – | Edit model prices, sync reference prices and change billing routes. Recalculating past charges is separate. |
| Billing & usage | Recalculate past charges | – | Recalculate past charges in Keeper. Previously reported costs may change. |
| Billing & usage | Reset member statistics | – | Reset one member’s Keeper statistics. The profile and keys stay in place. |
| Billing & usage | Delete billing records | – | Delete Billing events. Past usage and cost reports may change. |
| Billing & usage | Publish usage rankings | – | Register, sync or withdraw Keeper rankings. Ranking data may leave this site. |
| Operations & logs | Edit CPA request settings | – | Change CPA routing, streaming, model aliases and logging settings. Host and gateway settings stay protected. |
| Operations & logs | Clear request cooldown | – | Allow CPA to retry after a cooldown. This does not replenish upstream quota. |
| Operations & logs | Run model checks | – | Check generation, streaming and tool calls with an existing client key. Requests count against its budget. |
| Operations & logs | Manage Keeper sessions | – | Review, edit or end Keeper sessions. Deck administrator access stays unchanged. |
| Operations & logs | View service logs | – | View Billing logs. Raw CPA logs may contain secrets, so they also require provider key management and access to full client keys. |
| Operations & logs | Delete service logs | – | Clear CPA request logs or Billing plugin logs. Billing events stay intact. |

Operations that touch multiple kinds of data require all relevant permissions. For example, raw CPA configuration can expose both kinds of keys. Opening YAML requires **Edit CPA request settings**, **Manage provider keys** and **Reveal existing client keys**. Replacing or syncing the full client key list also requires issuance and revocation.

</details>

Standalone offers six actions covering OAuth, account resets, key issuance and revocation, limits and member profiles. **Daily tasks** selects OAuth, issuance and profile editing. Separately hosted panels enforce their own permissions.

**Pool admin** — Start a separate browser session at `https://deck.example.com/ops/pools/?lang=en`. Choose Spruce. Look for **Quick start** and check that Ocean and the site-wide controls are absent. Permission to manage every current pool still excludes new pools, role administration and host maintenance. Check an allowed action and a disabled action. Remove an action while the tab is open and verify the next request is denied.

![An assigned operator sees only the current pool and its handoff](images/pool-guide-en.png)

**Issue a key.** In **Members & keys**, check the pool filter. If it reads **All pools**, choose the target pool after clicking **New CPA key**. With a single pool the filter is hidden. Select or create a member and save the key privately. It appears only once. Set the budget and concurrency if available. Verify that Billing reports the intended limits before delivery. A report for the last 24 hours does not measure the current budget period. If the pool is read-only, ask the owner to authorize the required [standalone](CONFIGURATION_EN.md) or [managed](MANAGED_EN.md) features.

**Remove access.** Revoke the Deck assignment, remove the corresponding Access policy grant and end the Access session if appropriate. Check the next request from the old browser. Revoke a client key separately if it should also stop working. Never use a shared management secret as a client key.

## 5. Test the client

In **Quick start → Client setup**, copy the instructions for the selected pool. Supply an available model ID and send the personal key separately through a secure channel. Omit login credentials, native panel links and OAuth callbacks. With no verified external address, stop and ask the owner for the gateway URL.

| Client setting | Example |
| --- | --- |
| Provider | OpenAI-compatible |
| Base URL | `https://api.example.com/api/demo/v1` |
| API key | The personal key supplied privately |
| Model | An exact ID returned by that pool |

A member can first request the model list without generating a completion. In Bash, replace the URL with the one provided. The hidden prompt keeps the key out of shell history.

```bash
base='https://api.example.com/api/demo/v1'
read -r -s -p 'Personal API key: ' client_key
printf '\n'
printf 'Authorization: Bearer %s\n' "$client_key" | curl --fail --silent --show-error --header @- "$base/models"
unset client_key
```

Expect a JSON model list. A sign-in page usually means the client was given the management hostname or the wrong gateway route. For an empty list, check upstream readiness. For a rejection, check the pool, key, budget and pricing rules. Never disable protection to complete a test. A real generation may incur charges. After an authorized request, check its recorded usage in Billing if connected.

## 6. Decide whether to share usage

Keep this step off for private groups. To publish, use the **separate** usage hostname and explicit pools. A public view can reveal activity even when it contains only totals.

- **Standalone** — Set `site.public_host` and configure `public_slug` and `public_name` only for the chosen pools. Review the [model allowlist, quota and ranking options](CONFIGURATION_EN.md) and [optional Tunnel rule](../deploy/tunnel.example.yml).
- **Managed** — Set `site.public_host` and list internal pool IDs in `[public].pools`. Avoid `all_pools` if future pools must stay private. Leave models, weekly samples, rankings and aliases off unless approved. Review the [publication thresholds](MANAGED_EN.md#publication), export the pages with the intended public origin and install only the reviewed gateway routes.

<img src="images/usage-en-mobile.png" width="300" alt="Fictional public summary with optional quotas and numbered rankings enabled">

| Check in a clean session | Expected result |
| --- | --- |
| Anonymous admin URL or API | Sign-in or denial, no management data |
| Access identity with no Deck role | No console data or writes |
| Pool admin opening an unassigned pool, including by direct URL | No data or changes for that pool |
| Visitor at `https://usage.example.com/demo/` | Only opted-in fields for this pool, identical whether or not an admin is signed in |
| Management URL on the public hostname or an unpublished pool | No private view or pool data |

For access problems, compare hostname, route, approved email, AUD and pool assignment privately. Preserve the original owner and state when [upgrading or restoring](UPGRADE_EN.md).
