# Private Café Home Remote dashboard

This is the ProDesk/Linux half of Home Remote. The Windows agent and launcher are in [Cs-script](https://github.com/fabjoncela/Cs-script/tree/dot/home-remote). This is not part of the public Café web app.

Run the tests with `python3 -m unittest discover -s home-remote -v`.

## First installation

- Use a separate non-root systemd user service; the supplied unit expects `dashboard.py` in `~/.local/lib/cafe-home-remote/` and its private configuration in `~/.config/cafe-home-remote/dashboard.env`. Configure `CAFE_HOME_ORIGIN` (exact private Serve HTTPS origin), `CAFE_HOME_OWNER` (Tailscale login), `CAFE_HOME_MAC` (wired Windows adapter), `CAFE_HOME_BROADCAST` (local LAN broadcast), `CAFE_HOME_DB` (private absolute path), and `CAFE_HOME_PORT` (loopback port). Never commit the deployed configuration or pairing database.
- Verify the loopback port plus an unused, distinct Serve HTTPS port with `tailscale serve status`, `tailscale funnel status` and `ss -ltn`. The service always binds to loopback; expose only through [private Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve). Do not change other listeners, publish with Funnel, put another reverse proxy in front of it, or expose the loopback port. The owner identity header is trusted only at this loopback origin behind Serve.
- Confirm an unauthenticated request is refused and the owner's `/healthz` returns JSON status before pairing. Test from cellular with Tailscale on/off, and verify existing public routes still work. Prove Wake-on-LAN from full S5 after the Windows agent is paired. A sent magic packet is not proof that the PC booted.
- Do not add this service to the existing automated API/mirror deploy until the first install is verified. Add dedicated health checks and an independent rollback at that stage.
