# CafeLauncher backend context

## Private ProDesk Home Remote dashboard

**The dashboard, tests, and independent ProDesk updater live in [`home-remote/`](home-remote/).** The Windows Home agent and its `cafe.bat` integration stay in [`Cs-script`](https://github.com/fabjoncela/Cs-script/blob/dot/home-remote/context.md#prodesk-dashboard-deployment-plan). This repository owns the Linux dashboard and local Wake-on-LAN relay.

### One-time authorized setup on the ProDesk

1. Install a dedicated, non-root systemd service with its own restricted configuration and state outside Git. Choose an unused listener on `127.0.0.1`; do not reuse the public API listener on port 8090.
2. Route a separate HTTPS endpoint through **private Tailscale Serve**, not Funnel. Confirm the port is unused and restrict access to the owner and the paired Home agent as appropriate. The dashboard must enforce owner authorization for control requests; the Windows agent uses a separate scoped device credential. Do not add these routes to the existing public API, forward a router port, or change existing Funnel, Cloudflare, or Docker services.
3. Verify local health, private access from an authorized tailnet device, and that an unauthorized device and the public Café endpoint cannot reach the control routes. Test pairing and the separate S5 Wake-on-LAN flow from cellular before calling the rollout complete.

### Wake confirmation and later startup work

The optional server-local `CAFE_HOME_WINDOWS_TAILSCALE_IP` must be the fixed literal IPv4 for the paired Windows PC; never commit it. After an authorized wake, the dashboard can check that one peer through Tailscale for a bounded interval. Reachability is independent of the signed-in Café agent and is not proof of boot or sign-in. No reply is inconclusive. See the [operating notes](home-remote/README.md#wake-and-reachability).

A pre-sign-in Windows service is a future Home PC-only option, not installed or implemented here. It would require separate approval, a least-privileged service account, separate authentication, and a local allowlist of fixed noninteractive tasks. Desktop actions remain sign-in-only; no Windows login bypass, automatic sign-in, or PIN/password handling.

### Updates after setup

After the first install passes validation, enable the dashboard-only [systemd pull timer](home-remote/README.md#automatic-updates). It fetches `main`, validates and tests changed dashboard bytes, and updates only the private dashboard. It verifies the owner-only loopback health check and restores the previous healthy program if the replacement fails. Pairing, environment, and state remain outside Git and are never replaced.

The GitHub deployment workflow continues to handle the API and mirror. Home Remote-only pushes (including their root documentation and CI-only changes) still run CI but do not restart either existing service. Manual backend workflow dispatch retains its existing behavior. No runner privileges, Funnel, Cloudflare, Docker, or router settings are added or changed.
