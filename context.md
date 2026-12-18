# CafeLauncher backend context

## Private ProDesk Home Remote dashboard

**The dashboard, tests, and independent ProDesk updater live in [`home-remote/`](home-remote/).** The Windows Home agent and its `cafe.bat` integration stay in [`Cs-script`](https://github.com/fabjoncela/Cs-script/blob/main/context.md#prodesk-dashboard-deployment-plan). This repository owns the Linux dashboard and local Wake-on-LAN relay.

### Deployed status

The private dashboard and its independent, non-root ProDesk updater are deployed. Pairing and desktop controls have been verified. On **December 18, 2026**, the owner used the phone dashboard over **4G cellular** to wake the gaming PC from a **full shutdown (S5)**. The dashboard recorded Tailscale reachability and showed **Café ready** after Windows sign-in.

### One-time setup runbook for a new host

1. Install a dedicated, non-root systemd service with its own restricted configuration and state outside Git. Choose an unused listener on `127.0.0.1`; do not reuse the public API listener on port 8090.
2. Route a separate HTTPS endpoint through **private Tailscale Serve**, not Funnel. Confirm the port is unused and restrict access to the owner and the paired Home agent as appropriate. The dashboard must enforce owner authorization for control requests; the Windows agent uses a separate scoped device credential. Do not add these routes to the existing public API, forward a router port, or change existing Funnel, Cloudflare, or Docker services.
3. Verify local health, private access from an authorized tailnet device, and that an unauthorized device and the public Café endpoint cannot reach the control routes. Test pairing and the separate S5 Wake-on-LAN flow from cellular before calling the rollout complete.

### Wake confirmation and later startup work

The optional server-local `CAFE_HOME_WINDOWS_TAILSCALE_IP` must be the fixed literal IPv4 for the paired Windows PC; never commit it. After an authorized wake, the dashboard can check that one peer through Tailscale for a bounded interval. Reachability is independent of the signed-in Café agent and is not proof of boot or sign-in. No reply is inconclusive. The dashboard retains the latest power-on check and shares only its timestamp and outcome with the authenticated Windows agent for the Settings view. See the [operating notes](home-remote/README.md#wake-and-reachability).

A pre-sign-in Windows service is a future Home PC-only option, not installed or implemented here. It would require separate approval, a least-privileged service account, separate authentication, and a local allowlist of fixed noninteractive tasks. Desktop actions remain sign-in-only; no Windows login bypass, automatic sign-in, or PIN/password handling.

### Updates after setup

The deployed dashboard-only [systemd pull timer](home-remote/README.md#automatic-updates) fetches `main`, validates and tests changed dashboard bytes, waits for pending jobs, and updates only the private dashboard. It verifies the owner-only loopback health check and restores the previous healthy program if the replacement fails. Pairing, environment, and state remain outside Git and are never replaced.

The GitHub deployment workflow continues to handle the API and mirror. Home Remote-only pushes (including their root documentation and CI-only changes) still run CI but do not restart either existing service. Manual backend workflow dispatch retains its existing behavior. No runner privileges, Funnel, Cloudflare, Docker, or router settings are added or changed.

### Home Remote UI rollout

The [implementation audit](home-remote/IMPLEMENTATION-AUDIT.md) records the prototype-to-production gaps and acceptance tests. The first step is the owner-only, read-only /preview path alongside the existing dashboard: real agent check-in, last wake evidence and recent jobs, with all PC controls disabled. Keep public Web Runner separate and preserve existing device clients. Wire the already supported private controls before adding Play actions.

The next rollout step is /controls: the same private UI with Power on, Open Steam, Open NVIDIA Control Panel, Open Café and Check Steam. It uses the existing owner and same-origin checks, single-job queue, wake cooldown and local action permissions. The original / dashboard and read-only /preview remain available. Play, FACEIT and pairing changes are not wired into /controls.
