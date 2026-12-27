# Approved public Editor, Web Runner and private Admin checkpoint — 2026-12-27

This is an operational record, not a new deployment script or permission grant.
The public backend revision confirmed by the protected deploy and live status
was **3a79f19f65ec5ec7ca0ec9e883677f1988c51c45**,
[PR #76](https://github.com/fabjoncela/cafelauncher-backend/pull/76),
[deployment run 52128020537](https://github.com/fabjoncela/cafelauncher-backend/actions/runs/52128020537).
Related reviews [#67](https://github.com/fabjoncela/cafelauncher-backend/pull/67)
(scoped password editor), [#69](https://github.com/fabjoncela/cafelauncher-backend/pull/69)
(passive Runner check), [#70](https://github.com/fabjoncela/cafelauncher-backend/pull/70)
(ingress/opaque CFG), [#73](https://github.com/fabjoncela/cafelauncher-backend/pull/73)
(recent ACK, socket cleanup and private diagnostics) and
[#74](https://github.com/fabjoncela/cafelauncher-backend/pull/74)
(dedicated private Admin) are predecessors included in that public source.
The private Home dashboard and dedicated Admin are separately installed
services; a public revision alone does not attest either running identity.

## Separate surfaces and service ownership

| Surface | Existing route | Local service | Authority |
|---|---|---|---|
| Public Cafe web app | HTTPS Funnel :10000 -> loopback :8090 | cafelauncher-backend.service | Anonymous reads and normal Runner action tickets; separately scoped password editor |
| Private Home Remote | HTTPS Tailscale Serve :9443 | cafe-home-remote.service (owner user service) | Owner-only dashboard; separate paired Windows device credential, fixed jobs and local consent |
| Private Profile Admin | HTTPS Tailscale Serve :9444 -> loopback :8766 | cafe-profile-admin.service (nonroot system service) | Exact private owner + Host/topology; operation/profile-bound CSRF and fixed peer-verified local IPC |

Public /admin/profiles is intentionally absent (404). Dedicated Admin has no
public Funnel mapping, Home pairing, wake, jobs or Windows execution.
The existing Home Settings link opens the dedicated admin only; the old inline
admin mode is off. Its link sends only the exact private Home origin as Referer
for same-site, user-activated top-level navigation to the bare list; if privacy
settings strip required provenance, open the verified private Admin URL
directly rather than loosening admission. No public route reaches the private
administrator.

The system Admin service retains PrivateTmp, ProtectHome and NoNewPrivileges
but uses host UID mapping so both directions of SO_PEERCRED can verify exact
nonroot peer UIDs on /run/cafelauncher-profile-admin/admin.sock. The protected
runtime directory, named ACL and exact mode/peer checks remain mandatory.
See [the separate Admin runbook](PROFILE-ADMIN-DEPLOYMENT.md).
Do not change the Home user-service namespace, create a privileged proxy,
add another user, or route public Funnel to this socket/service. Existing Cafe,
Home, mirror, Docker, Jellyfin/Stremio, Tailscale and Cloudflare services and
routes are outside the editor rollout. No root credential, owner login,
environment file contents or device credential belongs in Git.

## Player editing and reset flow

The public root shows **Edit Profile** when the editor feature is enabled.
A player chooses one supported profile and signs in on /editor with that
profile's own password, not the Windows/Steam/FACEIT account, private Home
pairing, old owner bearer, sync/publish token or Tailscale membership.
Ordinary public Web Runner buttons remain anonymous. NFC-normalized passwords
require at least 8 characters and at most 256 UTF-8 bytes. Sign-in and reset
use matching password policy; reset offers an explicit password-visibility
toggle. Only salted scrypt-v1
verifier and generation are stored. The scoped cookie, exact origin/Host,
Fetch Metadata and CSRF checks, generation recheck and expiry apply to each
editor save or receipt replay. A sign-out ends that scoped session. Other
profile writes are unauthorized; switching profile requires its own sign-in.
Revision + base-digest CAS prevents stale saves, exact pending-request replay
is idempotent, graphics history restoration is draft-only, current CFG remains
opaque in public saves, and canonical DisplayPolicy is read-only ApplyPreset.
An explicit same-origin Apply uses the existing revision-pinned public Runner
ticket path; saving does not execute Windows actions.

The owner opens Profile Admin from private Home Settings, chooses the exact
profile and deliberately issues a 15-minute one-time reset link. The grant
is hash-only at rest; URL uses /profile-reset#opaque-fragment. Opening or
previewing the URL does not consume it, the client strips the fragment
immediately, and same-origin JSON reset commits password generation, grant
consumption and prior-session revocation atomically. A new deliberate issue
invalidates the previous grant. Nothing automatically delivers a link,
recovers plaintext passwords, logs grants, signs in, or retries an uncertain
reset. Confirm the intended profile with the owner (authoritative pre-consume
target preview is not yet implemented). Keep all actual credentials and
links outside the repository and diagnostics.

The approved production coordinates use these nonsecret setting keys:
- CAFELAUNCHER_EDITOR_ENABLED=1
- CAFELAUNCHER_EDITOR_AUTH_MODE=profile-password-v1
- CAFELAUNCHER_EDITOR_ORIGIN and CAFELAUNCHER_ACTION_ORIGIN: exact approved public HTTPS origin
- CAFELAUNCHER_EDITOR_ADMIN_ENABLED=1, CAFELAUNCHER_EDITOR_ADMIN_UID and CAFELAUNCHER_EDITOR_ADMIN_GID: exact separately approved IPC identity/ACL
- Dedicated service CAFE_PROFILE_ADMIN_DEDICATED_ENABLED=1 plus exact CAFE_PROFILE_ADMIN_SERVICE_UID, CAFE_PROFILE_ADMIN_PEER_UID, CAFE_PROFILE_ADMIN_OWNER, CAFE_PROFILE_ADMIN_ORIGIN, CAFE_PROFILE_ADMIN_HOME_ORIGIN and CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN in protected system configuration
- Home CAFE_PROFILE_ADMIN_LINK_ORIGIN: exact dedicated private HTTPS origin; old CAFE_PROFILE_ADMIN_ENABLED stays off

These are configuration names/approved pilot flags, not values for an
unrelated host; never print or commit identity/credential configuration.
Default-off, exact origins, scoped admission and separate owner approval remain
the rule for another deployment.

## Runner connection evidence (not process health)

Approved explicit mode is CAFELAUNCHER_RUNNER_READINESS_EXPLICIT_ENABLED=1
with CAFELAUNCHER_RUNNER_READINESS_ENABLED=0 and exact
CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION=0.7.17. A deliberate
Check connection opens only the existing check-only Windows handler; its
challenge has a 20-second one-use deadline and exact version/session/mode.
A genuine accepted ACK creates a separate same-session observation containing
only the verified version, acknowledgment time and expiry, bounded to 120
seconds and the session deadline. It contains no reusable challenge ID,
capability or action authority. On refresh/new tab using the same extant
browser session, the initial UI paints then a bounded passive GET can show
recent proof; it never opens an external protocol or repeats a failed check.
Fresh browser, absent/expired/changed-version/wrong-session/error evidence
remains Unknown, not Not installed and not current Windows/Steam/CS2 health.
Ordinary action confirmations, blocked uncertain outcomes, centered
“I checked this PC” recovery, and sanitized recent action details remain
separately scoped; no automatic replay. Release changes need independent
Windows acceptance and exact server coordinate approval, not relaxed matching.

## Verified deployment evidence and remaining gates

Protected backend deployment run above succeeded; live /status reported the
exact public source. Public root, /editor and /profile-reset returned 200;
public /admin/profiles returned 404. Owner private Home health/Settings and
dedicated Admin health/list returned 200; Home Settings showed the correct
Admin link, wrong owner/Host returned 403, and the dedicated IPC health passed
with the intended peer identity. Initial dedicated acceptance showed the
six profiles as unconfigured; this is a historical observation, not a
current claim. No actual password/reset grant or player save/Apply was
issued in that acceptance. The explicit 0.7.17 manual check was verified by
the owner before the recent-ACK rollout; source/hosted browser qualification
covers refresh and stale/foreign rejection. Initial browser detection still
cannot assert first-ever Windows installation without deliberate check.

Continue owner-approved real player acceptance, ingress resource/flood and
retention monitoring, per-profile password setup when desired, and actual
revision-pinned Apply only with deliberate authorization. No credentials or
real profile changes are appropriate for unattended smoke tests. Scrypt
slots, quotas, absolute body read deadlines and bounded rejected-audit
retention mitigate application abuse; they do not solve general public
connection/header pressure or authorized history growth. Use the existing
aggregate retention report, never raw credentials/CFG/grant rows. No automatic
accepted audit/profile history/receipt deletion is authorized.

Windows Agent, Controller/Starter, independent Center qualification and
remote actions have independent release/proof gates in Cs-script; do not
infer their status from this backend. No actual shutdown, new local
permission, pairing mutation, Starter enrollment or controller update is
authorized by this checkpoint.

## Rollback/update guard

Follow the protected public backend rollback; disable only the editor if
authorization, socket, compatibility or ingress acceptance fails. Safely
drain, verify ordinary SIGTERM cleanup of the exact owned socket inode;
unknown/stale nodes require independent no-listener/inode-specific recovery.
If dedicated admin must be removed, use the approved owner-only idle
maintenance, disable just its link and system unit and remove only its exact
private Serve mapping. Keep Home9443, public10000, existing services/data,
current profile history and credentials intact. Never reset all Serve/Funnel
routes, change Home pairing or sudoers, delete an unverified socket, or relax
UID/origin/cookie/CSRF rules. Dedicated root-owned Admin code updates require
their own authorized verified deployment/rollback route; the Home user
updater cannot write privileged system files. Runner check rollback is
explicit flag off; don't turn on automatic mode or silently change its
release coordinate.
