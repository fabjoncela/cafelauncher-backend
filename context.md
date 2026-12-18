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

### Home Remote UI rollout

The [implementation audit](home-remote/IMPLEMENTATION-AUDIT.md) records the prototype-to-production gaps and acceptance tests. The new owner-only Home Remote layout is now served at the main private address /, with Power on, Open Steam, Open NVIDIA Control Panel, Open Cafe and Check Steam. The temporary /controls and /preview routes are retired. Pairing and unpairing remain available in Settings with a confirmation screen. The private dashboard shows the Cafe Home Agent and its last check-in instead of public Web Runner status or downloads. The public Cafe Web Runner, Windows device contract, stored pairing and Tailscale routes are unchanged. The v2 Play/FACEIT contract is staged pending cross-repository compatibility and physical PC tests. The renamed Home controls and their wake/activity behavior remain unchanged.

### Staged Play and FACEIT rollout

- Keep the paired Windows account and existing device token; no re-pair is needed. The dashboard accepts the legacy device protocol unchanged. The updated Home Agent advertises each locally enabled action with a fresh v2 heartbeat. Only those advertised actions are shown enabled in Play; a v1 poll, a restart, or pairing changes clear capabilities. The old Windows agent cannot claim a Play job.
- The private dashboard admits only named actions through the existing owner and same-origin checks. Apply profile, Apply game graphics, Play + Exec, and logFc require a known profile. Its published revision is pinned at submission by reading the local loopback API, is not supplied by the browser, and appears in Activity. rdyrepeek does not take a profile or revision.
- Do All remains disabled until progress, cancellation, and a physical Windows run are verified. Play and FACEIT executions still depend on the local Windows session, app setup, CS2 checks, and permissions; enabling an action does not provision those. Activity shows only bounded result labels, not PC logs or sign-in details.
- Legacy controls and Play/FACEIT share one queued or claimed job. Successful submissions create one durable job; older browsers, repeated requests, agent downtime, and an expired lease do not silently replay it. If a claim expires without a result, check the Windows PC before trying again. The schema is additive and the existing updater still defers while a job is active.

Release the compatible private dashboard first; it remains usable with v1 agents while Play is disabled. After the paired PC is updated, enable only the intended actions in Windows and test one at a time. A public Web Runner is not used by the private dashboard.

### Planned managed Windows launcher and updater

See the [managed Home launcher and silent update plan](https://github.com/fabjoncela/Cs-script/blob/main/context.md#managed-home-launcher-and-silent-updates-planned). GitHub Releases will publish the matched Windows launcher and agent. The ProDesk will continue to provide the private dashboard and remote jobs, and may report the running version and update status. It will not serve executable updates or decide what Windows installs. No automatic Windows updates or migrations are active yet.

## User-initiated Sentry error reports

The public web dashboard's **Send error report** button previews a fixed set of diagnostics after a dashboard or Web Runner error. The browser submit targets the same-origin backend, not Sentry directly. It sends only the displayed component, build version, named action, allowlisted step, result, observed duration, and a randomly generated report ID. The relay creates a standalone Sentry issue; it does not send email itself. Any email depends on existing Sentry issue-alert rules and notification preferences.

The relay is off until the public API is explicitly configured with the existing send-only Sentry DSN in its environment file (see [Deployment](deploy/DEPLOYMENT.md)). It forwards no browser credentials, request identifiers, user data, headers, raw logs, attachments, or network details. It limits requests to 1 KiB, two simultaneous submits, four attempts per minute and 24 attempts per rolling day per server process, and does not retry an unconfirmed send. Duplicate report IDs are retained in memory for ten minutes. The private dashboard and its action/pairing routes are unchanged.

### Do All: Steam, logFc, then play

The public dashboard requires Web Runner 0.7.15+ and a verified launcher with the new Do All marker, so an older cached launcher cannot silently run the old chain. The private dashboard additionally requires an unlocked paired Windows PC and explicit local permission for Do All, logFc, Apply Profile, Apply Graphics, and Play + Exec. Both run Steam/CS2 preflight, logFc for the selected profile, Apply Profile, Apply Graphics, then Play + Exec at the pinned revision. A mismatched or unverified FACEIT account stops normal progression. Before CS2 launch, verify Anti-Cheat is still connected. Do not send passwords, challenge responses, local paths, or account data to a dashboard. Private Activity shows fixed stages and can request Stop without releasing the job claim until Windows returns or the lease expires. An interrupted job may have changed settings; do not replay automatically.
