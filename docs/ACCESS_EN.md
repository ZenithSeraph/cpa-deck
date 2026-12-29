# From a domain to the first client

[English home](../README.md) · [简体中文](ACCESS.md) · [First install](GUIDE_EN.md) · [Existing Deck](UPGRADE_EN.md)

**Installing Deck?** Start at step 1. **Invited to a pool?** Go to [First sign-in as a pool admin](#first-sign-in-as-a-pool-admin). **Received a client key?** Go to [step 5](#5-test-the-client). All names, addresses and screenshots in this walkthrough are examples.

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
| `deck.example.com` | Every admin starts at `/` | Require sign-in for the **entire hostname**, including pages, management APIs and native consoles. Deck checks identity, pool assignments and actions. |
| `api.example.com` | Model clients | A client key works on the intended pool. The gateway never serves management routes. Keep an existing working API URL. |
| `usage.example.com` | Visitors, if you opt in | Only the selected public view and its data are available. No admin session is necessary. |

Use a domain you control. For a new Cloudflare zone, [activate DNS](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/) and verify existing records before changing delegation. Preserve existing clients. Start with the private console. The wizard does not change DNS or provision a public model gateway.

## 2. Protect the entire admin hostname

Both deployment modes use Cloudflare Access. Set up a Zero Trust team and note its team domain. A login method verifies identity, a rule group lets you reuse an email list, and a policy determines who can reach an application. Deck assigns pools and actions separately.

### Set up the team portal first

1. **Find your team domain** in Zero Trust. Replace `example` in `example.cloudflareaccess.com` with your team name. Keep a working administrator session open while testing the new settings in a private window.
2. In **Integrations → Identity providers**, enable [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/) and [Passkeys](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/passkeys/). In **Access controls → Policies → Rule groups**, create an [admin group](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/groups/). Under **Include → Emails**, start with the owner's own address. Add each administrator's individual address later.
3. In **Access controls → Access settings**, enable [independent MFA](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/) and allow **Authenticator app** (TOTP). This example requires the second factor in an application policy below. In a shared organization, review existing MFA requirements and preserve protections on other applications.
4. On the same page, select **Manage your App Launcher → Manage**. Under **Authentication**, allow both sign-in methods above. Under **Policies**, add **Allow → Include → Rule groups** and select the admin group. Make sure new users can enter the [team portal](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/app-launcher/) with an email PIN before they have enrolled an authenticator.
5. Open `https://example.cloudflareaccess.com/` and sign in with a PIN sent to an approved address. In the top right, select **Account → Account → MFA Devices → Add an MFA device**. Select the authenticator app, scan the QR code and enter the six-digit code from the app to [finish enrollment](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/#enroll-authenticators). The portal may still be empty.

### Authorize CPA Deck separately

In **Access controls → Applications**, create a [self-hosted application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/). Choose **Self-hosted and private**, name the application **CPA Deck** and add `deck.example.com` with the **path empty**. Check all subpaths are protected. In **Login methods**, select only the two methods above. Create a separate **Allow** policy for each row.

| Sign-in method | Include → Rule groups | Require → Login Methods | Independent MFA for this policy |
| --- | --- | --- | --- |
| Passkey | Admin group | Passkeys | No additional authenticator code |
| Email PIN and authenticator code | Admin group | One-time PIN | Require an authenticator app (TOTP) and choose a session duration |

Keep default denial. Each policy requires one login method. Remove any broad group-only Allow on this new application. Check for Everyone, Bypass and overlapping paths. Disabling independent MFA across the application would override the policy requiring TOTP. Review [policy logic](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/) and [MFA precedence](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/mfa-requirements/) before saving.

Under **Experience settings**, enable **Show application in App Launcher**. In **Application domains**, choose the admin hostname at its root, for example `https://deck.example.com/`. Save and check the tile destination. Avoid linking the tile to a subpage or the setup wizard. The portal policy controls entry to the portal. Clicking **CPA Deck** still requires the admin application policy. Deck then checks local access and pool assignments.

### Connect and verify the admin hostname

1. Find your Zero Trust team domain and this application's [audience tag (AUD)](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/). For `example.cloudflareaccess.com`, the wizard needs `example`. The AUD identifies this Access application. Keep the connector token and signing material out of forms and screenshots.
2. In **Networking → Tunnels**, [connect a tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/) on the Linux host. Use **Routes → Add route → Published application** for the admin host. During guided setup only, point it to `http://127.0.0.1:18742`. Check the [origin Host header](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) matches `deck.example.com`. Keep the original HTTPS indication and the Access JWT. Keep origin ports private.
3. From a signed-out browser, open `https://deck.example.com/ops/setup/?lang=en`. Access should challenge you before anything reaches Deck. Until the launcher starts, an authenticated request may reach an unavailable origin. If an anonymous request reaches setup, remove the route and fix Access first.

Deck verifies the signed assertion, issuer, audience and time limits. A forwarded email header alone is insufficient. The installer binds the **one owner** you name in the terminal. A visitor cannot claim ownership by signing in first.

### Sign in and manage your methods

- **First sign-in.** Ask new administrators to enroll their authenticator in the team portal and test the admin hostname with an email PIN and authenticator code. Then open **Account → Account → Passkeys** in the top right of the portal and follow the Cloudflare and device prompts to add a passkey. Test passkey sign-in in a fresh session. Keep a backup method. This is a suggested order. Cloudflare determines the checks when adding or removing passkeys.
- **Later visits.** Select **Sign-in security** at the bottom left of Deck. On a phone, open the menu first. In the portal, use the top right **Account → Account**, then **MFA Devices** for authenticators or **Passkeys** for passkeys. Select **CPA Deck** to return. If refreshing the portal takes you home, reopen Account. Keep authenticator secrets, codes and Cloudflare tokens out of Deck.
- **Verify access.** Check both sign-in paths and denial of an unauthorized user in separate browser sessions. For a missing Deck tile, check the display setting and group membership. If the portal opens but Deck does not, check the application policy, email, Deck application AUD and local administrator assignment.

## 3. Install and finish the handover

Follow the [launcher steps](GUIDE_EN.md#1-establish-a-trusted-entry) on the server. Use the admin hostname, team slug, AUD and owner email from step 2. Sign in as that same person. Leave the terminal open for private prompts.

![The setup choice between an existing CPA and a new host](images/setup-en.png)

| Wizard path | Choose in the wizard | Replace the temporary admin origin with |
| --- | --- | --- |
| Existing local CPA v8 | Uncheck absent plugins. Keep read-only defaults until you verify the connection. Use `SKIP` at supported optional prompts. | `http://127.0.0.1:8740` |
| New Linux x86-64 host | To issue keys and connect accounts, enable **Members, keys and budgets** and **Add accounts and edit panel settings**. Enable administrator assignments if delegating. Automation is separate. | `http://127.0.0.1:18743` |

**Edit the existing admin route** after setup succeeds. Preserve Access and the Host header. Leave backend port `18741` private. For a manually built portal use its configured port in the [managed guide](MANAGED_EN.md). Never run two portals on the same listener.

Open `https://deck.example.com/?lang=en`. Check **Global admin**, your current pool and its shortcuts. Repeat in a signed-out window to check the Access challenge. The old setup URL must no longer offer an installer.

**Bookmark only the admin site’s root `/`.** Deck chooses the page after sign-in. Use that same root while a managed site is [migrating its gateway](MANAGED_EN.md#migrate-the-admin-entry).

| Page after sign-in | Who can use it |
| --- | --- |
| Site admin `/admin/` | Only the owner, who can also enter any enabled pool |
| Select a pool `/pools/` | Lists the enabled pools assigned to the current admin |
| Pool workspace `/pools/<internal-slug>/` | Both roles use the same URL. Each sees actions granted for this pool. |

**Prepare the pool.** Skip this step if an upstream already works. In **Pool overview**, choose [Add upstream account](MANAGED_EN.md#upstream-sign-in) or [Provider keys](MANAGED_EN.md#provider-keys). For standalone sites, [configure the pool](CONFIGURATION_EN.md#pool-settings). Provider keys require `upstream`. Codex sign-in requires `codex_login`. To sign in to other providers, enable both. Keep sign-in links, callbacks and device codes private.

You can copy the address even if the local page fails to load. If parameters are missing or the URL belongs to another sign-in, paste the full address from this attempt in the original dialog. If submission is unconfirmed, check the account in CPA before starting over. Never resend or share the callback.

**Prepare the model address.** With an existing gateway, verify its external HTTPS URL and set [`api_url`](CONFIGURATION_EN.md) for that pool. On a new managed site, arrange DNS and TLS for the API hostname. [Render and review the gateway](MANAGED_EN.md#3-export-pages-and-review-the-gateway) before enabling it. Route only approved model paths to CPA. Keep native management ports private. The example pool **Spruce** uses the code `demo`, so the managed example ends in `/api/demo/v1`. A displayed URL is not a connectivity test.

## 4. Assign and check a pool

**Owner** — In **Administrators → Add pool admin**, enter the person's sign-in email and profile. Assign **Spruce**, review the selected actions and save. Add the same email to the admin group used by both the team portal and CPA Deck. Send the new admin the root URL of your team portal. Keep sign-in links and codes private. Managed sites must enable the `administrators` feature first.

<img src="images/pool-admin-en.png" width="520" alt="Owner assigning Spruce and a personal set of operations">

One set of permissions applies to all pools assigned to a person, including future pools and retained pools when reactivated. Choose the closest preset, then use **Customize** for individual exceptions. New admins start with **Daily admin**. Deck hides unavailable actions and checks the same permissions on the server.

**Basic actions for all three presets** include viewing pool status, members, masked keys and recorded usage and costs by person and key. A masked key helps identify an entry but cannot authenticate requests. Admins can edit local names and aliases, list models and test a supplied key or saved credential. Listing models generates no content. A confirmed test sends one potentially billable request.

**Shared members.** Only the owner can change their names or aliases. Edits apply to every linked pool, including paused pools. Each pool controls whether its aliases are public. Matching names appear together in the list. Profiles with different IDs remain independent.

In standalone mode, a key can reappear after its pool membership expires. If the member still belongs to another pool, the owner must match the original name exactly. Alias matching ignores case and preserves the original spelling. This restores the link in the current pool only. Pool admins can reopen **Members & keys** to refresh edit access.

**19 adjustable permissions** are cumulative across the columns. Each action can be changed individually.

| Area | Daily admin · 4 | Advanced admin · 6 more | Pool lead · 9 more |
| --- | --- | --- | --- |
| [Provider keys](MANAGED_EN.md#provider-keys) | Add | Replace | Reveal, delete, edit models for clients |
| [Upstream accounts](MANAGED_EN.md#upstream-sign-in) | Add via OAuth | Edit priority and note | Enable or disable, delete |
| [Fast forwarding](MAINTENANCE_EN.md#allow-fast) | — | — | Manage Fast |
| Quotas | Refresh | Redeem a reset, manage credit protection | — |
| Members and keys | Issue client keys | Revoke client keys | Reveal existing client keys, remove members with no active keys |
| Budgets and concurrency | — | View and edit individual limits | Edit pool defaults |

**Manage Fast** controls forwarding for everyone in a pool. Existing grants remain explicit. To let a current lead manage Fast, select this action under **Customize**. Reapplying a preset replaces other exceptions.

<details>
<summary>Which actions need more than one permission?</summary>

- Adding a new provider includes choosing initial models. Appending or replacing a key keeps the group’s model settings. Replacement alone keeps the old value hidden. For custom configurations the owner can open the provider list in CPA.
- **Auto-pause & resume** under **Upstream settings** requires credit protection rights. Immediate recovery of an automatically paused account also requires account status rights. Protected accounts cannot be deleted directly. A manual reset can use a credit and leaves the account disabled until separately cleared for use.
- Rotation requires both issuance and revocation. In standalone mode, if an imported key has a placeholder name, set the member’s full name in **Members & keys** to make rotation available. Standalone sites reject renaming a member to the reserved placeholder “未命名”. Existing profiles with that name are preserved. Deck verifies the new key before revoking the old one. Existing connections may continue. The new key starts with its own allowance and the historical ledger remains intact.
- The last 24 or 72 hours of spending follow ledger timestamps. Viewing a budget, current-period spending, remaining allowance and concurrency requires the individual limit permission. Key defaults only affect future keys.

</details>

On managed sites, pool admins work entirely in Deck. Even a pool lead cannot enter the CPA, Billing or Keeper panels, change site settings, manage admins, inspect raw logs or run pool diagnostics. Protect separately hosted panels with their own access rules. Both modes use the same presets. Check [standalone settings](CONFIGURATION_EN.md#pool-settings) or [managed features](MANAGED_EN.md) for prerequisites.

**Batch permissions** change actions only for selected people. Keep, grant or remove individual actions, or replace each selection with a full preset, including its basic actions. Review lost exceptions before replacing a preset. An upgrade retains legacy permissions until the owner selects a new preset. Clearing every switch on a new preset leaves its basic actions. Revoke the assignment to remove access.

Search by name, pool and action together. Choose a specific action under **Any current permission** for an exact match. **Select active** selects only matches with an enabled assignment. Changing filters keeps selections. Use **View selected** to check additions, removals and retained pools. When you filter by Spruce, a change to someone managing both Spruce and Ocean applies to both pools. Reload and select again if assignments change. Check the latest list before resubmitting an unconfirmed save.

### First sign-in as a pool admin

1. Ask the owner for the team portal address. Sign in there using the code sent to your approved email. You do not need a Cloudflare dashboard account.
2. Skip this step if you already have an authenticator. First enrollment does not require a code from an existing device. At the top right, open **Account → Account → MFA Devices → Add an MFA device**. Select the authenticator app, scan the QR code on your own device and enter the six-digit code. Keep both the QR code and your codes private.
3. Return to the portal and select **CPA Deck**. When prompted, use your email PIN and authenticator code or a registered passkey. You can also open the admin hostname directly, for example `https://deck.example.com/`.
4. With one available pool, Deck opens its workspace. With several, **Select a pool** first. Open **Quick start** to see the actions you can use. To manage your authenticator or passkeys, open **Sign-in security** at the bottom left, then **Account → Account** at the top right of the team portal. On a phone, open the menu first.

**Sign-in troubleshooting**

- **No CPA Deck tile** — Ask the owner to check application visibility and group membership.
- **An old bookmark returns 404** — Replace it with the admin root `/`. After the standalone upgrade or managed gateway switch, old pages no longer load or redirect.
- **Sign-in security returns 403** — Sign in again from the admin root and use the menu. Avoid sharing a callback URL or adding parameters to the security link.
- **No pool after sign-in** — Ask the owner to check the approved email, Deck assignment and pool status. Only the owner can use the native consoles.

For acceptance, a test admin assigned only Spruce should see neither Ocean nor site-wide controls. Managing all current pools still excludes creating pools, assigning roles and maintaining the host. Verify allowed and denied actions with a test admin. After revocation, check both the open tab and a fresh session.

Check the model endpoint in **Quick start**, then select **Copy instructions**. Send the user’s key separately. If sharing usage is allowed, also send the usage link for this pool.

**Issue the first key**

1. Select a single pool in **Members & keys**. If you need default limits, have an authorized operator open **Key defaults** and enter a budget, period or concurrency limit. Defaults start unlimited and never alter existing keys. Each key has a separate allowance.
2. Click **New CPA key**. If viewing all pools, choose the destination. Select an existing member when possible. A new name and public alias must each be unique across the site. Add a distinguishing suffix for namesakes. The owner can assign the same person to different pools. Each pool reports its own usage.
3. Apply the pool defaults, or use the individual limit permission to change them for this issuance, including unlimited. Wait for verification, then deliver the key and endpoint privately. Revealing the key again requires separate permission. For an uncertain result, check the existing operation ID before taking further action.
4. After the last personal key is revoked, the member is collapsed for 30 days. Search or expand to reissue. Deck removes the local assignment at the next verified check after 30 days without an active key. Manual removal has the same scope. History follows the original time windows and publication settings.

If the pool has an unresolved write, ask the owner to check the original operation ID against the actual configuration. Once resolved, refresh that pool in **Members & keys**. Refreshing reads the current state without resubmitting the operation or lifting the hold.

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

Skip this step for private groups. Use a **separate usage hostname** and select each pool to publish. Open **Public usage** for that pool. In a signed-out window, check the link, such as `https://usage.example.com/demo/`, and what it shows. Share only that link with visitors. Keep admin usage reports, background API paths and the model client’s Base URL separate.

Even totals can reveal activity. If rankings are enabled, one person may appear alone. If public names are enabled, historical usage within the window can still show the original public name.

- **Standalone** — Set `site.public_host` and configure `public_slug` and `public_name` only for the chosen pools. Review the [model allowlist, quota and ranking options](CONFIGURATION_EN.md) and [optional Tunnel rule](../deploy/tunnel.example.yml).
- **Managed** — Set `site.public_host` and list internal pool IDs in `[public].pools`. Avoid `all_pools` if future pools must stay private. Leave models, weekly samples, rankings and aliases off unless approved. Review the [publication settings](MANAGED_EN.md#publication), export the pages with the intended public origin and install only the reviewed gateway routes.

Anyone with the address can still view a shared page. The standalone public host and new managed public gateway use `/robots.txt` to ask crawlers to skip the entire site. HTTPS pages also send a noindex header. A crawler blocked from fetching the page may never read that header. [Blocking crawls cannot guarantee removal from search results](https://developers.google.com/search/docs/crawling-indexing/robots/intro). Keep private data unpublished. For existing managed sites, see the [gateway upgrade steps](MANAGED_EN.md#crawler-rules-for-the-public-site).

<img src="images/usage-en-mobile.png" width="300" alt="Fictional public summary with optional quotas and numbered rankings enabled">

| Check in a clean session | Expected result |
| --- | --- |
| Anonymous admin URL or API | Sign-in or denial, no management data |
| Access identity with no Deck role | No console data or writes |
| Pool admin opening an unassigned pool, including by direct URL | No data or changes for that pool |
| Visitor at `https://usage.example.com/demo/` | Only opted-in fields for this pool, identical whether or not an admin is signed in |
| Management URL on the public hostname or an unpublished pool | No private view or pool data |

For access problems, compare hostname, route, approved email, AUD and pool assignment privately. Preserve the original owner and state when [upgrading or restoring](UPGRADE_EN.md).
