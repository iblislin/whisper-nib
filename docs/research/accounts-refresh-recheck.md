<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Ending access when somebody leaves the gate group: the refresh-token re-check (#29)

Written 2026-12-22. Decision of the maintainer (#29, 2026-12-22): the account service keeps a
refresh token per owner and asks the identity provider again on a schedule. This file holds the
evidence for it (part 1), what was built and its bounds (part 2), the attack side (part 3) and a
script for the live test that only the maintainer can run (part 4).

**Verdict.** Nothing in the documentation rules the approach out. For GitLab the source code shows
that it works. For Microsoft Entra ID the documentation says that a refresh returns a new ID token
and that authorization is evaluated again, but **no page found says in so many words that the
`groups` claim of a refreshed ID token is computed anew**, and one table contradicts the rest about
what that ID token is good for. **The live test of 2026-12-25 settled it: the refreshed ID token carries the current
groups** (results at the end of part 4). `recheck` stays off by default.

## 1. What the primary sources say

All pages read on 2026-12-22.

### 1.1 The standards

- **A refresh may return an ID token, and need not.** "Upon successful validation of the Refresh
  Token, the response body is the Token Response of Section 3.1.3.3 except that it might not contain
  an id_token." If there is one: `iss`, `sub` and `aud` must be those of the original, "its iat Claim
  MUST represent the time that the new ID Token is issued", and "it SHOULD NOT have a nonce Claim …
  however, if it is present, its value MUST be the same as in the ID Token issued at the time of
  the original authentication".
  ([OpenID Connect Core 1.0, 12.2](https://openid.net/specs/openid-connect-core-1_0.html#RefreshTokenResponse))
- **Rotation.** "The authorization server MAY issue a new refresh token, in which case the client
  MUST discard the old refresh token and replace it with the new refresh token. The authorization
  server MAY revoke the old refresh token after issuing a new refresh token to the client."
  ([RFC 6749, section 6](https://www.rfc-editor.org/rfc/rfc6749#section-6))
- **Storage.** "Refresh tokens MUST be kept confidential in transit and storage"
  ([RFC 6749, 10.4](https://www.rfc-editor.org/rfc/rfc6749#section-10.4)).
- **A stolen refresh token alone is not enough.** "For confidential clients, [RFC6749] already
  requires that refresh tokens can only be used by the client for which they were issued."
  ([RFC 9700, 4.14.2](https://www.rfc-editor.org/rfc/rfc9700#section-4.14.2)) This service is a
  confidential client: a thief also needs its client secret.
- **Refusal.** `invalid_grant` covers a refresh token that "is invalid, expired, revoked, …"
  ([RFC 6749, 5.2](https://www.rfc-editor.org/rfc/rfc6749#section-5.2)). It does not say which.

### 1.2 Microsoft Entra ID

| Question | What the documentation says | Settled? |
|---|---|---|
| Does a refresh return an ID token? | Yes: `id_token` is in the refresh response, "Only provided if `openid` scope was requested" ([auth code flow][code]) | yes |
| Does it carry the CURRENT groups? | On a refresh "Microsoft Entra ID then reevaluates its authorization policies. If the user is still authorized, Microsoft Entra ID issues a new access token and refresh token" ([revoke access][revoke]). Nothing found names the `groups` claim of the refreshed ID token | **no, live test** |
| May it be used for authorization? | Contradictory. For the first ID token: "confidential clients can use this token for authorization". For the refreshed one the same page says "An unsigned JSON Web Token … it shouldn't rely on them for any authorization or security boundaries" ([auth code flow][code]). We verify the signature every time, so an unsigned token would never confirm anybody: it would show in the test as `invalid_token` | **live test** |
| Too many groups | Above 200 groups in a JWT, nested ones included, "the groups claim isn't included in the token. Instead, it includes an overage claim": `_claim_names: {groups: src1}` and `_claim_sources` with a Microsoft Graph address, or `hasgroups: true` ([ID token claims][claims]) | yes |
| Avoiding that without permissions | Token configuration, "Groups assigned to the application": "includes only groups assigned to the application … recommended for large organizations due to the group number limit in token" ([optional claims][optional]). Two costs: "nested groups are not included and the user must be a direct member" ([group claims][groups]), and the group has to be assigned to the enterprise application | yes |
| Asking Graph instead | `POST /me/checkMemberGroups` works with the delegated permission `User.Read` ([Graph][graph]), so also without an administrator where users may consent. Not built: it is a second protocol for a case that configuration avoids | yes |
| How soon does a removal show? | Not stated for tokens. Dynamic groups are a separate delay: processing "can take more than 24 hours" in bad cases ([dynamic groups][dynamic]). Our bound starts when Entra itself knows | **no, live test** |
| Refresh token lifetime | "Refresh token lifetime isn't configurable"; 90 days for a confidential client, 24 hours for a guest who signs in with an email one-time passcode ([refresh tokens][refresh]) | yes |
| Rotation | "Refresh tokens replace themselves with a fresh token upon every use. The Microsoft identity platform doesn't revoke old refresh tokens when used to fetch new access tokens" ([refresh tokens][refresh]) | yes: a crash costs nothing here |
| What revokes them | For a confidential client: "Admin revokes all refresh tokens for a user" and a reset in the M365 admin center do; a password the user changes, and a password that expires, do not (table in [refresh tokens][refresh]). A disabled account: "the user can't gain new tokens" ([revoke access][revoke]) | yes |
| `offline_access` | "your app must explicitly request the `offline_access` scope, to receive refresh tokens"; on the consent page: "Maintain access to data you have given it access to" ([scopes][scopes]) | yes |
| Without an administrator? | "By default, all users are allowed to consent to applications for permissions that don't require administrator consent" ([user consent][consent]). `offline_access` is not in the list of admin-restricted examples ([scopes][scopes]). Two exceptions: a tenant that switched user consent off, and "Applications that require users to be assigned to the application must have their permissions consented by an administrator" ([user consent][consent]) | by default yes; **confirm in the tenant** |
| Error codes | An application reacts to `error`; `error_description` never, and the AADSTS numbers "should never be used by the client itself" ([error codes][errors]) | yes |

**The one that can hurt good users.** `invalid_grant` also arises where nobody lost anything: a
Conditional Access *sign-in frequency* policy ends the refresh token on schedule (AADSTS70043, "The
refresh token has expired or is invalid due to sign-in frequency checks by Conditional Access"), and
a new multi-factor demand is AADSTS50076. The documentation does not say which `error` value comes
with each, and tells us not to look at the numbers. That is why a refusal suspends and does not
revoke (2.1): in a tenant with a sign-in frequency of 12 hours for this application people may have to
sign in every 12 hours, but their keys survive. Such a tenant had better exclude the application from
that policy or leave `recheck` off. Part 4 has a step for it.

### 1.3 GitLab

- **`groups_direct` is in the ID token, `groups` is only in userinfo**
  ([GitLab as OpenID Connect provider](https://docs.gitlab.com/integration/openid_connect_provider/),
  the table of shared information). The gate this project documents uses `groups_direct`: fine.
- **A refresh returns a new ID token with the claims of that moment.** Not in the documentation; in
  the source. The library builds it on the fly: "Grants without one — e.g. refresh_token — reach here
  with it unset, so build a nonce-less ID Token on the fly"
  ([doorkeeper-openid_connect, `token_response.rb`][dk]), and GitLab's claim is a query at that moment:
  `o.claim(:groups_direct, response: [:id_token]) { user.direct_groups_full_paths }`
  ([GitLab, `doorkeeper_openid_connect.rb`][gl]).
- **A blocked user gets an answer WITHOUT an ID token**, not a refusal: the owner is looked up with
  `User.active.find_by(...)` ([same file][gl]) and the library skips the ID token when there is none
  ([token_response.rb][dk]). So a missing ID token cannot be "fine". Here it is "no verdict", and
  access ends after the grace period, not after an hour. (Blocking a user in GitLab may also revoke
  their tokens, which would be a refusal and end access at once; not verified.)
- **Rotation is strict**: a refresh "Invalidates the existing `access_token` and `refresh_token`"
  ([OAuth 2.0 API](https://docs.gitlab.com/api/oauth2/)). A lost answer costs the token.
- The refresh request must carry the `redirect_uri` of the sign-in (same page).
- **No `offline_access`**: GitLab always issues refresh tokens (`use_refresh_token`) and accepts only
  the scopes it has configured (`enforce_configured_scopes`,
  [`doorkeeper.rb`](https://gitlab.com/gitlab-org/gitlab/-/blob/master/config/initializers/doorkeeper.rb)),
  so asking for that scope would break the sign-in. The service asks for it only when the
  provider's discovery document lists it in `scopes_supported`.
- Refresh token lifetime: not stated on these pages. No administrator consent exists for this.

[code]: https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow
[refresh]: https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens
[claims]: https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference
[optional]: https://learn.microsoft.com/en-us/entra/identity-platform/optional-claims
[groups]: https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-fed-group-claims
[graph]: https://learn.microsoft.com/en-us/graph/api/directoryobject-checkmembergroups
[scopes]: https://learn.microsoft.com/en-us/entra/identity-platform/scopes-oidc
[consent]: https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/configure-user-consent
[revoke]: https://learn.microsoft.com/en-us/entra/identity/users/users-revoke-access
[errors]: https://learn.microsoft.com/en-us/entra/identity-platform/reference-error-codes
[dynamic]: https://learn.microsoft.com/en-us/entra/identity/users/manage-dynamic-group
[dk]: https://github.com/doorkeeper-gem/doorkeeper-openid_connect/blob/master/lib/doorkeeper/openid_connect/oauth/token_response.rb
[gl]: https://gitlab.com/gitlab-org/gitlab/-/blob/master/config/initializers/doorkeeper_openid_connect.rb

## 2. What was built

`server/accounts/recheck.py` (the worker and its state), `tokenbox.py` (encryption),
`oidc.py` (`refresh`, `Provider.judge`), and one table the gateway reads (`owner_access` in
`gateway/keys.py`). Off unless a provider in the list has `recheck: true`.

### 2.1 What each answer leads to

| The provider's answer | Owner |
|---|---|
| ID token, every gate holds | confirmed until now + grace (72 h) |
| ID token, the claim is there (an empty list counts) and does not satisfy the gate, and it is the gate this person last passed | **ended** (`gate_lost`): all keys revoked, one audit record each, all web sessions end, the token is deleted |
| ID token, the gate's claim is missing and nothing says why | **suspended at once** (`claim_missing`) |
| ID token, the gate is not satisfied but was changed since the person last passed it | **suspended at once** (`gate_changed`; `gate_unconfirmed` when none is on record) |
| `invalid_grant`, `consent_required` | **suspended at once** (`refused`); the refresh token is deleted |
| group overage; `interaction_required`; no ID token; an ID token that does not verify | nothing yet: the confirmation runs out after the grace period, then **suspended** |
| no connection, 5xx, 429, `invalid_client` (our secret expired) | the same, and the provider is asked less often (1 to 15 minutes) |

*Suspended at once* stops access exactly as fast as *ended*: the keys are refused, the web sessions
end, codes of the app sign-in are void. But no key is destroyed: a sign-in that passes the gate brings
them back, and so does the next check, if there is still a token to make it with. **A revocation
cannot be undone, so it needs proof**, and everything that can hit many innocent people at once is
not proof: a provider that leaves the claim out of refreshed tokens (1.2: nobody knows about Entra), a
mistyped group id, a Conditional Access rule, a restored backup. Each confirmation keeps the
fingerprint of the gate configuration it was made under; the order in the file does not matter.

Two consequences. Somebody who leaves their LAST group in Entra has no `groups` claim at all, so an
ordinary removal is often a suspension; so is one with "Groups assigned to the application" when that
was the only such group. An administrator who wants those keys gone runs `keyctl revoke --owner`.
And one mistake still looks like proof: changing, in Entra, WHICH groups the claim carries, so that it
is there without the gate's group. Switch `recheck` off for such a change.

A sign-in whose verified ID token fails the gate has the same consequences: it is the same knowledge,
earlier.

### 2.2 The bounds

- **Ordinary removal: 61 minutes** after the provider knows. The check comes at most one interval
  (60 min) after the last one, the worker looks every 30 s, the gateway caches a key for 30 s.
  Checks run one after another, so with many owners add the length of the queue (one HTTPS request
  each). The web session ends with the check itself, there is no cache.
- **The provider cannot be asked: 72 hours** after the last successful check, to the second: the
  gateway compares the time on every request, also for a key in its cache.
- **This service does not run: the same 72 hours.** "Suspended" is not a flag that a worker sets; it
  is a time that the gateway reads. If the account service crashed for good, access still ends.
- **Owners from before the re-check: 14 days**, below.

### 2.3 Why 72 hours

The grace period protects people from OUR trouble (an expired client secret, a firewall change, an
outage), and what breaks on Friday evening is seen on Monday. A shorter period turns such a fault
into a lock-out of everybody; a longer one only prolongs access for somebody who was removed during
exactly that fault. The person removed cannot cause the provider to be unreachable. (They can cause
overage, 3.3.)

### 2.4 Rotation and crashes

The new token is stored before the ID token is even looked at.

| The process dies ... | Then |
|---|---|
| before the request | the token is good; the next check works |
| after the provider rotated, before we stored | GitLab: the old token is dead and refused, so the person is suspended (`refused`): keys kept, signing in resumes. Entra: the old token still works, nothing happens |
| after storing, before the verdict | checked again with the new token |
| before the verdict is carried out | checked again, same verdict |
| after the revocation, before the audit log | the revocation and its records are one transaction (`access_events`); the next round copies them. In the worst case a record appears twice, never not at all |

After **restoring a backup** every GitLab token in it is dead: the first round suspends those people
until they sign in.

### 2.5 Several processes

A check takes a lease on the row (180 s) and every result is written only while the lease is held.
A sign-in or a sign-out takes the lease away, so a refusal of an old token cannot undo a sign-in
that happened meanwhile. SQLite serialises the writers; one host, as before.

### 2.6 Sessions

The cookie stays stateless but carries the owner's *generation* number, compared with the database
on each request. Ending somebody's sessions is adding one. A key request that passed the check just
before is refused by the same number inside the transaction that would create the key, and
one-time codes of the app sign-in are deleted with it.

### 2.7 When the refresh token is deleted

- access ended, or the token was refused;
- the owner has no usable key and no session any more (last key revoked or expired and the session
  over, or signed out).

**Signing out does not delete it while the owner still has keys.** The issue text could be read that
way, but then everybody who signs out after making a key, which is the normal thing to do, would
lose the key 72 hours later. Signing out does end ALL web sessions of the person now (for a
re-checked provider), copied cookies included.

### 2.8 Owners from before

An owner with usable keys and no sign-in since `recheck` was switched on has no refresh token. They
get 14 days from the first start; the keys page asks them to sign in again and names the date; after
it their keys are suspended (not revoked), and signing in resumes them. The gateway also puts the
time in the `X-WhisperNib-Sign-In-By` header of every transcription (`docs/api/openapi.yaml`), and the
desktop app shows a tray notice once a day, in the words of its expiry reminder. An older app ignores
the header: tell people by other means too when you switch it on. The header (and the page's notice)
is there only while a new sign-in would help, so not for group overage or a provider that is down. A key an administrator issued with
`keyctl` for `<provider>:<subject>` counts as that person's; use an owner outside the provider list
(for example `service:backup`) for keys that belong to no person.

A provider that gives no refresh token at a sign-in is treated the same with the 72 hours, and the
log says so.

### 2.9 Switching it off, and removing a provider

Remove `recheck: true` and start the service once: it deletes the tokens and lifts the time limits of
everybody who **has access at that moment**. Who is suspended stays suspended, because they may have
left; the next sign-in that passes the gate lifts it, with no limit from then on. **Do not just stop
the service**: the limits stay, and everybody is suspended within 72 hours.

Taking the whole provider out of `providers.yaml` does the same, but its people can no longer sign
in. Those with access keep their keys until the keys expire, and nobody checks them any more. The
administrator decides about each of them with `keyctl` in the gateway's container (the web page can
only revoke single keys):

| To | Command |
|---|---|
| see who is suspended | `python -m gateway.keyctl list` |
| take everything away | `python -m gateway.keyctl revoke --owner PROVIDER:SUBJECT` |
| let a suspended person in again | `python -m gateway.keyctl resume --owner PROVIDER:SUBJECT [--days N]`, 14 days by default |

`resume` always sets a time, never "for ever", because it can be used on a re-checked provider too (a
long outage), where the next check decides again. For a provider that is not re-checked the next
start of the account service lifts that time like every other one in the future: resuming somebody
there means trusting them until their keys expire.

## 3. The attack side

### 3.1 What a thief gains

| Stolen | Gain |
|---|---|
| the database (or a backup) | key hashes of 256-bit random keys (nothing to guess) and refresh tokens under AES-256-GCM: nothing usable. Who the owners are (`sub`, key names) was in it before |
| the key file alone | nothing |
| database and key file | the refresh tokens in clear, which still need the client secret (1.1). But that secret lies in the same directory, so whoever reads the whole host has it: they can then get ID and access tokens for the granted scopes, `openid` and `profile` by default. That is the person's name and groups, not mail or files. **Do not add scopes to this application.** Keep the key file out of the backup that holds the database |
| write access to the database | everything, as before (issue a key, extend `valid_until`). Encryption does not help here. A token copied to another owner's row does not open: the owner is authenticated with it |
| a session cookie | the session, until it expires (8 h), the person signs out anywhere, or access ends. New: signing out kills copies |
| an API key | that key until it is revoked or the owner loses access. The key alone gives no session |

Deleted tokens are overwritten in the file (`secure_delete`). The write-ahead log may hold a copy
until SQLite's next checkpoint, and file systems and disks have their own memory; what is there
is encrypted.

### 3.2 Keeping access after removal

- *Making a key at the last moment*: closed by the generation check (2.6) and by deleting codes.
- *Signing in again*: the gate refuses, and that refusal ends or suspends the rest at once.
- *Waiting until the re-check is switched off*, or the provider is removed: a time that has passed is
  not lifted by either (2.9), nor by losing the last key or switching the re-check on again.
- *Being suspended instead of revoked*: the keys are refused just as fast. They work again only after a
  passed gate or an administrator's `resume`, so a removed person gains nothing from it.
- *A key under another identity*: an account at a second configured provider is another owner with
  its own gate. Remove the person there too.
- *A key passed on to a colleague*, or shared: it dies with its owner's access.
- *An administrator of this service* can issue nothing for others on the web page, but whoever has a
  shell runs `keyctl`. A `service:...` owner is never re-checked: review those by hand.
- *The admin role* (`account_admins`) is not deleted when access ends. It gives nothing without a
  session, and a sign-in needs the gate. If the person comes back, the role is there again.
- *The static key file* of the gateway has no owner and is outside all of this.

### 3.3 Abusing "no verdict"

Whoever can put themselves in more than 200 groups turns a loss into overage and gains the grace
period once: 72 hours from the last successful check, then suspended. It cannot be repeated,
because only a passed gate moves the time. "Groups assigned to the application" closes it.

### 3.4 Locking somebody else out

- Results are tied to the row, the token to the owner, and the `sub` of the new ID token must be the
  owner's: an answer about A cannot touch B.
- A denied sign-in ends access only for the `sub` of an ID token with a valid signature, our audience
  and our nonce. Nobody else can produce one.
- Whoever can revoke somebody's sessions at the provider (an administrator there) can end their
  access here. That is the feature.
- A refresh that always fails for one owner puts that owner at the back of the queue; the others are
  still asked.
- **Whoever controls the provider or its signing key decides who has access**, as with the sign-in.

## 4. Live test in a real Entra tenant (for the maintainer)

About an hour of work, spread over two hours of waiting. It uses its own application, group and
test user, so nobody else is affected. You need the roles Cloud Application Administrator, Groups
Administrator and User Administrator, or do it in a test tenant.

**Set-up**

1. Entra admin center, *Entra ID > Groups > New group*: a security group `whispernib-recheck-test`,
   assigned membership. Note its object id. Create a second one, `whispernib-recheck-other`. Create a
   test user (or use one you may disable) and make it a **direct** member of both: with the second
   group its token still has a `groups` claim after step 4.
2. *App registrations > New registration*: `WhisperNib recheck test`, single tenant, redirect URI
   (Web) `http://localhost:18182/callback/entra`. Note the client id and the tenant id. Create a
   client secret with the shortest lifetime; put it into a file, as `deploy/compose/README.md` says.
   Do not add API permissions and do not grant admin consent: that is part of the test.
3. *Token configuration > Add groups claim > Security groups*, for the ID token.
4. Start a throw-away server with the account service on `localhost` (compose README, "Option B").
   In `providers.yaml`: the `tid` gate, `{claim: groups, contains_any: [<group object id>]}` and
   `recheck: true`. Make the key file (README) and set in `.env`:
   `ACCOUNTS_TOKEN_KEY_FILE=/etc/whispernib/accounts/token-keys`,
   `ACCOUNTS_RECHECK_INTERVAL_MINUTES=5`.
5. In a second terminal: `docker compose $FILES logs -f accounts`.

**Steps**

| # | Do | Expect | If not |
|---|---|---|---|
| 1 | As the test user (private window) open `http://localhost:18182`, sign in | A consent page that the user can accept alone; then the keys page **without** "Please sign in again" | "Need admin approval": the tenant restricts user consent; an administrator has to consent once. The notice is there: no refresh token came |
| 2 | Create a key; `curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <key>" http://127.0.0.1:18180/v1/models` | `200` | |
| 3 | Wait 11 minutes | No `re-check provider=entra:` warning in the log; the key still answers `200`; still no notice | `invalid_token`: the refreshed ID token is unsigned or otherwise unlike the first one. `no ID token in the answer`: none came. **`access suspended ... reason=claim_missing` and `401`: Entra leaves the groups out of refreshed tokens.** In all three cases **the approach does not work as built: stop, and report which** (nothing is lost: with `recheck` off, a sign-in brings the key back) |
| 4 | Remove the user from `whispernib-recheck-test` only; note the time. Repeat the `curl` every minute | Within about 6 minutes `access ended provider=entra reason=gate_lost keys=1` in the log and `401`; the browser is signed out; `/admin` (or the audit table) shows one `key_revoked` and one `access_ended` | Still `200` after an hour: the refreshed token carries old groups. **This is the question the documentation left open.** Note how long it took, if it came at all |
| 4a | Add the user again, wait until a sign-in works, make a new key. Remove the user from **both** groups | `access suspended ... reason=claim_missing` and `401` within about 6 minutes; `keyctl list` says `suspended` | `gate_lost`: Entra sent an empty list; good, report it |
| 4b | Add the user to both groups again and only wait | The same key answers `200` again within a few minutes, without a sign-in (`access_resumed` in the audit log) | It needs a sign-in: report it |
| 4c | Change one character of the group id in `providers.yaml`, recreate `accounts`, wait 6 minutes; put it right, recreate, wait 6 minutes | `access suspended ... reason=gate_changed` and `401`, then `200` again with the same key | Anything revoked: report it |
| 5 | Disable the account (*Properties > Account enabled* off) | `re-check provider=entra: refresh_refused`, then `access suspended ... reason=refused` and `401` within about 6 minutes | `refresh_interaction`: Entra answered `interaction_required` for a disabled account; report it |
| 6 | Enable the account and sign in: the same key answers `200`. User > *Overview > Revoke sessions* | As step 5 | |
| 7 | Sign in. Put a wrong value into the client secret file, restart `accounts`, wait 11 minutes, put the right one back, restart | `refresh_client_refused` in the log, the key answers `200` all the time | Anything revoked: report it |
| 8 | Only if your tenant uses Conditional Access *sign-in frequency*: apply it (1 hour) to this application, sign in, wait 70 minutes | Unknown. Note the log line | `access suspended ... reason=refused` means that people in such tenants must sign in that often, or the application must be excluded |
| 9 | With the user suspended (step 5 again), remove `recheck: true`, recreate `accounts` | The key still answers `401`; after the account is enabled and the user has signed in, `200` | `200` before the sign-in: report it at once |

If step 1 says nothing about overage, that is right: it needs a user in more than 200 groups and is
covered by the automated tests.

**Remove everything**

1. `docker compose $FILES down -v` for the throw-away server; delete its `secrets/` directory
   (`shred -u` the client secret and the key file).
2. Entra admin center: delete the app registration `WhisperNib recheck test` (*App registrations >
   Deleted applications > Delete permanently*), check that no *Enterprise application* of that name
   is left, delete both groups, delete the test user or enable the account again.

**Results, 2026-12-25** (Entra ID, 0.4.0-rc.10, a check every 5 minutes, a person who is also in other groups):

| Step | Result |
|---|---|
| 1 | As expected. The person could consent alone; no notice to sign in again |
| 2 | As expected |
| 3 | As expected. The key was accepted for 21 minutes over several checks, no line in the log |
| 4 | As expected. Taken out of the group at 10:02:36; `access ended ... reason=gate_lost keys=1` at 10:05:52, the next check, 3 min 16 s later. The key was refused, `keyctl list` says `revoked` |
| 4a to 9 | Not tried: no claim at all, a changed gate, a disabled account, revoked sessions, a wrong client secret, sign-in frequency. The automated tests cover them with a stand-in provider |

For GitLab the same script applies with an *Application* (scope `openid`, confidential, the same
kind of redirect URI) and `gate: {claim: groups_direct, ...}`. Step 5 is "block the user": expect
either `refresh_refused`, or `no ID token in the answer` and a suspension after the grace period; note
which. Step 4a: GitLab should send an empty list, so expect `gate_lost`.

## 5. Decided, and open

- Decided in the review of 2026-12-23: a refusal (`invalid_grant`, `consent_required`), a missing claim and a changed
  gate suspend; only proof revokes. This replaces "refused means revoked" of the issue's comment.
- Open: should overage be solved with Microsoft Graph (`User.Read`)? Recommendation: no, "Groups assigned
  to the application" is enough until somebody needs nested groups with more than 200.
