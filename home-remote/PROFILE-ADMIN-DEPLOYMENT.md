# Dedicated private Profile Admin (approved pilot; default off for new hosts)

The approved December 27 ProDesk deployment is recorded in the
[current operational checkpoint](CURRENT-EDITOR-RUNNER-CHECKPOINT.md).
The instructions below remain the required provisioning/recovery runbook for
new hosts; do not rerun against an already healthy installation.

The Home Remote user unit intentionally uses PrivateTmp. On a per-user systemd
manager, that setting can implicitly create a restricted user namespace; the
host backend UID may be unmapped there. The strict Profile Admin reverse peer
check must **not** accept the overflow UID, weaken ACLs, or disable this Home
sandbox. The dedicated admin-only listener runs as the existing owner account
under the **system** manager, retaining PrivateTmp, NoNewPrivileges, and exact
nonroot kernel UID checks. This is a separate deployment, not an extra Home Agent
or Windows update. The existing Home Remote service, updater, pairing, DB,
actions and HTTPS route are not relocated or restarted just to provision it.

## Review and acceptance gates

- Hosted real systemd fixture: actual distinct test UIDs, named ACL, strict
  reverse peer, valid host-namespace client succeeds; restricted user namespace
  and wrong caller UID fail. No installed persistent test unit.
- Disposable HTTP tests: dedicated handler has no Home Remote, pairing, job,
  wake or public editor endpoints; owner exact Host and private topology are
  required for GET, owner exact Origin and CSRF for mutation. Health returns
  only an aggregate status after strict socket list/render.
- Before production, verify both selected ports are still unused, current
  backend/user identities and ACL match approved exact values, existing
  routes and current release hashes, and genuine private Serve/owner identity.
  Public Funnel never points at the new listener. Never use proxy HTTP headers
  as an independent token; the existing loopback/host trust model is retained.
- Systemd unit must run nonroot as exact owner with actual host mapping of
  backend UID; verify /proc/PID/uid_map and kernel peer check from the actual
  dedicated service. No new user, root-running web app, privileged proxy,
  global policy or user manager modification. Keep all existing controls and
  home/private route healthy.

## New-host deployment (requires separate owner approval)

1. Keep both editor/admin feature flags off until the exact reviewed source and
   hosted tests pass. Select exact verified public backend release identity.
   Reuse existing backend root-owned runtime directory/socket provisioning:
   owner UID 994, named admin UID 1000, dedicated group GID 970, strict backend
   socket mode 0660 and both SO_PEERCRED verifications. Do not change these
   numbers if actual deployment differs; stop and review the scope.
2. Install exact reviewed `dashboard.py` and `profile_admin_service.py` in a
   new versioned, root-owned, non-writable directory under
   `/opt/cafelauncher-profile-admin/`; verify hashes before switching its own
   `current` pointer. Install the separately reviewed
   `cafe-profile-admin.service` system unit. This unit has no access to the
   owner's home (ProtectHome) and no Home DB/owner pairing configuration file
   is loaded. Its exact UID/GID are the existing owner account. No changes to
   the existing Home user service, manager, or public backend updater.
3. Create root-owned mode 0600 /etc/cafelauncher-profile-admin.env outside Git:
   - CAFE_PROFILE_ADMIN_DEDICATED_ENABLED=1
   - CAFE_PROFILE_ADMIN_SERVICE_UID=1000
   - CAFE_PROFILE_ADMIN_PEER_UID=994
   - CAFE_PROFILE_ADMIN_OWNER: copy only the existing verified Tailscale owner
     login from its protected configuration, do not print it or copy Home
     pairing keys.
   - CAFE_PROFILE_ADMIN_HOME_ORIGIN: exact current private Home HTTPS origin.
   - CAFE_PROFILE_ADMIN_ORIGIN: same exact private Tailscale hostname, HTTPS
     port 9444, no suffix/path.
   - CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN: exact approved public editor HTTPS
     origin, distinct from both private origins.
   These are identity/endpoint settings, **not** sync/publish bearer tokens.
4. Confirm dedicated TCP loopback 8766 and HTTPS port 9444 have no existing
   listener/Serve/Funnel mapping or competing foreground session; create only
   the dedicated private Tailscale Serve route 9444 → http://127.0.0.1:8766.
   Never use Funnel or modify/reset existing routes. Start only the new
   service with the backend editor flags still OFF. The genuine owner health
   endpoint should return 503/endpoint-stat (the backend socket does not yet
   exist); wrong owner/Host/Origin must already fail. Check the actual new
   MainPID owner UID and host UID map includes backend UID 994 exactly.
   Only then enable the backend editor/admin flags in the existing guarded,
   owner-approved rollout with backup and idle check. Now require dedicated
   owner health/list 200 through the exact HTTPS route and real peer UID,
   public editor/reset 200, public /admin 404, and existing public/Runner and
   private Home health. Never create a real reset link until all acceptance
   gates succeed.
5. After the new admin route is healthy, explicitly set only
   CAFE_PROFILE_ADMIN_LINK_ORIGIN to the exact dedicated private HTTPS origin
   in a separate Home user service drop-in. Do **not** enable the old local
   CAFE_PROFILE_ADMIN_ENABLED flag; conflicting flags fail closed. Use the
   existing gated Home deployment and idle restart to show the link in
   Settings only, then verify Home health, pairing, controls and all existing
   routes. The new Private Profile Admin returns to the original Home Settings
   origin. The Settings link deliberately sends only its own origin as Referer; a browser's same-site user-activated top-level navigation to the bare list must provide that exact origin. If browser privacy settings remove it, open the approved private Admin URL directly (direct navigation); do not weaken the source gate. No new public link, session cookie or broad authorization.

Rollback: disable editor first via its original guarded flag rollback and
verified graceful backend socket cleanup (retain data, backup, profile changes,
and existing services). Stop/disable only the new system unit, remove only the
exact new dedicated route, and remove only its exact activation/link drop-ins
using the existing idle gates. Never reset all
Tailscale Serve routes or delete unknown socket inodes. The old local admin
path remains off. Preserve all credentials, pairing and Home startup settings.

Future updates of this new root-owned source need a separate approved,
immutable verified release/rollback route; the existing Home user updater
must not autonomously write privileged system unit files or the dedicated code.
