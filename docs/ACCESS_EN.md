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

Open `https://deck.example.com/?lang=en`. Check **Global admin** and the selected pool. If you manage multiple pools, switch using **Current pool** in the sidebar. Repeat in a signed-out window to check the Access challenge. The old setup URL must no longer offer an installer.

**Bookmark only the admin site’s root `/`.** Deck chooses the page after sign-in. Use that same root while a managed site is [migrating its gateway](MANAGED_EN.md#migrate-the-admin-entry).

| Page after sign-in | Who can use it |
| --- | --- |
| Site admin `/admin/` | Only the owner, who can also enter any enabled pool |
| Select a pool `/pools/` | Lists the enabled pools assigned to the current admin |
| Pool workspace `/pools/<internal-slug>/` | Both roles use the same URL. Each sees actions granted for this pool. |

**Prepare the pool.** Skip this step if an upstream already works. Open **Manage upstreams** in the sidebar and add an account under [Upstream accounts](MANAGED_EN.md#upstream-sign-in) or a key under [Provider keys](MANAGED_EN.md#provider-keys). For standalone sites, [configure the pool](CONFIGURATION_EN.md#pool-settings). Provider keys require `upstream`. Codex sign-in requires `codex_login`. To sign in to other providers, enable both. Keep sign-in links, callbacks and device codes private.

You can copy the address even if the local page fails to load. If parameters are missing or the URL belongs to another sign-in, paste the full address from this attempt in the original dialog. If submission is unconfirmed, check the account in CPA before starting over. Never resend or share the callback.

**Prepare the model address.** With an existing gateway, verify its external HTTPS URL and set [`api_url`](CONFIGURATION_EN.md) for that pool. On a new managed site, arrange DNS and TLS for the API hostname. [Render and review the gateway](MANAGED_EN.md#3-export-pages-and-review-the-gateway) before enabling it. Route only approved model paths to CPA. Keep native management ports private. The example pool **Spruce** uses the code `demo`, so the managed example ends in `/api/demo/v1`. A displayed URL is not a connectivity test.

## 4. Assign and check a pool

1. **The owner assigns pools in Deck.** Open **Administrators → Add pool admin**. Enter the person's sign-in email and profile. Assign **Spruce**, review the actions and save. Managed sites must enable `administrators` first.
2. **The Cloudflare administrator allows the email.** In Zero Trust, go to **Access controls → Policies → Rule groups**. Edit the group shared by the two applications. Append the same email under **Include → Emails** and save. Keep the other addresses. This updates both policies on Deck and the portal policy. Pool admins need no Cloudflare dashboard access.
3. **Invite the person.** Share your team portal root, such as `https://example.cloudflareaccess.com/`. Let the recipient enroll their own devices. Keep sign-in links with query parameters, QR codes and verification codes private.

**One person can have different roles in different pools.** For example, assign Spruce and Ocean. Select Spruce in the permissions editor, choose **Advanced admin** and clear **Manage concurrency limits**. Select Ocean and keep **Daily admin**. Review both pools before saving. This admin can adjust capped budgets in Spruce, cannot change concurrency in Spruce and cannot change either setting in Ocean.

A newly assigned pool starts at Daily. Choosing a role replaces adjustments in the current pool. Switching pools keeps drafts. Click an action to toggle it or **?** for help. **Restore permissions** restores the current pool's selection from when you opened the editor. Saving keeps paused assignments intact. Use **Revoke access** to end all of this person's pool admin access.

Open **Public page settings** in the sidebar. The site controls which fields can be public. Each pool keeps its own choices, shared by its admins. Pages pick up changes on their next refresh.

- Active pool admins can independently show or hide pool status, exact weekly quota, account counts, plan types, usage totals, model statistics, rankings and recorded costs. Hiding weekly quota leaves the admin details intact. Where the site permits TiboSay lookups, **Extra Codex reset** affects both the dashboard and the pool's public page.
- The public page grant governs anonymous access and member aliases. With the page and rankings on, admins who manage budgets can separately publish the cap and period or remaining budget. Admins who manage concurrency can publish the concurrency limit. Closing the page or hiding rankings clears all public member limits. Confirm each again to republish it.

**Every active admin** can add provider keys, connect upstream accounts and refresh account quotas for their assigned active pools, subject to site and pool settings. These actions have no individual switches. An admin can create a provider group or append a key to an existing group and see masked suffixes and model information. Refreshing quotas can trigger existing credit protection. Manually redeeming a reset still needs a separate grant.

**Review assignments before first upgrading to 0.15.x.** Existing active pool admins start at the new Daily preset in each pool, including formerly read-only admins, advanced admins, leads and people with custom grants. Earlier additions and exceptions no longer apply. Revoke assignments in advance if issuing keys or running tests is inappropriate. The owner can grant extra rights per pool after the switch. See [upgrade and rollback](UPGRADE_EN.md#permissions-and-configuration-during-upgrades).

**All three presets** also include viewing pool status, members, masked keys and recorded usage and costs by person and key. A masked key helps identify an entry but cannot authenticate requests. Admins can edit local names and aliases, list models and test a supplied key or saved credential. Listing models generates no content. A confirmed test sends one potentially billable request.

**Manage members within one pool.** A person can have one key in each pool. Names and public aliases must each be unique within that pool. Add a distinguishing label for namesakes. If you manage several pools, select one before opening **Members & keys**. Matching names in different pools remain independent. Deck blocks edits to legacy shared profiles that could change other pools.

On standalone sites, replace a generated placeholder with the member's name before rotating an imported key. You cannot change a completed name to the reserved placeholder “未命名”. Existing profiles with that name are preserved.

**Existing native keys.** For an unassigned key, an authorized admin can select **Link member** and create a member or select a member without a key in this pool. Linking preserves the original key, budget and billing history. If a member already has multiple keys, review each key and its limits before choosing which to revoke. Deck leaves those keys intact during upgrades and blocks additional issuance.

**37 adjustable permissions** accumulate across columns. Daily starts with 2, Advanced with 19 and Lead with 37, each in addition to the seven basic actions above. The editor lists actions that the selected role can receive. Each action also depends on the deployment mode and enabled features.

| Area | Daily admin · 2 | Advanced admin · 17 more | Pool lead · 18 more |
| --- | --- | --- | --- |
| [Provider keys](MANAGED_EN.md#provider-keys) | — | Replace | Reveal, delete, edit models for clients |
| [Upstream accounts](MANAGED_EN.md#upstream-sign-in) | — | Edit notes, disable | Re-enable, delete, [manage Fast](MAINTENANCE_EN.md#allow-fast) |
| Quotas | Check available resets | Redeem a reset, enable credit protection | Disable protection, resume automatically paused accounts now |
| Routing | — | View settings, change strategy, reorder upstreams, change positive weights, set session affinity | Exclude or restore upstreams, interrupt the last upstream |
| Members and keys | Issue client keys | Revoke client keys, remove members with no active keys | Reveal existing client keys, link an unassigned key to a member |
| Budgets and concurrency | — | Set bounded budgets, set concurrency caps, apply bulk changes, set issuance defaults | Change the budget cycle, remove a budget cap, remove a concurrency cap |
| Pool settings and checks | — | View API check results | Run API checks, edit pool details, enable or disable the public page |

Daily admins cannot receive the seven routing grants. Only pool leads can receive immediate recovery of automatically paused accounts. Other actions can be adjusted individually. Deck checks the saved selection in the target pool. On managed sites, **View API check results** reveals sanitized results. **Run API checks** also requires view access and can send up to three billable model requests after confirmation. **Edit pool details** covers the display name and summary of a managed pool.

<details>
<summary>Which actions need more than one permission?</summary>

- Adding a new provider includes choosing initial models. Appending or replacing a key keeps the group’s model settings. Replacement alone keeps the old value hidden. For custom configurations the owner can open the provider list in CPA.
- Enabling and disabling **Auto-pause & resume** require separate grants. When disabling protection, wait for quota recovery or obtain both the account re-enable and immediate recovery grants. Protected accounts cannot be deleted directly. A manual reset can use a credit and leaves the account disabled until separately cleared for use.
- Interrupting the last upstream also requires the corresponding disable, delete or exclusion grant. CPA applies the routing settings for the current pool. Clearing an existing order requires both strategy and ordering permissions. Editing a note preserves the order.
- Rotation and reissuance after revocation require both issue and revoke permissions. Rotation replaces the old key in one CPA configuration write. Existing connections may continue. Billing cannot transfer current spending and in-flight requests to another key. Deck stops replacement if it finds a prior plan or concurrency limit, or cannot verify the records. If you suspect a leak, revoke the key separately. The last key in a pool is protected.
- Spending over 24 or 72 hours follows the ledger. Budget permission controls access to the budget cap, spending this cycle and remaining allowance. Concurrency permission controls access to that cap. Public display settings are separate.
- Open **Members & keys → Bulk limits** and select up to 50 members in this pool. Each must have exactly one linked key. Adjust amounts or concurrency within your permissions. Removing a cap requires the corresponding extra permission. Check selections outside the current filter, individual changes and skipped items before confirming.
- Deck saves concurrency first, then budget on each key. A conflict or uncertain result stops the batch. Confirmed changes remain in effect. Check pending operations by their original request IDs and preview unsent items again. Changing only the amount preserves spending. Changing the cycle or re-enabling a removed budget starts a new cycle and retains billing history.

</details>

On managed sites, pool admins work entirely in Deck. Even pool leads cannot enter the CPA, Billing or Keeper panels, change site settings, manage admins, inspect raw logs, change public codes or enable or disable pools. Protect separately hosted panels with their own access rules. Both modes use the same presets. Check [standalone settings](CONFIGURATION_EN.md#pool-settings) or [managed features](MANAGED_EN.md) for prerequisites.

**Select each person and pool explicitly in Batch permissions.** Selecting a person's Spruce assignment leaves Ocean untouched. This operation keeps pool assignments intact.

1. **Choose people and pools.** Search by name, email, pool or existing permission. **Select active** includes only matching active assignments. Selections survive filter changes. Check **View selected** and choose **Next**.
2. **Set permissions.** **By action** starts at **Keep** and shows how many selected assignments already have the permission. Review each role separately if a permission is unavailable at that level. **Replace all** applies a full preset and replaces exceptions in the selected pools.
3. **Review changes.** Check additions, removals and skipped assignments before saving. Reload if the roster or pools have changed. If the result is uncertain, check the current list before attempting another change.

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

1. Confirm the current pool. Before a daily admin can issue a first key, an authorized admin must save a finite USD budget, [cycle](CONFIGURATION_EN.md#key-budget-cycles) and concurrency limit in **Key defaults**. Edits leave existing keys unchanged.
2. Select **New CPA key** and enter the member’s name and public alias. With the relevant permissions, override **Limits for this key** without changing the defaults. The one-key rule applies to every admin, including the owner.
3. Wait for verification, then deliver the key and endpoint privately. Revealing the key again requires separate permission. For an uncertain result, check the original operation ID before taking further action.
4. A member remains in the pool for 30 days after revocation. Reissue from the existing member. If Deck cannot verify continuity, check the Billing bindings and history before proceeding. Do not issue under another name. After 30 days without an active key, the next verified check removes the pool membership. Manual removal keeps the name and alias reserved during retention. Usage history follows the original windows.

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

Skip this step for private groups. Use a **separate usage hostname** and select each pool to publish. If you can edit its settings, choose **Public page settings → Open public page** in the sidebar. Otherwise, choose **View public page** in the sidebar. In a signed-out window, check the link, such as `https://usage.example.com/demo/`, and what it shows. Share only that link with visitors. Keep admin usage reports, background API paths and the model client’s Base URL separate.

Even totals can reveal activity. If rankings are enabled, one person may appear alone. If public names are enabled, historical usage within the window can still show the original public name.

- **Standalone** — Set `site.public_host` and configure `public_slug` and `public_name` only for the chosen pools. Review the [model allowlist, quota and ranking options](CONFIGURATION_EN.md) and [optional Tunnel rule](../deploy/tunnel.example.yml).
- **Managed** — Set `site.public_host` and list internal pool IDs in `[public].pools`. Avoid `all_pools` if future pools must stay private. Leave models, weekly samples, rankings and aliases off unless approved. Review the [publication settings](MANAGED_EN.md#publication), export the pages with the intended public origin and install only the reviewed gateway routes.

Anyone with the address can still view a shared page. The standalone public host and new managed public gateway use `/robots.txt` to ask crawlers to skip the entire site. HTTPS pages also send a noindex header. A crawler blocked from fetching the page may never read that header. [Blocking crawls cannot guarantee removal from search results](https://developers.google.com/search/docs/crawling-indexing/robots/intro). Keep private data unpublished. For existing managed sites, see the [gateway upgrade steps](MANAGED_EN.md#crawler-rules-for-the-public-site).

<img src="images/usage-en-mobile.png" width="300" alt="Fictional public summary with optional quotas and numbered rankings enabled">

The screenshot shows an earlier demo. Starting with 0.14.0, the footer shows the [Deck time zone](CONFIGURATION_EN.md#deck-time-zone) so visitors see the same times across regions. Enabled forecasts appear above the pool status when available. Pool status, weekly quota, account counts and plan names each have a separate switch.

| Check in a clean session | Expected result |
| --- | --- |
| Anonymous admin URL or API | Sign-in or denial, no management data |
| Access identity with no Deck role | No console data or writes |
| Pool admin opening an unassigned pool, including by direct URL | No data or changes for that pool |
| Visitor at `https://usage.example.com/demo/` | Only opted-in fields for this pool, identical whether or not an admin is signed in |
| Management URL on the public hostname or an unpublished pool | No private view or pool data |

For access problems, compare hostname, route, approved email, AUD and pool assignment privately. Preserve the original owner and state when [upgrading or restoring](UPGRADE_EN.md).
