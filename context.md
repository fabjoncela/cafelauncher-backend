# CafeLauncher backend context

## Naming convention

Use the plain ASCII spelling **Cafe** for the brand everywhere, including page titles, UI text, code strings, and documentation. Keep **CafeLauncher** and **Cafe Home Agent** as their respective names. Do not add an accent to the final letter.

## Maintaining architecture context

Whenever implementation changes alter architecture, component relationships,
shared contracts or their ownership, update the relevant context section or
linked topic in the same change, including affected dependency navigation.
For contracts spanning this backend and
[Cs-script](https://github.com/fabjoncela/Cs-script/blob/main/context.md#maintainer-quick-index),
coordinate context updates in both repositories even if runtime changes are
needed in only one. Describe the actual reviewed contract and explicitly
distinguish plans, source changes, disposable fixtures, verified builds,
immutable publication, deployed service state and paired-PC acceptance. Never
record proposed or locally tested changes as live. Preserve the existing
security boundaries and use fresh deployment evidence for status claims.

## Optional mirror health IPC (source review only)

The [notification/health contract](home-remote/NOTIFICATIONS-DEPLOYMENT.md#mirror-only-local-rpc-source-review)
adds an explicitly disabled separate local same-UID Unix socket as a mirror-only
collector source. The backend role already owns its live SQLite directory and
allows SQLite normal WAL coordination while enforcing query-only single-row
publication-state reads. Collector retains its strict read-only backend-data
boundary, writes only the existing private closed projection, and uses Unknown
for unavailable RPC and unselected backup. Public profile/CFG/graphics routes,
private admin socket/authentication, notification consumer and legacy direct
collector mode are unchanged. The socket/unit provisioning and actual private
projection acceptance are separate deployment gates; source or CI success is
not evidence that monitoring is live.
The backend deploy-scope comparison now treats `backend_health_alerts.py` as a
runtime dependency even when it alone changes; standalone Home files, tests and
documentation retain their prior exclusions and the protected deployment gate.

The [consumer-only unit template](home-remote/cafe-home-notification-health-consume.service.in)
uses `PrivateTmp=no` because a per-user systemd private temporary mount can
implicitly remap the separate publisher UID to the overflow UID. The consumer
must observe and authenticate the real host publisher UID instead. The existing
strict projection owner/ACL checks, private state paths, NoNewPrivileges and
UMask remain in force; other units keep their original sandbox. This template
is source review, not installation or notification evidence.

## Optional daily verified backend backup (source review)
The existing manual backup remains unchanged. The optional published-only
producer copies the complete SQLite snapshot and only immutable assets named
by its copied database, excluding unpublished staging. A separate review
writer seals an independent root-owned copy, verifies it and atomically switches
a closed completion receipt. Explicit opt-in retention runs only after durable
selection and scratch identity readback under the original writer lock, preserving
the selected and prior verified snapshots plus the seven newest; failures leave
the committed selection and do not retry. Scratch inputs remain retained.
The opt-in v2 health projection reports backup integrity and genuine completion
age separately, with an independent stale/recovery phone incident. Existing
v1 static backup and mirror monitoring remain valid; rollback retains the new
backward-compatible consumer. See [producer review](deploy/DAILY-BACKUP-PRODUCER-REVIEW.md)
and [receipt/consumer contract](home-remote/NOTIFICATIONS-DEPLOYMENT.md#optional-automated-backup-selection-receipt-source-review).
See [retention review](deploy/DAILY-BACKUP-RETENTION-REVIEW.md) and
[disposable supervision fixture](deploy/DAILY-BACKUP-SUPERVISION-FIXTURE-REVIEW.md).
No scheduler, production retention, scratch cleanup or activation is enabled by
this source. Disposable supervision proves neither global FD absence nor actual
cleanup authority; production remains held pending independent cleanup acceptance.

## Optional combined mirror and completed-backup verification (source review)
The existing same-UID local mirror RPC collector remains mirror-only unless an
operator explicitly selects a genuine completed static snapshot in the separately
provisioned [private backup root](home-remote/NOTIFICATIONS-DEPLOYMENT.md#completed-backup-verification-with-local-mirror-rpc-source-review).
The verifier reads only that root-owned copy and its recorded release/tool hashes;
it never creates/restores a backup or reads the live backend database. Unsafe,
unselected, timed-out or changing evidence remains Unknown while fresh mirror
status continues. The existing Home projection and incident consumer are shared.

## Optional mirror Sentry incident observer (source review only)

The [private optional Sentry observer](home-remote/NOTIFICATIONS-DEPLOYMENT.md#optional-sentry-incident-logging-source-review-explicitly-disabled)
reuses only the existing fixed low-level Sentry transport from error_reports.py.
It reads the already committed closed mirror incident/recovery rows in the
private notification outbox with a read-only connection, keeps its own bounded
durable attempt ledger, and sends constant sanitized events only after explicit
opt-in. Neither collector/consumer, phone notifications, public relay/validator,
profile/CFG/JSON data nor existing service configuration is changed. Historical,
unknown, stale and ambiguous observations are not replayed. Exact sibling
transport source, independently staged unit/timer, and real operational
acceptance remain separate from source review.

## Starter epoch ledger storage (isolated source review)

The [independent Starter/Controller transition plan](https://github.com/fabjoncela/Cs-script/blob/main/home-remote/managed/STARTER-CONTROLLER-STABLE-IDENTITY-PLAN.md) requires a durable independent epoch. The new [review-only SQLite storage module](home-remote/starter_epoch_ledger_review.py) and [disposable fixtures](home-remote/test_starter_epoch_ledger_review.py) implement only the storage contract: explicit create-new fixture, closed canonical intent and receipt, strict schema/domain, append-only receipt chain, atomic epoch/receipt/controller CAS, exact operation-id idempotency before CAS, verified-pair observation contract, tombstones before a new pair generation, and forward rollback to a previously recorded exact image with its within-pair high-water version retained. The global epoch and exact image SHA/source/release identities continue across retired generations; a separately authenticated new pair/issuer seed has its own version floor (no cross-pair floor claim). Missing/malformed storage or mismatched active ledger/current pair is Unknown. A tombstone receipt may be recovered idempotently by the same authenticated current pair before rotation; earlier receipts and old pair after rotation cannot be recovered as authority. Stored/Historical results are storage evidence only, not permission. The engine does not authenticate the typed caller; no active service imports it.

This source is not an independent epoch authority yet. There is no runtime caller, endpoint, key/issuer mint, real enrollment, deployment, live database or backup change. Real integration requires independently authenticated owner, stable issuer proof-of-possession, current exact pairing, pinned candidate proof and local consent, plus safe OS-held path and cross-database serialization. The SQLite trigger/schema and hash chain guard accidental corruption/rewrites, not a malicious same-owner/root process. The ledger must be in a separately administered restore domain outside routine Home DB backups; if intact, its CAS/tombstones reject old Windows or ordinary Home database state. Restoring a coherent entire ledger itself can rewind it, as the fixture demonstrates. No whole-server/disk/root restore resistance is claimed without a separate external monotonic witness. Run `python -B -m unittest discover -s home-remote -p test_starter_epoch_ledger_review.py` for the synthetic disposable crash/replay/concurrency/rollback/restore tests. The bounded review history limit refuses rather than silently compacting; lifecycle/backup and actual admission are separately reviewed prerequisites.

## Current deployed architecture and operational checkpoint (December 27)

The approved public backend pilot is verified at revision
**3a79f19f65ec5ec7ca0ec9e883677f1988c51c45** (protected deployment run
[52128020537](https://github.com/fabjoncela/cafelauncher-backend/actions/runs/52128020537)).
See [the current Editor, Runner and private Admin checkpoint](home-remote/CURRENT-EDITOR-RUNNER-CHECKPOINT.md)
for exact evidence, service boundaries, authentication, update ownership and
remaining acceptance. This supersedes older “source review / not deployed”
wording for the public Editor, explicit Runner connection check, dedicated
private Profile Admin and centered uncertain-action recovery UI. It does
not certify any Windows component upgrade, profile password creation, real
editor save/Apply, remote control job, Starter enrollment or release merely
from source/hosted CI. Private Home and dedicated Admin have separate deployment
identities; do not infer them from the public status revision.

### Active boundaries

- Public HTTPS Funnel :10000 serves /, /editor, /profile-reset, and public
  read/Runner action APIs. Normal actions remain anonymous; profile/CS2 editor
  writes require the selected profile's separate password and scoped session.
- Private Tailscale Serve :9443 remains the Home Remote dashboard, pairing,
  jobs and its independent user-service updater. Settings links to the dedicated
  private Admin :9444, not a public administrator page.
- Dedicated :9444 is private Serve -> loopback :8766, a separate nonroot system
  service with exact owner/Host/topology checks and mutually authenticated
  kernel-UID AF_UNIX IPC to the existing backend. It has no Windows device or
  Home job route. The older in-dashboard admin mode remains off.
- Runner readiness is explicit 0.7.17 on the approved pilot; a recent accepted
  same-session acknowledgment is observational for at most 120 seconds, never
  proof of current process or Steam/CS2 health. Initial page paint never starts
  a protocol; absent/expired/wrong-version evidence remains Unknown.

### Read-only native Starter registration evidence (source review only)

The private Home Remote service has a narrow proposed native observation
route, exact GET `/device/starter/registration-evidence`. This is not a
new public Runner endpoint, a Starter enrollment/retirement route, or
permission to replace a Windows controller. It requires the existing
private Tailscale Serve topology, exact owner login and Host, and current
full-agent pairing Bearer (not a Starter or enrollment token). Only a
native request without body, query, browser-origin/fetch headers, or
duplicate authorization/scope headers is accepted. The caller supplies one
random lowercase 64-hex nonce and one lowercase 64-hex digest of its
exact locally verified transition in `X-Cafe-Starter-Observation-Nonce`
and `X-Cafe-Starter-Transition-Sha256`. The server does not interpret or
approve that local transition.

The existing owner-visible registration classifier is reused. A single
joined SQLite SELECT includes the current pairing and registration
classification; authenticate and take a fresh snapshot again after the
existing bounded read-only topology check. Only a valid current pair
and both registration tables absent give `Absent`; legacy, managed or
torn state respectively give `Legacy`, `Managed` or `Unknown`. Failed,
expired or replaced pairing is refused. No nonce/challenge is stored,
and no heartbeat, registration, job, other database row or authentication
state changes. The closed no-store JSON response has schema 1, kind
`starter-registration-observation`, registration, nonce,
transitionSha256, observedAt (UTC Unix integer seconds), and ttlSeconds
15. The nonce and scope are echoes, not server-issued authority.

The future native client must use exact configured HTTPS with normal
certificate validation and no redirects, verify the closed response and
exact echoed fresh nonce/scope in memory, and enforce a bounded local
monotonic lifetime and current paired/verified native gate. A preflight
observation cannot authorize a subsequent controller replacement,
retirement, activation, or future request. Recheck actual pairing and
registration at the final native transaction fence. `Unknown`, an absent
response, authentication/topology refusal, stale data, and any other
classification are not absence evidence. No live endpoint deployment
or native integration is established here.

See the Cs-script dormant Starter/controller recovery review for the
separate native authority and exact historical artifact requirements; do
not replace existing owner UI or the existing scoped Starter lifecycle.
The backend's disposable `home-remote/test_dashboard.py` tests exercise
the current-pair snapshot, no writes, strict HTTP shape and pair rotation
during topology verification.

## Backend CI and delivery ordering

The public backend CI runs the Python 3.10/3.14 matrix and the pinned
Python 3.10 disposable Chromium browser fixtures as independent hosted jobs.
Both existing Python matrix legs and the browser job must succeed before the
protected, serialized main deployment can begin. Keep the exact launcher/source
parity checks, private socket authority tests, browser fixtures, push deploy-scope
check and exact-SHA health/rollback deployment command; preserve their
existing event conditions.
The browser job needs only this backend checkout, not the external launcher
parity checkouts. If required branch status checks are configured in the future,
require both Python check names and `Disposable browser tests (Python 3.10)`.
This changes CI scheduling only, not the public/private service authority,
production approvals, deployed code or paired-PC acceptance.

## Shared Managed Cafe and Web Runner profile backend

Managed Cafe Edit Profile and the public Web Runner **Edit Profile** surface
are clients of the same CafeLauncher backend, not separate profile stores.
The existing SQLite `profile_revisions` table is the shared revisioned
profile, CS2 graphics and CFG source. Both write paths use the canonical
server-side `normalize_profile`, `normalize_graphics` and `validate_cfg`
functions, advance the same profile revision under an atomic transaction,
and mark the same GitHub mirror dirty only when data changes. The local
launcher retains its existing local cache and verified offline/mirror behavior;
this is not a second authoritative web profile store. The contracts differ
where authority or legacy compatibility differs, so do not assume identical
client-side validation for every field.

- Managed Cafe sync uses the existing token-authorized
  `PUT /v1/profiles/{profile}/sync` and expected-revision check. The existing
  backend sync token stays hidden and unchanged; it is not a browser password,
  publish credential or Home pairing token.
- The public HTTPS `/editor` is live for the approved pilot. Players sign in
  with the selected profile's separate password; only the scoped session can
  save that profile through `/v1/editor/profiles/{profile}/save`. Exact
  origin/Host, Fetch Metadata, CSRF, generation/expiry, expected revision plus
  base digest, and idempotent receipt checks remain mandatory. Ordinary Web
  Runner buttons do not require the profile password. Public editor saves
  preserve opaque current CFG; saving does not Apply or run a Windows action.
- The owner manages passwords and authorized profile edits through the
  separately deployed private Profile Admin, reached from Home Settings
  over Tailscale Serve. Its peer-verified local IPC uses the same backend
  editor save transaction, not a second profile database. One-time reset
  links, scoped player passwords and the existing Managed sync token remain
  distinct. No public administrator route or credentials are exposed.

Future crosshair/viewmodel editing should reuse the existing backend,
canonical validation, profile revision/CFG and history contracts rather than
create another API service or duplicate storage. The existing Web editor
crosshair/viewmodel previews are local-only; they do not yet grant public CFG
write authority. Any future structured edit must explicitly validate only
supported fields, preserve unrelated opaque CFG content, retain per-profile
scope and stale-save prevention, and leave Apply as a separate explicit
revision-pinned Windows Runner action. Keep Home Agent, Controller, Starter
and private remote-control routes independent of ordinary profile features.

## Public Web Runner UI progress and remaining priority TODOs (December 26)

**Implemented and deployed:** [#54](https://github.com/fabjoncela/cafelauncher-backend/pull/54), merge `eb3b79b55302573873d770b16a40793e25ae3842`, moved the one-time Windows setup into the responsive sticky setup/profile-action layout; [#55](https://github.com/fabjoncela/cafelauncher-backend/pull/55), merge `10a506a6289a3d6a2e73a4f799b740d929eb57a5`, added bounded current public-session Recent action details using existing sanitized result evidence; [#56](https://github.com/fabjoncela/cafelauncher-backend/pull/56), merge `3628b5d05bef1b41f377fbacff431636210da455`, checks recent authenticated Runner contact after initial page paint. These supersede the old sticky-card and Recent action detail TODOs. Do not duplicate them or infer Windows installation/PC/Steam/CS2 readiness from a download click, a rendered card, cached version or contact alone. Preserve the existing independent Web Runner update route, accessibility, bounded sanitized current-session logs, expiry/clear behavior and uncertainty semantics.

**Remaining queue:**

- **Deployed passive first-load and explicit check:** the public page paints before a bounded same-session recent-receipt GET. An actually accepted exact 0.7.17 ACK in explicit mode is reported as recently verified until its short receipt expires (maximum 120 seconds and no later than the action session). Fresh browser, stale, malformed, blocked or offline evidence stays neutral Unknown. When the check-only route is off, **Refresh connection status** and its retry guidance explicitly mean a passive receipt lookup only. Only deliberate **Check connection** launches the check-only scheme with its independent 20-second one-use challenge. Do not claim ongoing process health or silently launch a protocol. Automatic mode remains off. Recheck actual installed Runner and exact server release coordinate before switching versions; this does not authorize replay or change the ordinary action API.
- Diagnose `logFc` generic helper exit 16 after successful website session. Current Windows FACEIT client read-only inspection showed same ordinary Medium/non-elevated integrity as the normal Launcher process, and one visible enabled Login with Faceit button with available Invoke pattern. The historical failure cause remains unconfirmed; add bounded redacted stage/candidate/visibility/path-match/integrity/Invoke diagnostics in the shared Windows source, no blanket elevation, credential logging or blind login retry. Preserve existing public action scope and exact result distinctions.
- **Deployed source path — interrupted/unknown action safety confirmation:** show a centered modal above the app after an interrupted or uncertain action result. Use copy: **Action interrupted — check this PC.** Some changes may already have happened. Check your PC before running another action. Primary button: **I checked this PC — allow another action**; secondary: **Keep actions blocked**. Dismissal, backdrop click, keyboard Escape or closing the modal leaves actions blocked. Show once per distinct uncertain result and retain a visible, accessible reopen control while blocked. Do not automatically retry, replay or imply success; require an explicit local acknowledgment before allowing another action, without weakening existing ticket lease, session, CS2/idle and active-job protections. Modal keyboard focus is trapped/restored, headings and button labels announced by assistive technologies, mobile/narrow layout readable without clipping or overlapping actions. Test interrupted/unknown, duplicates, reload/reopen, both choices, Escape, focus and mobile; keep private Home Remote and ordinary verified update routes unchanged. The modal opens once per uncertain block in the current page; a reload reconnects to the existing pending request and presents it again if still uncertain. Source review uses the original local acknowledgment only: no endpoint, ticket, replay or permission change. Public source is included in the verified deployed revision; each live interrupted-action outcome and local PC recovery remains separate acceptance.
- Shared profile/graphics parity (#26–31 in Cs-script): inventory and isolated source contracts #409/#412/#414/#415 are merged review prototypes. The public editor is now enabled for the approved pilot: Edit Profile and CS2 Settings/history browser save require a separately scoped per-profile password session (public action cookie/CSRF is not save authority), current revision/atomic save, safe typed fields, opaque CFG preservation and no private sync token in browser. Apply to local CS2 only through existing verified Windows action route. Add remaining scoped existing actions and cross-mode parity acceptance incrementally. Do not duplicate the separate component-decoupling Codex assignment.
- Static schema tool compatibility with recovered legacy C# integration: [Cs-script #419](https://github.com/fabjoncela/Cs-script/pull/419) and [backend #58](https://github.com/fabjoncela/cafelauncher-backend/pull/58) are draft source review. Old checker failed to find the packed adapter; proposed checker matches held packed/canonical PS and C# rules and existing backend rules, local old/new check passes. Review exact tests and deployment-scope implications before merge, then rerun launcher CI. No API or runtime publication/installation is implied. Existing tolerant legacy readers are not the strict shared save contract.

The paired Home checkpoint and all remaining local/release/Starter/Controller/Control Center work are tracked in [Cs-script verified status and unfinished queue](https://github.com/fabjoncela/Cs-script/blob/main/docs/VERIFIED-RELEASE-STATUS-2026-12-26.md#later-december-26-checkpoint-and-active-unfinished-queue).

## Private ProDesk Home Remote dashboard

**The dashboard, tests, and independent ProDesk updater live in [`home-remote/`](home-remote/).** The Windows Home agent and its `cafe.bat` integration stay in [`Cs-script`](https://github.com/fabjoncela/Cs-script/blob/main/context.md#prodesk-dashboard-deployment-plan). This repository owns the Linux dashboard and local Wake-on-LAN relay.

### Deployed status

**Later December 26 paired checkpoint:** separately verified Home Controller .26.6 is installed and bound, and a normal authorized graceful Quit/Start adopted published immutable Home runtime/Agent .26.6 and returned healthy with pairing/startup preserved. Exact Starter Prepare-only succeeded under genuine local approval, but Trial returned `EnrollmentUnknownReviewRequired`; backend explicitly Absent and normal Agent recovery healthy. There is no verified active managed Starter, phone Start or Starter update/rollback acceptance. Stop on uncertain enrollment and reconcile independently; do not replay or infer enrollment from local files. Existing remote Check for Updates previously reached Claimed then Outcome unknown at lease expiry, not confirmed discovery; private Control Center end-to-end action acceptance remains unfinished. Keep CS2/job/desktop gating, fresh same-pair verified reports, independent local Windows permissions and no lost-ack replay. No new permission/actual shutdown, unpair, repair, uninstall or startup changes are implied.

The private dashboard and its independent, non-root ProDesk updater are deployed. The December 23 read-only check saw private dashboard `9af79fc3df` and a fresh check-in from the paired Managed Home Agent `2026.12.23.2`. The separate Windows startup auto-update is verified on this pilot; rollback passed Windows mocks but has not been tried on the paired PC. On December 18 the owner woke the gaming PC from a full shutdown (S5) over phone cellular; the dashboard recorded Tailscale reachability and showed **Cafe ready** after Windows sign-in.

### One-time setup runbook for a new host

1. Install a dedicated, non-root systemd service with its own restricted configuration and state outside Git. Choose an unused listener on `127.0.0.1`; do not reuse the public API listener on port 8090.
2. Route a separate HTTPS endpoint through **private Tailscale Serve**, not Funnel. Confirm the port is unused and restrict access to the owner and the paired Home agent as appropriate. The dashboard must enforce owner authorization for control requests; the Windows agent uses a separate scoped device credential. Do not add these routes to the existing public API, forward a router port, or change existing Funnel, Cloudflare, or Docker services.
3. Verify local health, private access from an authorized tailnet device, and that an unauthorized device and the public Cafe endpoint cannot reach the control routes. Test pairing and the separate S5 Wake-on-LAN flow from cellular before calling the rollout complete.

### Wake confirmation and later startup work

The optional server-local `CAFE_HOME_WINDOWS_TAILSCALE_IP` must be the fixed literal IPv4 for the paired Windows PC; never commit it. After an authorized wake, the dashboard can check that one peer through Tailscale for a bounded interval. Reachability is independent of the signed-in Cafe agent and is not proof of boot or sign-in. No reply is inconclusive. The dashboard retains the latest power-on check and shares only its timestamp and outcome with the authenticated Windows agent for the Settings view. See the [operating notes](home-remote/README.md#wake-and-reachability).

A pre-sign-in Windows service is a future Home PC-only option, not installed or implemented here. It would require separate approval, a least-privileged service account, separate authentication, and a local allowlist of fixed noninteractive tasks. Desktop actions remain sign-in-only. Cafe does not sign in to Windows or handle a Windows PIN/password; a local Windows sign-in setting is separate from the dashboard and still requires an end-to-end readiness test.

### Updates after setup

The deployed dashboard-only [systemd pull timer](home-remote/README.md#automatic-updates) fetches `main`, validates and tests changed dashboard bytes, waits for pending jobs, and updates only the private dashboard. It verifies the owner-only loopback health check and restores the previous healthy program if the replacement fails. Pairing, environment, and state remain outside Git and are never replaced.

**December 19 deployment check:** The private dashboard reported deploy-gate support, and the owner verified the restart-gate-aware `deploy_dashboard.py` on the ProDesk. The server can update the dashboard today. Automatic updates to the deploy helper itself still require confirmation of the separate one-time service setup below.

The optional stable `run_dashboard_deploy.py` wrapper verifies the exact `deploy_dashboard.py` blob fetched from the fixed GitHub repository, then stages it for the next timer run. It does not replace a helper that it is currently running. If the first candidate run fails or is interrupted, it restores the previous verified helper and quarantines the failed bytes. The wrapper and revised user systemd service need one deliberate bootstrap; merging them does not change the already installed ProDesk unit. The wrapper itself is not self-updating. This changes only helper maintenance, not the public API, Tailscale, or Windows agent.

The GitHub deployment workflow continues to handle the API and mirror. Home Remote-only pushes (including their root documentation and CI-only changes) still run CI but do not restart either existing service. Manual backend workflow dispatch retains its existing behavior. No runner privileges, Funnel, Cloudflare, Docker, or router settings are added or changed.

### Live Home Remote: phone to Windows

- **Connect:** Open the private dashboard root `/` from a device on the owner's Tailscale account. The phone and laptop share the same dashboard, Activity and preferences; only the Windows **Cafe Home Agent** is paired. Pairing and confirmed unpairing are in Settings. The separate public Cafe Web Runner is not required. The old `/controls` and `/preview` pages are retired.
- **Home:** Choose up to three shortcuts in **Edit shortcuts**, then **Save shortcuts**. Each shortcut appears either in **Pinned controls** or under **Other controls**, not both. **Power on** has a fixed spot below **Gaming PC**, independent of shortcuts; that spot shows **PC ready** when the Home Agent is ready. A saved Power on pin is ignored without resetting the other pins or the default profile. Status cards stack on phones and stay in a row on desktop. On iPhone, use Safari **Share > Add to Home Screen** for the FC icon.
- **Power vs. readiness:** The ProDesk sends the local Wake-on-LAN packet; the Windows agent is not needed to send it. A sent request or Tailscale reply is not proof of Windows sign-in or current agent readiness. Check the last wake result, the last authenticated agent check-in, and whether the agent explicitly reports Paused as separate signals. Treat stale or missing evidence as unknown, not proof the PC is off or signed out.
- **Play and FACEIT:** The dashboard submits fixed action names only. The already-paired Home Agent polls for work and runs allowed actions in the signed-in Windows session. The dashboard uses fresh v2 capability advertisements; Windows rechecks local permissions, the interactive desktop, the CS2 guard, and action-specific preconditions. For profile actions, the server pins the published FabMode or ArliMode revision at submission. Repeek has no profile or revision. Older agents keep legacy controls and do not claim v2 jobs. Do All is available only when its required permissions and other readiness checks pass; it is not globally disabled.
- **Inline control feedback:** With JavaScript enabled, Home and Play stay on the current tab after a control is pressed. A brief status below that control follows the same job and state as Activity; Wake follows its own last power-on receipt. Without JavaScript, ordinary form navigation remains available. No automatic action retry is sent after a connection error.
- **Activity and Stop:** Legacy and v2 actions share one queued or claimed job. Progress shows the current Do All stage when reported; Activity summarizes confirmed changes and blockers in plain English, with bounded details under **Show diagnostics**. Do not infer success from a launch request, retry an expired claim automatically, or release a claimed job before Windows reports an outcome or the lease expires. If the outcome is unknown, check Windows before retrying.
- **Settings > About:** The agent build and optional matching Cafe release come from its existing authenticated poll, not the latest downloadable build. Older agents may show **Not reported**. The dashboard version and deployment time come from the updater's verified revision marker for the running code, not the browser refresh or commit date. If the marker cannot be verified, do not guess. See [Windows Home Agent context](https://github.com/fabjoncela/Cs-script/blob/main/context.md#home-pc-remote-control-pilot) for the Windows-side contract.
- **When changing this:** Keep owner and same-origin checks on browser mutations and device credentials scoped to the agent. Do not add arbitrary commands, expose secrets or raw PC logs, increase idle Windows polling, or change pairing to make a UI feature work. Test the dashboard with mock jobs and old agents before an explicitly approved live action. The [implementation audit](home-remote/IMPLEMENTATION-AUDIT.md) is historical; check current code and tests before relying on a rollout status from it.

### Home Remote reliability plan

Audit baseline: backend `37d69738e5bb`, Windows `e2733defa01b`, with Cafe 2026.12.19.2 published through the normal launcher channel. A published launcher is not proof an agent is installed or running; the audit's paired dashboard returned **Not reported** for the agent build. The fixed Power on button, phone status stack, shortcuts, inline feedback, and Activity history are already live. The checklist below records the implementation order and acceptance checks.

Priority:
1. **Do All job contact (backend first):** Record fresh authenticated progress for the active claim separately from the Windows readiness heartbeat. Show **Working** and when the last progress arrived; show loss of progress only after a real timeout. Keep admission, wake, cancellation, leases, and poll cadence unchanged. Test a long running job, a dropped connection, an old agent, and job completion with a fake clock. Approximate effort: half to one day.
2. **Normal Windows agent update handoff (Cs-script):** Stage and verify the agent and matching sign-in task as a pair; switch only when idle, keep the previous verified pair for rollback, and preserve pairing and allowed actions. Test an existing old task, an interrupted upgrade, CS2/job activity and rollback in mocks, then a sign-in on a disposable Windows account. This is separate from managed updater activation. Approximate effort: one to two days.
3. **Reliable Activity results (both repos):** Acknowledge the same result idempotently for the same job and pairing, with a bounded agent result-only retry. Do not rerun jobs or extend claims just because a reply was lost. Test lost result before commit, lost acknowledgment after commit, reconnect, and expiry. Stop still cannot undo completed steps. Approximate effort: one to two days.

Additional changes:
- **Useful blockers and partial results:** Use fixed allowlisted reasons for locked desktop, incompatible launcher, missing permission, and Steam/FACEIT blockers. Report only confirmed changes; leave unknowns explicit. Keep expanded diagnostics and keyboard focus while other Activity entries refresh. Mock partial runs and test VoiceOver. Keep the existing Windows Check Readiness. Approximate effort: one to two days.
- **Clear wake state:** Keep Power on in its fixed position; lead with Wake sent, PC replied and waiting for Cafe, or Cafe ready, as supported by current evidence. Prior reachability goes in details; a peer reply is not Windows sign-in. Test no reply, stale reply, paused agent and ready state; verify on iPhone during a separately authorized 4G wake. Approximate effort: half to one day.
- **Measure speed before changing it:** Time accept, claim, worker startup, finish and display with one job ID; use local monotonic intervals or server timestamps, not uncorrected cross-device clocks. No extra idle polling. Mock first; compare authorized cold/warm runs over Wi-Fi and cellular. Approximate effort: one to two days.
- **Dashboard deploy handoff:** Add a bounded admission gate, drain existing work and recheck before restart; retain rollback and separate tailnet smoke verification. Test admission during restart and failure on a disposable service. Approximate effort: one to two days.

Keep private Tailscale Serve, one Windows pairing, named allowlists, one-job admission, CS2 safeguards, and existing polling. Do not enable managed production updates without trusted installation and the signed paired rollback pilot. Keep account/credential data and raw logs out of the dashboard. Real PC actions, updates, and pair changes are separate from mock verification.

### Reliability changes and rollout checks

This section describes the behavior of the checked-out code. A GitHub merge is not confirmation of deployment on the ProDesk or installation on the paired Windows PC. The normal Windows release and the public dashboard are separate. Tests covered 63 backend cases, phone and desktop Chromium fixtures, and offline Windows PowerShell 5.1 fixtures. A disposable-account sign-in, an iPhone VoiceOver check, and live Wi-Fi/cellular timing remain separate acceptance checks.

- An authenticated Do All progress report updates job contact, not the agent's readiness. A fresh report shows Working; a stale one says Windows may still be working. Neither allows a second job while a claim is active.
- The agent retries delivery of the same bounded terminal receipt after transient failures, not execution. The ProDesk records the outcome and receipt together, then can acknowledge an identical retry for the same paired agent. Conflicting results, expired claims without a recorded receipt, and revoked pairings cannot overwrite history.
- Home distinguishes the wake packet, a peer reply, and fresh Cafe readiness. Older wake evidence is in Details. Play explains known blockers and Activity keeps expanded diagnostics while refreshing other entries. A failed or skipped Do All shows only confirmed steps and leaves uncertain effects explicit.
- A same-tab timing detail separates the browser's acceptance and display from ProDesk queue and result intervals and negotiated Windows worker durations. No extra idle requests. A launch request or worker finish does not establish that an app window was ready.
- The deploy gate and the running dashboard must both be present before the race fix is active. Deploy the gate-aware dashboard with the current updater, verify the private health response identifies gate support, then separately install the updated fixed ProDesk deploy helper. It defers when work is active and rejects new actions during the restart/rollback interval. See [the updater runbook](home-remote/README.md#automatic-updates). Do not merge or install during mock validation.
- Deploy the backend support before installing a matching verified Windows add-on. The Windows changes cover startup package handoff and the optional result fields. Check sign-in and rollback on a disposable Windows account; authorize live 4G wake and tap latency comparisons separately. Managed production updates remain off.

### Play session controls

**Release status:** The dashboard code and Windows agent are released separately. Merging this change does not verify the running ProDesk revision or the installed Windows agent. The new controls require a compatible Windows build and local opt-ins before they can run. **Play > Session controls** contains **Close CS2** and its separately confirmed **End CS2 task** fallback. **Sign out of FACEIT Anti-Cheat** is a disabled placeholder while the local prototype awaits a real-client pilot. Do not add either to **Do All** or pin them by default. The dashboard queues fixed actions; the paired **Cafe Home Agent** executes them on the gaming PC, not on the controller's phone or through the public Web Runner.

#### Close CS2

1. **Try a normal close first.** Find the actual CS2 executable in the active signed-in Windows session. Verify the game process and its main window, then request that it close via [WM_CLOSE](https://learn.microsoft.com/en-us/windows/win32/winmsg/wm-close), after checking that the main window belongs to the verified process. The equivalent .NET [CloseMainWindow](https://learn.microsoft.com/en-us/dotnet/api/system.diagnostics.process.closemainwindow) was considered. Wait briefly and report **CS2 closed** only after confirming the process exited. Report **Already closed** only when no CS2 process is found in the session; ambiguous or unverified targets are a separate outcome.
2. **Offer a separate, confirmed End CS2 task fallback** only after an unresponsive game, failed normal close, or no usable window. Warn that this can disconnect a match and lose unsaved changes. Never escalate automatically. Bind the confirmation to the original verified game instance and recheck its identity on Windows before terminating it, so a stale confirmation cannot close a new game instance. Target only that process, not Steam, FACEIT, or the process tree. An unconfirmed close produces an expiring one-use fallback tied to the original job and current pairing. The Home Agent separately retains and checks the original Windows process handle; restarting the agent invalidates the local fallback. Verify exit; if Windows denies access or exit cannot be verified, say so and stop. See [TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess).
3. **Avoid input automation for CS2.** [AutoHotkey WinClose](https://github.com/AutoHotkey/AutoHotkeyDocs/blob/v2/docs/lib/WinClose.htm) or an exposed UI Automation Quit control are alternatives. Prefer the built-in Windows process/window API: it needs no external helper, game menu, or keyboard focus.

#### Sign out of FACEIT Anti-Cheat

Prototype the real **Sign out** control locally with AutoHotkey v2 before adding the phone button. A read-only observation found the installed client exposes the visible account name, Logout, and Connected as accessibility controls. That does not prove clicking Logout reaches a reliably detected signed-out state; no live sign-out was exercised.

1. Require Windows to be unlocked and CS2 to be closed. Find the verified Anti-Cheat window in the current session. If minimized, restore that specific window; never act on whichever window happens to be active.
2. Prefer a named [Windows UI Automation Invoke control](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementinginvoke) or an exposed native control with [AutoHotkey ControlClick](https://github.com/AutoHotkey/AutoHotkeyDocs/blob/v2/docs/lib/ControlClick.htm). If neither works, use [ImageSearch](https://github.com/AutoHotkey/AutoHotkeyDocs/blob/v2/docs/lib/ImageSearch.htm) only inside the verified window. Require a single clear match and recheck the window immediately before clicking. No fixed coordinates or guessing after themes, scaling, language, or a client update changes the view.
3. Confirm a known **Sign in** state. Report **Signed out**, **Already signed out**, **Sign out button not found**, or **Sign-out couldn't be confirmed**, as supported by evidence. A disappeared window doesn't prove sign-out. Do not kill the Anti-Cheat process, stop its service or driver, clear credentials, or sign out of FACEIT in the browser.

#### Shut down gaming PC

[PR #35](https://github.com/fabjoncela/cafelauncher-backend/pull/35) shipped **Shut down gaming PC** under **Play > Session controls**. It is not part of **Do All** or pinned shortcuts. It requires owner-only private Tailscale Serve access, a fresh compatible paired Home Agent, separate Windows-side opt-in and an explicit dashboard confirmation. The fixed action blocks when another job is pending or running; the agent rechecks that CS2 is closed before asking Windows for a normal shutdown, never a forced one.

The v2 response advertises `shutdown_v1`; a compatible agent must opt in and verify CS2 is closed to advertise `shutdown-pc`. Required owner confirmation, a pairing-bound expiring value and a same-origin POST queue one fixed job, with a 12-second pickup window, 60-second claim lease and persistent two-minute duplicate-request cooldown. Acknowledgment displays **Shutdown requested**, not **PC off**. Missing acceptance remains unknown. A server restart or repeat receipt never resends the command. The latest result appears beneath the control on reload. December 25 read-only acceptance verified the live private Play > Session controls shutdown confirmation on dashboard revision `68f489141eb6` with a compatible Managed Home runtime `2026.12.24.18`. Backend CI and mocked Windows safety tests passed; no actual shutdown was requested, and no local permission was changed.

#### Shared rules and test order

- The v2 poll advertises `session_controls_v1` to negotiate support without changing v1. No new controls are included in Do All or the shortcut menu. Close and End each require a local opt-in and a fresh compatible capability. Older agents cannot run the new controls. Preserve owner-only and same-origin checks behind private Tailscale Serve, existing pairing, one job at a time, and existing CS2 safeguards on other actions. Never accept arbitrary commands, process names, or click coordinates from the phone.
- Put confirmed results under the initiating button and in **Activity**, for example **CS2 closed. Cafe did not act on FACEIT Anti-Cheat.** An uncertain connection does not replay either action. Delivery of the same status can be retried without sending another command.
- Build graceful **Close CS2** first. Mock an already-closed game, a hung or missing window, two controllers tapping, and a game instance that restarts before a force confirmation. Test a real close only after approval and only from the CS2 menu or a practice session, not during a match.
- Prototype **Sign out of FACEIT Anti-Cheat** locally. Test a normal and minimized client, locked Windows, active CS2, changed scaling, an already signed-out account, and a decoy window with the same label. Leave the phone action disabled unless the helper consistently verifies both the target and the result.

### Managed Windows launcher and updater

Windows releases and managed-install verification belong to [Cs-script](https://github.com/fabjoncela/Cs-script/blob/main/context.md#github-attested-managed-runtime-and-home-pilot). The ProDesk handles the private dashboard and jobs; it neither serves executable updates nor decides what Windows installs. The Windows controller on the opted-in pilot verified and automatically installed the immutable Home `.2` release from GitHub when its agent started. The regular Cafe `.15` pilot is separate, and the public Web Runner update path is unchanged.

The dashboard can report the paired agent’s authenticated build and release, not whether a silent update or rollback actually succeeded. Confirm the new build and a fresh check-in. Paired rollback, a background switch during an uninterrupted session, and broader regular Cafe rollout remain unverified. Home .3 and .4 are now immutable non-Latest prereleases, but .2 was the last paired check-in observed. Home .4 includes Windows-only Starter settings that can turn off or remove an independently authenticated legacy Starter, not the paired agent. This dashboard does not remove the Starter or change Windows startup.

## User-initiated Sentry error reports

The public web dashboard's **Send error report** button previews a fixed set of diagnostics after a dashboard or Web Runner error. The browser submit targets the same-origin backend, not Sentry directly. It sends only the displayed component, build version, named action, allowlisted step, result, observed duration, and a randomly generated report ID. The relay creates a standalone Sentry issue; it does not send email itself. Any email depends on existing Sentry issue-alert rules and notification preferences.

The relay is off until the public API is explicitly configured with the existing send-only Sentry DSN in its environment file (see [Deployment](deploy/DEPLOYMENT.md)). It forwards no browser credentials, request identifiers, user data, headers, raw logs, attachments, or network details. It limits requests to 1 KiB, two simultaneous submits, four attempts per minute and 24 attempts per rolling day per server process, and does not retry an unconfirmed send. Duplicate report IDs are retained in memory for ten minutes. The private dashboard and its action/pairing routes are unchanged.

### Do All: Steam, logFc, then play

The public dashboard requires Web Runner 0.7.15+ and a verified launcher with the new Do All marker, so an older cached launcher cannot silently run the old chain. The private dashboard additionally requires an unlocked paired Windows PC and explicit local permission for Do All, logFc, Apply Profile, Apply Graphics, and Play + Exec. Both run Steam/CS2 preflight, reuse a verified FACEIT session when available or attempt logFc when needed, then Apply Profile, Apply Graphics, and Play + Exec at the pinned revision. Do All can open a closed Steam client once and wait for a running signed-in session; on Home Remote this also requires Open Steam permission. A mismatched or unverified FACEIT account stops normal progression. Before CS2 launch, verify Anti-Cheat is still connected. Do not send passwords, challenge responses, local paths, or account data to a dashboard. Private Activity shows fixed stages and can request Stop without releasing the job claim until Windows returns or the lease expires. An interrupted job may have changed settings; do not replay automatically.

Managed Home Starter review: an interrupted first setup can retire only an unused managed registration after a new intent-bound private Serve nonce and explicit local owner confirmation. This is not a legacy override, does not revoke Home Agent pairing, and cannot retire any Starter registration that has polled or received a Start request. Review-only until validated and approved.

### Private Home Remote Control Center (review)

**December 26 paired legacy Starter retirement:** PR #42 was deployed at revision `320e185e` and the private Center truthfully reported Legacy rather than managed/ready. The correction in [PR #43](https://github.com/fabjoncela/cafelauncher-backend/pull/43) passed CI and was deployed at exact revision `bd979ce8bde6745026da3896df0423bd07f65437` at 10:45:19Z. The owner explicitly approved one scoped legacy removal; the actual request at 10:46:12Z returned HTTP 303 and the following Center showed Starter Absent, with `/healthz` HTTP 200. The existing local Starter Off state, Home pairing and normal Windows sign-in task stayed unchanged, and Home Agent 2026.12.26.2 checked in fresh. This is acceptance of the scoped legacy server registration retirement, not activation of a new managed Starter, local uninstall permission, or evidence of automatic Starter updates. No new Starter was installed or enabled. The independently gated remote action and managed Starter enrollment/auto-update checks remain pending.

**December 26 status rendering correction:** [PR #45](https://github.com/fabjoncela/cafelauncher-backend/pull/45) makes controller health Unknown whenever a fresh authenticated report lacks controller-specific version evidence; it no longer treats a generic partial report as verified controller health. The authenticated HTTP fixture covered omitted, present, and withdrawn controller version evidence. Actual deployment revision `6ac8df49193c` at 11:00:26Z returned `/healthz` HTTP 200; existing status, remote permissions and action behavior remained unchanged. Separate Windows-local remote consent remains absent and no new Starter was activated.

**December 26 private browser improvements:** deployed and browser-verified [PR #47](https://github.com/fabjoncela/cafelauncher-backend/pull/47), merge `e8576f4f4e433e7a9bf58e917a459283291c4666`, explains disabled buttons from observed job, fresh pairing report and readiness; generic Windows eligibility wording avoids inventing local denial. [PR #48](https://github.com/fabjoncela/cafelauncher-backend/pull/48), merge `885a42f7362292795667c9ca90ad8a335105201e`, gives exact four Windows tray Settings opt-ins and Save allowed actions, and distinguishes separately armed Managed Starter for phone Start. The informational guide does not grant permission or change actions/queue/admission; it is hidden during legacy-removal confirmation. Browser display acceptance is not Windows-control action acceptance. No new remote consent or Starter activation was performed by these changes. Around 13:14Z an isolated standard-user gaming-PC inert native fixture at Cs-script #384 exact `dcac3c42615bd2249c5e34bcfe2bed92d7a6243b` passed its closed status grammar/stderr and actual child/grandchild termination checks, with existing pairing, sign-in task, controller/runtime/Agent unchanged and scratch removed. Hosted CI remains failed; this does not establish actual paired retained-runtime status or remote action acceptance. Home .26.3 build-only run [51952853681](https://github.com/fabjoncela/Cs-script/actions/runs/51952853681) subsequently passed independent runtime/controller proof and Legacy41 compatibility; publication/continuation skipped. Earlier paired VerifyOnly remained healthy on retained .26.2. The exact .26.3 controller has subsequently been installed and genuinely rebound through approved Windows-local maintenance; .26.2 runtime/Agent remains healthy. Earlier refused normal Quit requests were not counted as confirmation. The owner separately saved Windows-local remote consent. The first actual private dashboard Check for Updates request was accepted, then terminal Check failed; no other remote actions were tried and no cause is established. This is not verified discovery/update or successful action acceptance. Remaining remote controls, independent Center admission and new Starter remain pending. No new Starter installation/enable or .26.3 runtime publication/installation is implied. The future independent Center expected-coordinates source in Cs-script #392 is reviewed but actual admission remains false. Cs-script [#395](https://github.com/fabjoncela/Cs-script/pull/395) merged source-only closed native observation receipt review (`f5965f5388204b7ad6e7909cc6d5fa71f897e79b`), not actual operational independent Center admission.

The owner-only Control Center at `/?view=center` uses the existing private Serve, same-origin forms, paired bearer and one-job admission. It displays version, health and update status for Cafe, Home Agent, Controller and optional Starter. Agent telemetry expires after 15 seconds and managed Starter telemetry after 10 seconds. Missing or unverified fields show Unknown.

Source review for redacted Center report rejection diagnostics: authenticated malformed Center reports keep the same generic HTTP 400 rejection, with a fixed field/category reason emitted only to the service journal, at most once per category per minute. No submitted field values, identifiers, pairing data, headers or remote address are written. Exact valid report shape, action admission and one-time receipt semantics are unchanged. This diagnostic does not establish the cause or result of any earlier failed Check.

Start uses the independently scoped managed Starter. Pause, Resume, Restart and Check for updates require advertised capability, Windows opt-in and idle gates. A claimed request is delivered once. Activity distinguishes deferred, expired, confirmed and unknown results. Update checks invoke verified Windows discovery without applying updates. Controller update availability is Unknown pending a verified production discovery route. Windows uninstall, local unpair, startup settings and repair remain local. Existing owner Settings still manage server-side pairing credentials.

This source review requires compatible verified Windows artifacts and separate paired-PC acceptance.

### Public per-profile password and CS2 editor (approved deployed pilot)

Successor to the previous owner-token review. Default-off for new deployments and
requires explicit `CAFELAUNCHER_EDITOR_AUTH_MODE=profile-password-v1` with
exact public HTTPS origin. Ordinary Web Runner buttons remain anonymous,
and sync/publish/private Home pairing credentials never unlock this editor.
Profile-password credential record has fixed scrypt-v1 parameters, unique
salt and generation; password plaintext is never retained. Session scope
is exact profile+generation, rechecked on all editor routes and transaction
before durable save or receipt replay. Sign out revokes only the current scoped
session; canonical graphics DisplayPolicy is fixed/read-only ApplyPreset.
Existing CAS, profile/graphics
validation, history draft-only restore and explicit revision-pinned public
Apply action are preserved. Public action API remains anonymous; editor UI
revalidates its session before requesting such a ticket.

The separately deployed dedicated private Profile Admin owns the
owner-authenticated local IPC bridge; the existing Home dashboard links to it.
Public routes cannot issue reset grants.
Backend local helpers issue/cancel a hash-only profile-bound 15-minute grant,
return the reset fragment link privately once, refuse request reuse and
consume on same-origin POST only. Password replacement, generation change,
grant removal and session revocation commit atomically. Reset page clears
fragment immediately; no password/grant in URL path, storage or audit.
The reset page explicitly asks the recipient to confirm the intended profile
with the issuing administrator; an authoritative nonconsuming target preview is deferred.
Pre-KDF global/profile quotas and bounded KDF concurrency plus bounded
rejection audit protect processing and storage but do not establish real
ingress network abuse protection. The staged pilot passed private peer admission and hosted HTTPS browser tests.
Continue actual ingress/retention monitoring and user acceptance; keep gates
for any new installation or feature expansion.

### Public editor ingress and retention (deployed safeguards, ongoing operations)

Four editor-only post-header slots (two bootstrap slots) and bounded absolute
JSON body receipt prevent a slow editor body from consuming every normal
public worker; general pre-header slow-drip and ingress pressure remain
separate operational gates. Exact authenticated profile read/save quotas
are fixed canonical keys (120 reads / 8 saves including replay per minute),
process-local; no address or token bins, no changes to ordinary public
Runner actions or private IPC. Rate-limited exact save retries remain
latched; public player CFG is opaque exact-current, private admin can still
replace explicitly, old profile/graphics drafts retain current CFG.
Aggregate read-only retention monitor reports counts/age and DB growth; no
automatic accepted audit/history/save receipt deletion is introduced. Owner retention policy and actual ingress resource/flood monitoring remain
open operational obligations of the staged pilot; do not weaken private auth
or public actions, or infer production load acceptance from fixtures.

### Private editor admin socket shutdown (deployed source path)

The system service uses ordinary SIGTERM; a default Python SIGTERM previously
terminated before `finally`, leaving an owned admin socket node that blocked
a later strict startup. SIGTERM now records intent, exits at the normal HTTP
serving poll boundary, and closes/removes only the process-owned admitted
socket inode. Startup remains fail-closed on any preexisting socket and does
not infer ownership from UID/GID alone. Abrupt termination or existing stale
node requires independently verified operator recovery, not blind deletion.


### Typed player CFG edits (viewmodel review)
The own-profile editor still refuses arbitrary replacement of its opaque
CFG text. The separately scoped optional save field `cfgEdits.viewmodel`
contains only typed viewmodel convars from the existing pure preview parser.
The server independently checks the closed fields, numeric/boolean ranges,
preset reset set, existing exact standalone command lines and duplicates,
before generating the scoped edits and running existing CFG validation in
the same authenticated revision/base-digest CAS transaction. Other CFG
content is preserved; ambiguous aliases and multi-command target lines are
refused. Staging is local draft-only, does not launch any Runner action,
and explicit Save is required. Apply remains disabled until a successful
saved revision. Admin raw replacement remains separate. Hand-switch binds
and crosshair import are not admitted by this slice. No live profile or
game settings were changed by the review fixtures.

### Typed authenticated crosshair share-code draft (source-only review)
- Extends the same scoped, CAS-bound `cfgEdits` save envelope with exact `crosshair.shareCode`; no raw CFG edit or arbitrary convar request is accepted. Anonymous previews are unchanged.
- The server independently decodes bounded native-supported base57/checksum/version formats; 66 synthetic supported-code vectors match the existing browser/native-parity decoder. Missing legacy values are preserved. Standalone matching modern commands and explicitly retired legacy aliases are the only CFG text touched; ambiguous lexical boundaries or duplicate targets refuse save.
- Signed-in crosshair and viewmodel stages may be saved together, or separately discarded; existing Apply is unavailable while either draft is unsaved. Tests cover cross-profile denial, raw CFG and arbitrary fields refusal, exact stale/replay outcomes and zero action creation. Hosted genuine disposable Chromium and HTTP CI remain required. No deployment or actual profile changes. Hand-switch binds remain preview-only.

### Exact one-key hand-switch draft (source-only review)
- An optional single native `switchhands` bind is admitted through the same scoped typed save. Key is canonical ASCII `[A-Z0-9_]{1,24}`, no arbitrary command. The server checks both saved and draft voice push-to-talk keys, refuses existing different or ambiguous key assignments, duplicate/alias/multi-command binds, and preserves unrelated CFG. An exact existing switchhands assignment is left unchanged.
- Browser parser accepts only the existing typed native hand-switch preview and one key; simultaneous crosshair/viewmodel staging remains one explicit CAS Save. Disposable targeted API/state tests pass; hosted genuine Chromium required. No real CFG, action or deployment.

### Copy saved CS2 graphics into current profile draft (source-only review)
- Existing public `GET /v1/graphics/{source}` only, no credential or new API route. Authenticate only for destination editing; existing login response adds canonical graphics rules and already-public profile names as validation metadata. Source identity, exact revision header+ETag and closed typed graphics fields are checked.
- Copy changes graphics controls in place, without rerender/coercion of unsaved profile text, checkbox state, destination identity, opaque CFG, or staged crosshair/viewmodel. Highest refresh with no saved value stays omitted. Existing explicit CAS save/apply guards remain; no new saved revision or action until user Save/Apply.
- Node state/invalid/identity/stale tests and real local disposable HTTPS Chromium (installed Chrome with isolated fresh headless profile, not pinned hosted browser) passed. Hosted pinned browser CI required before deployment. No real profile writes or production change.
