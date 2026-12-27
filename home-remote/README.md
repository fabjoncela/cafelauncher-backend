# Private Cafe Home Remote dashboard

This is the ProDesk/Linux half of Home Remote. The Windows agent and launcher are in [Cs-script](https://github.com/fabjoncela/Cs-script/tree/main/home-remote). This is not part of the public Cafe web app.

Run the tests with `python3 -m unittest discover -s home-remote -v`.

## Dashboard and pairing

Open the private Serve address at / for the Home Remote dashboard. The temporary /controls and /preview routes are no longer served.

Use **Settings → Pair a PC** to generate the one-time secret, then enter it in **Home PC Remote Control** in Cafe on the Windows PC. **Replace pairing** and **Unpair PC** have a separate confirmation screen. Updating the dashboard does not require re-pairing.

## Shut down gaming PC (review only)

Play > Session controls exposes a separately confirmed normal shutdown for the paired PC. It is disabled unless a ready agent checked in within 15 seconds and advertises the separately negotiated local shutdown opt-in with CS2 closed. Owner access, exact same origin, a pairing-bound expiring confirmation, an idle queue, one-time job ID and two-minute duplicate cooldown are enforced server-side. The agent checks CS2 again before acting. Windows acceptance is reported as **Shutdown requested**, not confirmed power-off. A lost claim or result, restart, or disconnected agent does not trigger another command. Activity retains the outcome; the latest retained result appears under the button. No actual shutdown or deployment is part of the fixtures.

## Start Home Agent (draft contract)

The button is disabled by default. It becomes available only when the owner previously opted in on Windows and a separate start-only listener has checked in recently, is ready, and the ordinary Home Agent is not online. It does not power on the PC, sign anyone into Windows, resume a paused Agent, or run any desktop action. Without the listener, start the agent in Home PC Remote Control on Windows. This backend does not install or ship a Windows listener.

After deliberate local opt-in, the paired Agent can enroll the starter at `POST /device/starter/enroll` with its existing device bearer and exactly `{"opt_in":true}`. The response contains a separate bearer token; it is not a desktop credential. The scoped token can POST `/device/starter/poll` with exactly `{"ready":true|false}` and receives only `{"start":null|"<opaque request ID>"}`. This is an immediate single-consumption response, not long polling. The Windows listener must also re-check local opt-in, CS2, whether the agent already runs (including paused), and other local blockers just before starting the fixed installed agent. A rejected attempt must not auto-retry. Either credential can POST `/device/starter/revoke` with `{}` to revoke only the starter. Replacing or revoking the main pairing removes the starter. The stored starter digest is also bound to the current pairing, so an old token remains invalid if an earlier dashboard build replaced the pairing.

The GitHub-verified Windows setup uses a separate `POST /device/starter/serve-check` challenge before managed enrollment. It creates only a short-lived volatile nonce, not a Starter registration. It needs the current full paired device, exact configured host and owner identity. The relay checks the exact HTTPS Serve proxy to its own loopback port and rejects Funnel or a competing route on that Serve port. The reply includes only the fresh nonce and exact origin, never the CLI configuration. Managed enrollment adds `private_nonce` and consumes the same pairing's 15-second approval exactly once after the relay checks the route again. An existing managed Starter cannot be rotated by bare legacy enrollment or ordinary full-bearer Starter revocation; retire it with its current scoped credential before re-enrolling. Explicit full PC unpair still revokes the Starter, and legacy pilot enrollment remains compatible when no managed registration exists. A missing or incompatible local Tailscale CLI stops setup without changing ordinary agent actions.

Managed enrollment is create-only and refuses any existing Starter registration, including legacy, stale, or inconsistent rows. Existing legacy enrollment behavior is unchanged. The owner-only Control Center displays a separate read-only **Starter registration** classification (Absent, Legacy, Managed, or Unknown for expired/inconsistent/unavailable state). This describes dashboard records, not receiver readiness, local enrollment, proof of private Serve configuration, or permission to retire. The classification never shows credentials or issues an enrollment challenge.

A separate owner-only Control Center link, **Remove legacy Starter registration**, is available only when the dashboard reports Legacy. It opens a distinct confirmation page with a fresh opaque form scoped to the exact paired device and legacy row. The POST requires owner identity, exact private Host and same Origin, explicit confirmation, and an atomic recheck of the same legacy row, no managed metadata, no fresh receiver/queued or claimed recent start and no active ordinary job. It consumes the form once and deletes only the exact legacy Starter row; it preserves PC pairing, ordinary Agent, jobs, settings and managed metadata. No automatic retry, local uninstall, Starter enrollment, or full-PC unpair is performed. If the registration changed or the response is uncertain, re-read Control Center before considering a new explicit operation. Managed, Unknown, and Absent never qualify.
The same-origin owner-only button issues one short request. It is not a remote job, has no path or arguments, and is not replayed after expiry, stale heartbeat, reported blocker, service restart, or pairing replacement. The page reports Request sent first; Agent is online means an ordinary signed-in agent heartbeat was observed, not proof that the listener launched it. Keep the optional listener off until Windows packaging and live verification are complete.

## First installation

- Use a separate non-root systemd user service; the supplied unit expects `dashboard.py` in `~/.local/lib/cafe-home-remote/` and its private configuration in `~/.config/cafe-home-remote/dashboard.env`. Configure `CAFE_HOME_ORIGIN` (exact private Serve HTTPS origin), `CAFE_HOME_OWNER` (Tailscale login), `CAFE_HOME_MAC` (wired Windows adapter), `CAFE_HOME_BROADCAST` (local LAN broadcast), `CAFE_HOME_DB` (private absolute path), and `CAFE_HOME_PORT` (loopback port). Never commit the deployed configuration or pairing database.
- Verify the loopback port plus an unused, distinct Serve HTTPS port with `tailscale serve status`, `tailscale funnel status` and `ss -ltn`. The service always binds to loopback; expose only through [private Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve). Do not change other listeners, publish with Funnel, put another reverse proxy in front of it, or expose the loopback port. The owner identity header is trusted only at this loopback origin behind Serve.
- Confirm an unauthenticated request is refused and the owner's `/healthz` returns JSON status before pairing. Test from cellular with Tailscale on/off, and verify existing public routes still work. Prove Wake-on-LAN from full S5 after the Windows agent is paired. A sent magic packet is not proof that the PC booted.

## Wake and reachability

Wake-on-LAN sends a local wired magic packet; that by itself does not prove the PC booted. Optionally set `CAFE_HOME_WINDOWS_TAILSCALE_IP` in the ProDesk user's private `~/.config/cafe-home-remote/dashboard.env` to the paired Windows PC's exact Tailscale IPv4 address. Use only a literal address in `100.64.0.0/10`, not its LAN address or a hostname. Do not put the actual address in Git. Omitting it preserves the normal wait for the Cafe agent. No firewall opening is required.

With the option set, an authorized dashboard wake starts one nonblocking check for up to about 90 seconds. A matched peer response displays **Peer replied at last check** under PC reachability; this is independent of the separate Cafe status. An unanswered check is inconclusive: Windows could still be starting or Tailscale may not have connected. The page keeps refreshing within the two-minute wake window until the user agent checks in. An active check or already-reachable peer prevents duplicate wake requests during that window.

For pre-sign-in reachability, Windows Tailscale must be running when no one is signed in; see [Tailscale's unattended mode documentation](https://tailscale.com/docs/how-to/run-unattended). A [TSMP response](https://tailscale.com/docs/reference/ping-types) verifies the peer path only, not the Windows login screen, sign-in, or Cafe desktop readiness. Desktop commands still require the separate signed-in user agent.

The dashboard keeps just the latest successful wake request's time and probe outcome. The authenticated agent can receive that optional summary in its normal poll, without a separate endpoint. A successful TSMP reply is preserved when the agent checks in; an incomplete check is reported as unconfirmed. Unpairing clears the summary. No peer address, identity, credential or probe output is stored in this history.

### Future plan: tasks before Windows sign-in

This release does not install a Windows service or execute any action before sign-in. If specific noninteractive tasks are approved later, use a separate opt-in Home PC service under a dedicated least-privileged account with a separate short-lived, scoped device credential. Start with a read-only readiness signal; sign off separately on each fixed noninteractive task, with local controls, timeouts, a record of who requested it, and deny-by-default behavior. Keep Steam, NVIDIA, and other desktop actions on the existing user agent. Do not store a Windows PIN or password, configure automatic sign-in, bypass the Windows sign-in screen, or accept arbitrary commands.

## Automatic updates

Once a gate-aware dashboard is running and its private health check passes, install the stable runner, initial updater, and two user units from the same reviewed commit (run from the repository root). The loopback owner-only `/healthz` must advertise the `X-Cafe-Deploy-Gate: 1` response header. On an existing installation, let the existing timer install the gate-aware dashboard first, verify that header, and wait for the previous deploy service to finish before replacing the updater. Resolve any pending legacy recovery with the previous updater before switching. Keep the already-installed dashboard and its private environment file:

```sh
install -d -m 0700 "$HOME/.local/lib/cafe-home-remote" "$HOME/.config/systemd/user"
install -m 0600 home-remote/deploy_dashboard.py "$HOME/.local/lib/cafe-home-remote/deploy_dashboard.py"
install -m 0600 home-remote/run_dashboard_deploy.py "$HOME/.local/lib/cafe-home-remote/run_dashboard_deploy.py"
install -m 0644 home-remote/cafe-home-remote-deploy.service home-remote/cafe-home-remote-deploy.timer "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user start cafe-home-remote-deploy.service
systemctl --user enable --now cafe-home-remote-deploy.timer
```

This runs as the dashboard's existing non-root user. Its home directory and GitHub HTTPS access must be available, and that user's systemd manager must already keep the dashboard running when logged out. No GitHub token, sudo rule, inbound webhook, or self-hosted runner change is needed. Manage write and merge access to `main` as production access.

The timer checks GitHub `main` about every two minutes. Dashboard changes are installed only after their matching tests pass. While checking for active work and restarting, the updater briefly pauses new action and wake requests. Existing job claims, progress, and results can still be handled. A pending job or live wake check defers the update to the next timer run instead of holding the dashboard closed. If the updater exits or is interrupted, the kernel releases the lock; leave the empty `.deploy-gate` companion file next to the database in place. The fixed updater will not replace a dashboard that does not advertise gate support. The owner-only loopback health probe must pass after restart; on failure the updater restores the previous code and checks it again. It will not retry the same failed revision unless an administrator clears the journaled failure marker at `~/.local/state/cafe-home-remote/deploy/failed-revision`. The service runs a stable local runner that can update the deploy helper, but the runner and systemd units still require a deliberate reinstall to change. Future changes that alter the database schema must preserve backward compatibility or be deployed as an explicit migration.

### Deploy helper updates

The runner stages only the exact `home-remote/deploy_dashboard.py` blob from the fixed GitHub repository's `main` branch. It verifies the fetched Git object, Python syntax, entry point, target service, and deploy gate interface without executing the staged bytes. The next timer run reconfirms the candidate with GitHub, preserves the existing helper, and atomically promotes it before its first run. A failed or interrupted first run restores the previous helper and quarantines the failed bytes. The old helper resumes on a later timer run; recovery does not restart the dashboard itself. The original helper still owns dashboard admission, active job checks, health checks, and dashboard rollback. No GitHub-sourced unit or runner code is automatically installed.

An existing ProDesk needs a **one-time manual bootstrap** of both Python files and the service unit above. To avoid a timer firing midway through that migration, stop only the deploy timer, let any in-progress deploy finish, then install the reviewed files and run `systemctl --user daemon-reload` followed by re-enabling the timer. Do not stop the dashboard. Writes to GitHub `main` are production code privileges: static checks catch incompatibilities, not deliberately unsafe reviewed code. The service journal distinguishes staging, acceptance, and rollback. The previous verified helper is retained beside the installed helper; an operator can restore it with the timer disabled, without changing the dashboard files.

For verification and troubleshooting:

```sh
systemctl --user list-timers cafe-home-remote-deploy.timer
journalctl --user -u cafe-home-remote-deploy.service -n 25 --no-pager
systemctl --user status cafe-home-remote.service
```

To stop only future automatic checks, run `systemctl --user disable --now cafe-home-remote-deploy.timer`. The last healthy dashboard remains running. This updater does not restart the API, the mirror, or Tailscale. Read-only dashboard changes can be used to verify an automatic deploy without moving data or sending a wake request.

The private agent's Do All progress response advertises `do_all_reason_v1: true`. Supported agents may report an optional fixed FACEIT verification reason in the claimed Do All job's v2 result. The owner-only Activity view translates it to next steps without capturing raw text, account details, or credentials. Old payloads without the reason still work.


## Phone controls and Activity

- In Settings, choose up to three pinned controls and a default Play profile. These are owner preferences on the ProDesk, shared across the owner's phone and laptop. Saving them does not queue an action or change Windows permissions.
- The Home, Play, Activity, and Settings pages show the current job. Do All names the phase, and newer agents can report a bounded Steam or FACEIT detail during a wait. The dashboard does not infer a Windows sign-in or a Steam launch from reachability or an older heartbeat. Activity keeps the recorded result and safe phase details behind **Show diagnostics**, not raw logs.
- On iPhone, open the private dashboard in Safari with Tailscale connected and choose **Share → Add to Home Screen**. Open the resulting **Cafe Remote** shortcut with the FC icon. There is no service worker or offline cache of private pages. The normal owner, pairing, Origin checks, and one-job limit still apply.
**Settings → About** shows the Windows agent build last reported by the paired agent and, when independently verified, its matching Cafe release. Older agents still work but may not report a version. Dashboard version and last verified deployment come from the ProDesk updater's health-verified revision marker for the running dashboard, not from a refresh or file edit. A manual install or mismatched marker displays Not verified.

Managed active-registration retirement has a separate two-step optional API. After the verified Windows Settings Remove flow has recorded durable Off, quiesced the exact receiver, and completed local helper cleanup, preserve the independently bound scoped credential until retirement is acknowledged. With the current full paired bearer and owner-only exact private Tailscale Serve origin, send JSON to POST /device/starter/serve-check with nonce (64 lowercase hex), intent "retire-active", retirement_digest (64 lowercase hex identifying the verified local receipt), and starter_token (43-character scoped token). Only a matching current managed scoped registration or the exact prior retirement receipt qualifies. Within 15 seconds, after local explicit confirmation, POST /device/starter/retire-active with confirm_retire_active=true, private_nonce, retirement_digest and the same starter_token. It verifies both credentials, exact scope, current private route and one-use challenge; if a recent Starter request or available receiver is still present, it refuses rather than retrying. A successful reply is {"retired":true,"already_retired":false}. After a lost reply, a newly authorized challenge with the same scoped credential and receipt can return already_retired=true only when no replacement registration exists. The backend receipt stores only scoped and paired digests and the local correlation digest, never plaintext credentials; it is revoked with full pairing. The local hash is not remote proof of file deletion: real local receipt validation remains the verified Windows controller's responsibility. No ordinary Home jobs, paired agent, normal sign-in task or permissions are modified. Do not automatically retry or enroll after success. The existing legacy scoped revoke and unused-registration recovery routes remain distinct.

## Profile Admin (dedicated private deployed pilot)

The approved Home Settings link now leads to the separate private Serve HTTPS
port 9444, dedicated system service and private standalone /admin/profiles page,
not the public Funnel listener. It admits only the existing exact owner identity
and private Host, with fixed background Serve/Funnel topology inspection.
Mutations additionally require exact same Origin, same-origin Fetch Metadata and
a fresh, one-use, operation/profile-bound form token. No Home device job,
pairing, permission or action route is involved. The review uses typed JSON
drafts and a CFG text editor; CFG is preserved byte-for-byte unless the owner
explicitly elects to replace it. Revision and base digest accompany a save.

For a new setup, require independently reviewed provisioning of the backend-owned AF_UNIX endpoint
/run/cafelauncher-profile-admin/admin.sock. Its directory must be a real
root/backend-owned directory without group/other write permission; the socket
must be backend-owned and inaccessible to others. The backend must enforce the
exact private-service peer UID and closed operation schema, not trust forwarded
identity or any sync/publish token. The private client verifies SO_PEERCRED; it has
no TCP fallback. Requests/responses are one bounded UTF-8 newline JSON record,
one request per connection, response ending EOF. Operation names are
list/get/save/issue-reset/cancel-reset; mutation IDs are random 43-character values.
The shared backend schema and admission are a separate review dependency.
The reset URL must use the configured public HTTPS origin, /profile-reset and
only a 43-character opaque fragment. The owner copies the link from a one-time
no-cache response. A lost response is unconfirmed, never automatically replayed;
deliberately issue a replacement only after checking current profile state.
No messages are sent.

The old inline Home admin flag CAFE_PROFILE_ADMIN_ENABLED remains **off** in
this topology. The Home user service only sets CAFE_PROFILE_ADMIN_LINK_ORIGIN
to the approved dedicated private origin; the dedicated service has its own
owner, Home origin, public origin and peer-UID settings. See
[Dedicated Profile Admin deployment](PROFILE-ADMIN-DEPLOYMENT.md) and
[the deployed checkpoint](CURRENT-EDITOR-RUNNER-CHECKPOINT.md).
For rollback, disable the public editor and its dedicated link/service
through the existing guarded routes; never relocate Home or reset all Serve
routes. No provisioned password or real editor mutation is inferred from
endpoint acceptance.

The client additionally refuses unknown fields in the entire backend response
(including nested V1 profile/graphics fields), malformed scalar values, any
bundle whose canonical digest does not match, and uncorrelated mutation
receipts. A save receipt must bind the same profile, request ID, expected
revision and original base digest; the resulting revision must be exactly the
same for an unchanged save or one greater for a changed save. Reset issue and
cancel receipts bind the exact profile and request ID; an issued link must
expire within the agreed 15-minute lifetime. A malformed or uncertain receipt
never reuses the consumed form.
