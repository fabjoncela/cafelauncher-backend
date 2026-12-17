# CafeLauncher backend context

## Private ProDesk Home Remote dashboard

**Status: dashboard and tests staged under [`home-remote/`](home-remote/); server setup and pipeline integration are separate.** The Windows Home agent and its `cafe.bat` integration stay in [`Cs-script`](https://github.com/fabjoncela/Cs-script/blob/dot/home-remote/context.md#prodesk-dashboard-deployment-plan). This repository will own the Linux dashboard and local Wake-on-LAN relay.

### One-time authorized setup on the ProDesk

1. Install a dedicated, non-root systemd service with its own restricted configuration and state outside Git. Choose an unused listener on `127.0.0.1`; do not reuse the public API listener on port 8090.
2. Route a separate HTTPS endpoint through **private Tailscale Serve**, not Funnel. Confirm the port is unused and restrict access to the owner and the paired Home agent as appropriate. The dashboard must enforce owner authorization for control requests; the Windows agent uses a separate scoped device credential. Do not add these routes to the existing public API, forward a router port, or change existing Funnel, Cloudflare, or Docker services.
3. Verify local health, private access from an authorized tailnet device, and that an unauthorized device and the public Café endpoint cannot reach the control routes. Test pairing and the separate S5 Wake-on-LAN flow from cellular before calling the rollout complete.

### Updates after setup

Extend the existing [backend deployment pipeline](deploy/DEPLOYMENT.md#automated-tests-and-deployment) only after the new service is configured and verified. The current pipeline deploys tested `main` commits and controls only the API and mirror; a docs commit does not install Home Remote. Add a dedicated dashboard preflight, health check, and rollback for its own release. If verification fails, restore and check the previous healthy dashboard revision, leave its persistent state intact, and do not restart the API or mirror solely for a dashboard rollback. Do not broaden the self-hosted runner's existing privileges beyond the fixed, reviewed deploy operation.
