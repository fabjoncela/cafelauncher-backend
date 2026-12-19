# CafeLauncher backend context

## Naming convention

Use the plain ASCII spelling **Cafe** for the brand everywhere, including page titles, UI text, code strings, and documentation. Keep **CafeLauncher** and **Cafe Home Agent** as their respective names. Do not add an accent to the final letter.

## Private ProDesk Home Remote dashboard

**The dashboard, tests, and independent ProDesk updater live in [`home-remote/`](home-remote/).** The Windows Home agent and its `cafe.bat` integration stay in [`Cs-script`](https://github.com/fabjoncela/Cs-script/blob/main/context.md#prodesk-dashboard-deployment-plan). This repository owns the Linux dashboard and local Wake-on-LAN relay.

### Deployed status

The private dashboard and its independent, non-root ProDesk updater are deployed. Pairing and desktop controls have been verified. On **December 18, 2026**, the owner used the phone dashboard over **4G cellular** to wake the gaming PC from a **full shutdown (S5)**. The dashboard recorded Tailscale reachability and showed **Cafe ready** after Windows sign-in.

### One-time setup runbook for a new host

1. Install a dedicated, non-root systemd service with its own restricted configuration and state outside Git. Choose an unused listener on `127.0.0.1`; do not reuse the public API listener on port 8090.
2. Route a separate HTTPS endpoint through **private Tailscale Serve**, not Funnel. Confirm the port is unused and restrict access to the owner and the paired Home agent as appropriate. The dashboard must enforce owner authorization for control requests; the Windows agent uses a separate scoped device credential. Do not add these routes to the existing public API, forward a router port, or change existing Funnel, Cloudflare, or Docker services.
3. Verify local health, private access from an authorized tailnet device, and that an unauthorized device and the public Cafe endpoint cannot reach the control routes. Test pairing and the separate S5 Wake-on-LAN flow from cellular before calling the rollout complete.

### Wake confirmation and later startup work

The optional server-local `CAFE_HOME_WINDOWS_TAILSCALE_IP` must be the fixed literal IPv4 for the paired Windows PC; never commit it. After an authorized wake, the dashboard can check that one peer through Tailscale for a bounded interval. Reachability is independent of the signed-in Cafe agent and is not proof of boot or sign-in. No reply is inconclusive. The dashboard retains the latest power-on check and shares only its timestamp and outcome with the authenticated Windows agent for the Settings view. See the [operating notes](home-remote/README.md#wake-and-reachability).

A pre-sign-in Windows service is a future Home PC-only option, not installed or implemented here. It would require separate approval, a least-privileged service account, separate authentication, and a local allowlist of fixed noninteractive tasks. Desktop actions remain sign-in-only; no Windows login bypass, automatic sign-in, or PIN/password handling.

### Updates after setup

The deployed dashboard-only [systemd pull timer](home-remote/README.md#automatic-updates) fetches `main`, validates and tests changed dashboard bytes, waits for pending jobs, and updates only the private dashboard. It verifies the owner-only loopback health check and restores the previous healthy program if the replacement fails. Pairing, environment, and state remain outside Git and are never replaced.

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

### Planned managed Windows launcher and updater

See the [managed Home launcher and silent update plan](https://github.com/fabjoncela/Cs-script/blob/main/context.md#managed-home-launcher-and-silent-updates-planned). GitHub Releases will publish the matched Windows launcher and agent. The ProDesk will continue to provide the private dashboard and remote jobs, and may report the running version and update status. It will not serve executable updates or decide what Windows installs. No automatic Windows updates or migrations are active yet.

## User-initiated Sentry error reports

The public web dashboard's **Send error report** button previews a fixed set of diagnostics after a dashboard or Web Runner error. The browser submit targets the same-origin backend, not Sentry directly. It sends only the displayed component, build version, named action, allowlisted step, result, observed duration, and a randomly generated report ID. The relay creates a standalone Sentry issue; it does not send email itself. Any email depends on existing Sentry issue-alert rules and notification preferences.

The relay is off until the public API is explicitly configured with the existing send-only Sentry DSN in its environment file (see [Deployment](deploy/DEPLOYMENT.md)). It forwards no browser credentials, request identifiers, user data, headers, raw logs, attachments, or network details. It limits requests to 1 KiB, two simultaneous submits, four attempts per minute and 24 attempts per rolling day per server process, and does not retry an unconfirmed send. Duplicate report IDs are retained in memory for ten minutes. The private dashboard and its action/pairing routes are unchanged.

### Do All: Steam, logFc, then play

The public dashboard requires Web Runner 0.7.15+ and a verified launcher with the new Do All marker, so an older cached launcher cannot silently run the old chain. The private dashboard additionally requires an unlocked paired Windows PC and explicit local permission for Do All, logFc, Apply Profile, Apply Graphics, and Play + Exec. Both run Steam/CS2 preflight, reuse a verified FACEIT session when available or attempt logFc when needed, then Apply Profile, Apply Graphics, and Play + Exec at the pinned revision. Do All can open a closed Steam client once and wait for a running signed-in session; on Home Remote this also requires Open Steam permission. A mismatched or unverified FACEIT account stops normal progression. Before CS2 launch, verify Anti-Cheat is still connected. Do not send passwords, challenge responses, local paths, or account data to a dashboard. Private Activity shows fixed stages and can request Stop without releasing the job claim until Windows returns or the lease expires. An interrupted job may have changed settings; do not replay automatically.
