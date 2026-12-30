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

**Deck recommends one shared email group** for both managed and standalone deployments. Cloudflare handles sign-in. Deck assigns pools and actions. Once configured, assign each new administrator in Deck and add their email once to the shared group. Pool admins do not need access to the Cloudflare dashboard.

| Entry | Purpose | Who can use it |
| --- | --- | --- |
| Team portal (App Launcher) | Enroll an authenticator, manage sign-in methods and launch Deck | Members of the admin group |
| Admin home `https://deck.example.com/` | Day-to-day use | Members of the same group with a passkey or an email PIN plus an authenticator code. Deck then checks their assignments. |

For a new team, set the portal session, application session and independent MFA session to **8 hours** each. These are recommended example values and each has its own setting. In an existing team, check the impact of organization-wide settings and keep stricter requirements.

### Set up the team portal first

1. **Find your team domain** in Zero Trust. Replace `example` in `example.cloudflareaccess.com` with your team name. Keep a working administrator session open while testing the new settings in a private window.
2. In **Integrations → Identity providers**, enable [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/) and [Passkeys](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/passkeys/).
3. In **Access controls → Policies → Rule groups**, create a [rule group](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/groups/) such as `Deck admins`. Add the owner's email under **Include → Emails** and save. Use this same group in all three Allow policies below.
4. In **Access controls → Access settings**, enable [independent MFA](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/). Allow **Authenticator app** (TOTP). Require this factor in the application's email sign-in policy below.
5. On that page, select **Manage your App Launcher → Manage**. Under **Authentication**, allow only the two sign-in methods above and turn off automatic redirection. Under **Policies**, create one **Allow** policy. Choose the admin group in **Include → Rule groups**. A new user must be able to enter the [team portal](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/app-launcher/) using an email PIN before enrolling an authenticator.
6. Open `https://example.cloudflareaccess.com/` and sign in with the PIN sent to an approved address. Select **Account** at the top right, then **Account** again if shown. Open **MFA Devices → Add an MFA device**, choose an authenticator app, scan the QR code on your own device and enter the app's six-digit code to [finish enrollment](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/independent-mfa/#enroll-authenticators). The portal may still be empty.

### Authorize CPA Deck separately

In **Access controls → Applications**, create a [self-hosted application](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/). Choose **Self-hosted and private**, name the application **CPA Deck** and add `deck.example.com` with the **path empty**. Check all subpaths are protected. In **Login methods**, select only **Passkeys** and **One-time PIN** and turn off automatic redirection. Create a separate **Allow** policy for each row.

| Sign-in method | Include → Rule groups | Require → Login Methods | Independent MFA for this policy |
| --- | --- | --- | --- |
| Passkey | Admin group | Passkeys | Turn off the extra authenticator code for this policy only |
| Email PIN and authenticator code | Admin group | One-time PIN | Require an authenticator app (TOTP), 8-hour session |

Each policy checks both the group and the login method. Satisfying either policy is sufficient. **Keep the group-only Allow on the portal.** Copying it to the Deck application would let users skip the stronger checks. Keep default denial. Check for Everyone, Bypass and overlapping paths. Disabling independent MFA across the application would override the policy requiring TOTP. Review [policy logic](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/) and [MFA precedence](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/mfa-requirements/) before saving.

Under **Experience settings**, enable **Show application in App Launcher**. In **Application domains**, choose the admin hostname at its root, for example `https://deck.example.com/`. Save and check the tile destination. Avoid linking the tile to a subpage or the setup wizard. The portal policy controls entry to the portal. Clicking **CPA Deck** still requires the admin application policy. Deck then checks local access and pool assignments.

### Connect and verify the admin hostname

1. Find your Zero Trust team domain and this application's [audience tag (AUD)](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/). For `example.cloudflareaccess.com`, the wizard needs `example`. The AUD identifies this Access application. Keep the connector token and signing material out of forms and screenshots.
2. In **Networking → Tunnels**, [connect a tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/) on the Linux host. Use **Routes → Add route → Published application** for the admin host. During guided setup only, point it to `http://127.0.0.1:18742`. Check the [origin Host header](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) matches `deck.example.com`. Keep the original HTTPS indication and the Access JWT. Keep origin ports private.
3. From a signed-out browser, open `https://deck.example.com/ops/setup/?lang=en`. Access should challenge you before anything reaches Deck. Until the launcher starts, an authenticated request may reach an unavailable origin. If an anonymous request reaches setup, remove the route and fix Access first.

Deck verifies the signed assertion, issuer, audience and time limits. A forwarded email header alone is insufficient. The installer binds the **one owner** you name in the terminal. A visitor cannot claim ownership by signing in first.

### Sign in and manage your methods

- **First sign-in.** If you have no passkey yet, enroll an authenticator as above and select **CPA Deck** in the portal. Choose email sign-in. When prompted, enter the PIN from the email followed by the code from your authenticator. An enrolled passkey also works on its own.
- **Add a passkey.** On the Access sign-in page, select **Sign in with a passkey → Don't have a passkey? Set one up**. Verify your identity and save the passkey on your device. Test it in a private window and keep a working backup method.
- **Daily use.** Bookmark the admin home page. Select **Sign-in security** at the bottom left in Deck. On mobile, open the menu first. Under **Account** in the portal, manage your authenticators in **MFA Devices** and passkeys in **Passkeys**. Select **CPA Deck** to return. Keep authenticator secrets, verification codes and Cloudflare tokens out of Deck.
- **Expired session.** On the pool chooser, select **Sign in again**. In an open workspace, choose **Renew in a new tab**. Return after signing in and select **Verify access** if needed. Deck pauses background polling while you renew. Check the current record before retrying an action whose result is uncertain.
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

1. **The owner assigns pools in Deck.** Open **Administrators → Add pool admin**. Enter the person's sign-in email and profile. Assign **Spruce**, review the actions and save. Managed sites must enable `administrators` first.
2. **The Cloudflare administrator allows the email.** In Zero Trust, go to **Access controls → Policies → Rule groups**. Edit the group shared by the two applications. Append the same email under **Include → Emails** and save. Keep the other addresses. This updates both policies on Deck and the portal policy. Pool admins need no Cloudflare dashboard access.
3. **Invite the person.** Share your team portal root, such as `https://example.cloudflareaccess.com/`. Let the recipient enroll their own devices. Keep sign-in links with query parameters, QR codes and verification codes private.

**Example**　To let one person manage limits for Spruce, assign Spruce and select **Manage per-key limits**. Check the changes before saving. Choosing a new role replaces all individual adjustments.

New admins start as **Daily admin**. Click anywhere on an action label to toggle it. **?** shows help. **Restore permissions** returns the selection to the one you opened. **Save permissions** applies it to all assigned pools, including later assignments and retained pools when reactivated. Site settings can limit which actions are available.

In **Pool overview** or **Usage**, open **Display settings**. All active pool admins can change these settings in their assigned pools. The owner can change them in any pool. No separate grant is needed. Admins of a pool share the settings. Other pages pick them up on their next refresh.

- **Show exact weekly quota** appears only when the site allows weekly quota publication for the pool. Turn it off to keep the public pool status while withholding weekly percentages, plan groups and account counts from the public response. Admin quota details, usage and rankings are unaffected.
- **Extra Codex reset** requires the site to allow TiboSay lookups. The setting applies to the pool's dashboard and its public usage page if enabled.

**Every active admin** can add provider keys, connect upstream accounts and refresh account quotas for their assigned active pools, subject to site and pool settings. These actions have no individual switches. An admin can create a provider group or append a key to an existing group and see masked suffixes and model information. Refreshing quotas can trigger existing credit protection. Manually redeeming a reset still needs a separate grant.

**Review assignments before upgrading.** Admins who were read-only or had any of these three actions removed gain them too. Remove the relevant assignments or revoke access before upgrading if this scope is inappropriate. An old empty grant does not acquire member editing, model retrieval, short tests or key issuance.

**All three presets** also include viewing pool status, members, masked keys and recorded usage and costs by person and key. A masked key helps identify an entry but cannot authenticate requests. Admins can edit local names and aliases, list models and test a supplied key or saved credential. Listing models generates no content. A confirmed test sends one potentially billable request.

**Shared members.** Only the owner can change their names or aliases. Edits apply to every linked pool, including paused pools. Each pool controls whether its aliases are public. Matching names appear together in the list. Profiles with different IDs remain independent.

In standalone mode, a key can reappear after its pool membership expires. If the member still belongs to another pool, the owner must match the original name exactly. Alias matching ignores case and preserves the original spelling. This restores the link in the current pool only. Pool admins can reopen **Members & keys** to refresh edit access.

**16 adjustable permissions** are cumulative across the columns. Each action can be changed individually.

| Area | Daily admin · 1 | Advanced admin · 8 more | Pool lead · 7 more |
| --- | --- | --- | --- |
| [Provider keys](MANAGED_EN.md#provider-keys) | — | Replace | Reveal, delete, edit models for clients |
| [Upstream accounts](MANAGED_EN.md#upstream-sign-in) | — | Edit priority and note | Enable or disable, delete |
| [Fast forwarding](MAINTENANCE_EN.md#allow-fast) | — | — | Manage Fast |
| Quotas | — | Redeem a reset, manage credit protection | — |
| Members and keys | Issue client keys | Revoke client keys, remove members with no active keys | Reveal existing client keys |
| Budgets and concurrency | — | Manage per-key limits, edit pool issuance defaults | — |

The **Advanced admin** preset now includes 9 optional actions. Upgrades preserve existing optional grants and exceptions. Select the role again to apply the entire new preset or toggle only the required actions. **Manage Fast** affects all users in the pool and stays exclusive to the Pool lead preset unless granted individually.

<details>
<summary>Which actions need more than one permission?</summary>

- Adding a new provider includes choosing initial models. Appending or replacing a key keeps the group’s model settings. Replacement alone keeps the old value hidden. For custom configurations the owner can open the provider list in CPA.
- **Auto-pause & resume** under **Upstream settings** requires credit protection rights. Immediate recovery of an automatically paused account also requires account status rights. Protected accounts cannot be deleted directly. A manual reset can use a credit and leaves the account disabled until separately cleared for use.
- Rotation requires both issuance and revocation. In standalone mode, if an imported key has a placeholder name, set the member’s full name in **Members & keys** to make rotation available. Standalone sites reject renaming a member to the reserved placeholder “未命名”. Existing profiles with that name are preserved. Deck verifies the new key before revoking the old one. Existing connections may continue. The new key starts with its own allowance and the historical ledger remains intact.
- The last 24 or 72 hours of spending follow ledger timestamps. Viewing a budget, current-period spending, remaining allowance and concurrency requires **Manage per-key limits**. Key defaults only affect future keys.
- Open **Members & keys → Bulk limits**. Select up to 50 keys from one pool. The amount and concurrency apply separately to each key. **No change** keeps existing values. Use **Remove limit** to remove a cap. Pick a period for a first budget. Check the count outside the current filter, individual changes and skipped keys.
- Deck saves one setting at a time, concurrency first and then budget. A conflict or an uncertain result stops the batch. Confirmed changes remain in effect. Check the original request ID under pending operations before reviewing unsent items again. To keep current spending in the same window, retain the period when changing the amount. Changing the period or enabling a removed budget starts a new cycle. Billing history remains intact. Closing a tab leaves confirmed edits in effect. Pending IDs can be recovered within the same session. After a new sign-in or restart, check the actual settings and operation history first.

</details>

On managed sites, pool admins work entirely in Deck. Even a pool lead cannot enter the CPA, Billing or Keeper panels, change site settings, manage admins, inspect raw logs or run pool diagnostics. Protect separately hosted panels with their own access rules. Both modes use the same presets. Check [standalone settings](CONFIGURATION_EN.md#pool-settings) or [managed features](MANAGED_EN.md) for prerequisites.

**Batch permissions apply to people and leave their pool assignments intact.** If you filter by Spruce and select someone managing both Spruce and Ocean, the change applies to both pools.

1. **Choose people.** Search by name, email, pool or existing permission. **Select active** includes only matches with an enabled pool. Selections survive filter changes. Check **View selected** and choose **Next**.
2. **Set permissions.** Use **By action** for individual changes. Each row shows how many selected people already have the permission and starts at **Keep**. Choose **Allow** to add the action or **Remove** to take it away. Use **Replace all** to apply a full preset, including its basic actions. It replaces personal exceptions.
3. **Review changes.** Check additions, removals and skipped people before saving. Reload if the roster or pools have changed. If the result is uncertain, check the current list before attempting another change.

Clearing all optional actions still leaves the role's basic actions. Select **Revoke access** to end someone's admin access.

### First sign-in as a pool admin

1. Open the team portal link you received. Sign in with your passkey if you have one, or use the PIN sent to your approved email.
2. If you have no authenticator yet, open **Account** at the top right and select **MFA Devices → Add an MFA device**. Scan the QR code with your authenticator app, then enter its six-digit code. Keep the QR code and verification codes private.
3. Select **CPA Deck**. Use a passkey or, when prompted, enter the email PIN followed by your authenticator code. For everyday use, open the admin home page, for example `https://deck.example.com/`.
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

**Revoke access and clean up the roster separately.**

1. Select **Revoke access** in Deck and verify that the old tab's next management request is denied. To stop model calls, revoke the relevant client keys separately.
2. If the person no longer needs to sign in, ask the Cloudflare administrator to remove their email under **Include → Emails** in the shared rule group. Keep the group and other members. For immediate sign-out, verify the person under **Team & Resources → Users** and select **Action → Revoke**. Check the impact first. This ends [that user's sessions across all Access applications in the account](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/#revoke-user-sessions).
3. In managed mode, keep a revoked entry to grant access again, or have the owner select **Delete** and confirm. Deletion clears that Deck admin entry only. To restore access later, add the person again. Members, keys, usage and Cloudflare grants remain intact. Standalone mode already removes the roster entry on revocation.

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

The screenshot shows an earlier demo. Starting with 0.14.0, the footer shows the [Deck time zone](CONFIGURATION_EN.md#deck-time-zone) so visitors see the same times across regions. Enabled forecasts appear above the pool status when available. Visitors still see the pool status, including Codex quota limits when known, if you turn off exact weekly quotas.

| Check in a clean session | Expected result |
| --- | --- |
| Anonymous admin URL or API | Sign-in or denial, no management data |
| Access identity with no Deck role | No console data or writes |
| Pool admin opening an unassigned pool, including by direct URL | No data or changes for that pool |
| Visitor at `https://usage.example.com/demo/` | Only opted-in fields for this pool, identical whether or not an admin is signed in |
| Management URL on the public hostname or an unpublished pool | No private view or pool data |

For access problems, compare hostname, route, approved email, AUD and pool assignment privately. Preserve the original owner and state when [upgrading or restoring](UPGRADE_EN.md).
