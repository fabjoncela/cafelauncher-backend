# CafeLauncher Backend

This is a standalone backend project in its own folder. It does not modify or import code into `ProjectCafe`.

The service provides anonymous read endpoints for profile bundles and release assets, a bearer-token-protected atomic profile sync endpoint, complete profile-bundle revision history, and a separate token-protected release publishing path. It uses Python's standard library and SQLite; no package installation is needed.

## Current status

- API implementation in `server.py`.
- Validation rules mirrored from the current CafeLauncher source for profile fields, graphics values/policies, CFG sensitivity, CFG URL migration, and website URLs.
- `import_repository.py` validates and imports the six checked-in profile/graphics/CFG bundles into the local SQLite database. The existing profile CFG URLs are rewritten to `/v1/cfg/{file}` routes.
- Twenty-nine standard-library unit and HTTP integration tests cover validation, import, CFG serving, backup, sync conflicts/history, publishing retries, staged-release cleanup, asset integrity, GitHub mirror ref-conflict/restart recovery, and the web-action session/ticket/claim/result flow including origin, CSRF, concurrent idempotency, browser-session isolation, interrupted-result consistency, and expired-upload handling.
- `github_mirror.py` publishes an atomic public GitHub snapshot and keeps a durable SQLite generation marker for restart-safe retries.
- CafeLauncher uses this API as its primary profile, graphics, CFG, and graphics-history source. When the API is unavailable, the launcher can read the public GitHub mirror; pending client edits remain local until the API returns.
- In the current source, `/` serves the optional CafeLauncher web action app, `/status` serves the prior status dashboard, and `/viewer` remains the read-only profile viewer. The action app is disabled for execution until `CAFELAUNCHER_ACTION_ORIGIN` is set and a compatible runner is installed on the client PC. The status page retains API health, profile count, latest profile save, mirror generation and last successful sync, backend-hosted releases, copyable diagnostics, and the deployed commit.
- The backend is deployed on the Ubuntu server as two `systemd` services, with SQLite/assets under `/var/lib/cafelauncher-backend` and the API bound to `127.0.0.1:8090`. Its public HTTPS path is provided by the existing Tailscale Funnel route; see [`deploy/DEPLOYMENT.md`](deploy/DEPLOYMENT.md).
- `.github/workflows/backend-ci-deploy.yml` runs tests on Python 3.10 and 3.14, then deploys successful `main` pushes through the dedicated server runner.
- Backend CI checks viewer metadata against the current CafeLauncher source. CafeLauncher CI runs the same parity check when profile, graphics, or launcher schema files change. Launcher-supported fields and profiles must exist in the backend; the backend may add metadata before the matching launcher feature merges.
- Keep the API validation rules aligned with the deployed CafeLauncher client; profile writes require a backend sync token and use revision checks.

## Run locally on Windows

Requires Python 3.10 or later.

Set two different random tokens in the current PowerShell session, then start the server. Keep the values private and do not add them to this folder:

```powershell
$env:CAFELAUNCHER_SYNC_TOKEN = '<random sync token, at least 32 characters>'
$env:CAFELAUNCHER_PUBLISH_TOKEN = '<different random publishing token, at least 32 characters>'
python .\server.py
```

By default the API listens only on `127.0.0.1:8090`. The SQLite database and release files are created under `data\`. To use another data directory, set `CAFELAUNCHER_DATA_DIR`. `CAFELAUNCHER_PORT` can change the port; binding is restricted to loopback so the service can sit behind Funnel or another HTTPS proxy. Startup requires two distinct tokens, each at least 32 characters. The threaded HTTP server caps concurrent workers and applies a 30-second socket timeout.

Check the local health endpoint:

```text
http://127.0.0.1:8090/v1/health
```

The server requires two different tokens at startup: one for profile sync and one for artifact publishing. Each must be at least 32 characters; there are no default development tokens. Public read routes do not require a bearer token. Sync and publishing routes require the matching bearer token.

## Public per-profile password editor (approved deployed pilot)

Default-off for new installations and separate from anonymous Web Runner actions.
The December 27 approved pilot is deployed; see the [current checkpoint](home-remote/CURRENT-EDITOR-RUNNER-CHECKPOINT.md).
Enable a new installation only after
approval of the complete private administrator bridge and production ingress
acceptance: `CAFELAUNCHER_EDITOR_ENABLED=1`,
`CAFELAUNCHER_EDITOR_AUTH_MODE=profile-password-v1`, exact HTTPS
`CAFELAUNCHER_EDITOR_ORIGIN`, and matching `CAFELAUNCHER_ACTION_ORIGIN` for
editor Apply. Old owner bearer/bridge credentials cannot authenticate this
public editor. Existing sync/publish tokens and public reads/action tickets
remain unchanged.

The player selects an exact supported profile and signs in with its separate
editor password. Scrypt-v1 uses fixed N=131072, r=8, p=1, 32-byte random salt,
32-byte verifier, explicit 192 MiB max memory, and two concurrent KDF slots.
Passwords are NFC-normalized, at least 8 characters, at most 256 UTF-8 bytes.
Store only salt/verifier/generation, no plaintext. Global and per-profile
fixed pre-KDF quotas (including one unknown-profile bucket) and dummy
verification for unknown credentials bound expensive work; a public ingress
abuse-control design remains mandatory because shared buckets can be denied
by attack. No untrusted forwarded headers are used. The approved pilot requires continued measurement of actual production load.

An editor cookie is Secure, HttpOnly, SameSite=Strict, short-lived and bound
to exact profile and credential generation; every editor route checks it.
A save rechecks generation inside its transaction, including receipt replay.
Sign out revokes only the current editor session; switch profiles by signing in again.
Graphics DisplayPolicy is fixed/read-only ApplyPreset, matching existing validation.
Existing profile/graphics validator, revision/base-digest CAS and append-only
history are preserved. Editor Apply checks a fresh scoped editor session,
saved revision and exact origin before creating the existing public action
ticket; the public Web Runner action API itself remains intentionally anonymous.

Only an independently authorized local private-admin bridge may call the
backend profile list/get/save/reset issue/cancel helpers. The production
backend attempts a Linux Unix socket only when the explicit
`CAFELAUNCHER_EDITOR_ADMIN_ENABLED=1`, `CAFELAUNCHER_EDITOR_ADMIN_UID`
(exact dedicated private-admin nonroot UID) and
`CAFELAUNCHER_EDITOR_ADMIN_GID` (reviewed shared group) are configured.
The fixed path is `/run/cafelauncher-profile-admin/admin.sock`; its existing
directory must be backend/root-owned, correct group, not symlinked, not group
writable and inaccessible to others. Socket mode 0660, exact backend owner
and group, reverse Linux SO_PEERCRED exact dashboard UID are required. No TCP
listener or generic command. On startup config/admission failure only the
new profile editor is disabled for that process; existing public backend
remains available. These settings and OS ACLs were independently admitted for the approved
ProDesk pilot; they remain default-off for other installations. No public
admin route issues grants. Each private
issue creates at most one active random grant for an exact profile, stores
only its hash, current generation and 15-minute expiry, and returns the link
once. A deliberate new issue cancels the previous grant. The reset link uses
the URL fragment (not a query), scrubbed immediately by the reset page. GET
and link previews do not consume it. Reset target-name preview is deferred;
confirm the intended profile with the administrator before choosing a password.
Explicit same-origin JSON reset POST
requires the high-entropy grant, custom intent, exact Origin and Host;
atomically consumes the matching grant, changes the password verifier and
generation, deletes the profile's old sessions. Concurrent reset attempts
cannot both commit. No automatic login, delivery, replay or real credential
provisioning is implied. A lost response requires checking the new login or
asking the private administrator for a deliberate new grant.
Ordinary service SIGTERM requests leave the HTTP serving loop at its normal
poll boundary and remove only the socket inode admitted/created by that
process. Startup still refuses any preexisting node, including one with the
expected UID/GID; an unclean SIGKILL or old release can leave a stale node
requiring separate operator-proven no-listener/inode-specific recovery.
No automatic stale or foreign socket deletion is introduced.

Editor ingress hardening (deployed source path): after parsed HTTP headers, at most
four editor routes may execute concurrently; at most two of those slots are
sign-in/reset routes. Other public API/Runner operations do not consume these
slots. Editor JSON body receipt has an absolute eight-second monotonic
read deadline (not merely a per-read idle timeout); incomplete/expired
bodies close the connection and do not enter KDF/save processing. General
HTTP connection/header slow-drip, total request worker pressure before
routing, and reverse proxy abuse controls are unchanged and still require
production ingress monitoring. A saturated editor may temporarily return
429 even to a legitimate player; an already authenticated profile and
private admin bridge remain usable during bootstrap-only saturation.

After exact profile/generation/session/CSRF authorization, process-local
fixed canonical-profile quotas permit up to 120 editor reads and eight save
attempts (including exact replay) per minute per profile. No untrusted
forwarded headers or attacker-defined bucket keys are used. Sign-out is
not charged. The quota resets on process restart; a shared profile under
attack can be delayed. A rate-limited uncertain save retains the exact
request ID/body for later retry, or explicitly discard/reload. Private IPC
admin, sync/publish and ordinary anonymous Runner actions remain separate.
Public player saves preserve the exact current CFG (CAS first); private
admin explicit CFG replacement and legacy sync remain unchanged. History
restore as draft restores profile/graphics but never substitutes historical
CFG for the current opaque CFG.

Retention: authorized operators may use the read-only aggregate command
`python tools/editor_retention_report.py --db /protected/data/cafelauncher.sqlite3`
against the exact deployed DB as a separately authorized operational check.
It reports DB/WAL/logical/free bytes, audit outcome counts/oldest/newest UTC,
save receipt counts/expiry/oldest/newest, private reset receipt counts,
profile history counts/age, and expired player receipts with no session
only as a cleanup candidate count. No raw identifiers, profile names, CFG,
credentials, grant values, request data or row deletion. Collect a baseline
and daily samples during a staged pilot; review unexpected 429/408, failed
public action health and DB growth, and disable only the new editor if
resource pressure or unclassified errors arise. Accepted/replay audit,
profile history and save receipt/tombstone retention requires explicit
owner-approved retention/export policy; no automatic deletion is introduced.
Existing short-lived reset-administration receipt expiry behavior is unchanged.
Without policy, valid authorized writes can still grow storage over time.

The closed rejected-audit budget remains 20 records/60 seconds, retaining
the newest 2,000 rejected records, with no raw subject/profile/path/password/
grant/cookie in rejection records. Accepted writes and receipts remain
transactional. Bounded KDF and rejection-audit work do not solve network DoS;
production ingress and audit retention must still be verified. Private Home
Remote controls, pairing, Starter, sync/publish, and ordinary public actions
remain separate. The approved pilot passed private peer admission and hosted
HTTPS browser fixtures; continue real resource/retention monitoring and do
not infer actual player password/save/Apply acceptance. New deployments still
require independent peer admission, exact ingress configuration and approval.

## API contract

### Public reads

The deployed web action app is served at `/` and offers Apply profile, Apply game graphics, and Play + Exec for a selected profile. An optional Check this PC card reports runner, Steam, active-session, and CS2 discovery status; it is not required before using an action. The page keeps the six latest action summaries in the current browser tab and offers retries only for read-only checks, expired requests, or known no-change skips. The history does not store local PC paths or device details. The one-time setup link downloads the current runner from the CS-Script GitHub Release; the player opens it once to install and register the handler for that Windows account without admin rights. Runner v0.5.0 updates itself on later web actions. If Deep Freeze or another reset removes user files at reboot, staff must include the runner and registration in the saved PC image or reprovision it during maintenance.

The status dashboard is at `/status` (also available at `/stats`) and links back to CafeLauncher at `/`. It also displays the last GitHub push time for `Cs-script`, `cafelauncher-backend`, and `cafelauncher-backend-mirror`; timestamps refresh in the browser every minute and the server caches public GitHub metadata for five minutes. The browser viewer at `/viewer` presents current profile values, graphics settings, and CFG text, with home and backend-status navigation links. Search filters current setting rows and CFG lines; profile comparison loads a consistent backend snapshot and displays only differences. Its “Profile saves” history lists every saved bundle revision and lazily displays the profile, graphics, and CFG values from that same save, with an option to filter unchanged profile/graphics values. It is read-only and requests the `/v1` endpoints listed below from the backend host.

| Method and route | Response |
| --- | --- |
| `GET /v1/health` | Service status and application version; returns `503` if SQLite storage is unavailable. |
| `GET /v1/repository-status` | Cached public GitHub `pushed_at` timestamps for the launcher, backend API, and read-only mirror; individual repository failures are reported independently. |
| `GET /v1/viewer-schema` | Profile/CFG choices, viewer sections, field labels/groups, and enum labels used by `/viewer`. |
| `GET /v1/profiles/{name}` | Latest profile JSON. |
| `GET /v1/profiles/{name}/bundle` | Latest profile, graphics preset, and CFG from one saved revision; used by the home-page profile summary to show CS2 resolution without an extra request. |
| `GET /v1/graphics/{name}` | Latest graphics preset JSON. |
| `GET /v1/cfg/{filename}` | Latest CFG as UTF-8 text, such as `fab.cfg`. |
| `GET /v1/graphics/{name}/history?limit=3` | Current distinct graphics snapshot plus up to three older graphics-only versions. |
| `GET /v1/profiles/{name}/history?limit=20&beforeRevision=...` | Revision dates for profile saves, newest first. Optional cursor pages through older revisions. |
| `GET /v1/profiles/{name}/history/{revision}` | Complete saved profile, graphics, and CFG bundle for one revision. |
| `GET /v1/releases/latest` | Most recently published release manifest. |
| `GET /v1/releases/{version}/manifest` | Manifest for one exact published release version; used by the publisher to recover safely from an ambiguous retry. |
| `GET /v1/releases/{version}/launcher` | Immutable launcher asset. |
| `GET /v1/releases/{version}/graphics-module` | Immutable graphics module asset. |
| `GET /v1/tools/logihub/latest` | Latest mirrored Logitech helper metadata. |
| `GET /v1/tools/logihub/{version}` | Immutable mirrored Logitech helper asset. |

Profile, graphics, and CFG reads include an `ETag` and `X-Profile-Revision`. Mutable reads use `Cache-Control: no-cache`.

The viewer fetches `/v1/viewer-schema` before loading profile data. The backend derives profile choices from its profile-to-CFG registry and serves display metadata alongside the API contract. Settings fields are rendered from API values and schema sections; field groups, friendly labels, and known enum values come from that metadata. If a launcher field or supported enum changes, update the backend validation and viewer metadata together.

### Web action requests

The optional web-action protocol uses short-lived tickets and structured results. It does not use the public profile mirror and does not expose the profile-sync or release-publishing tokens.

The API is disabled unless `CAFELAUNCHER_ACTION_ORIGIN` is configured to the exact HTTPS origin that serves the page, including a non-default port when present (for example, `https://cafelauncher.example:10000`). The service rejects requests from a different `Origin` and rejects cross-site Fetch Metadata. A same-origin browser session is anonymous; it does not authenticate a player. The page must confirm the selected action/profile before creating a state-changing request. The runner executes as the local Windows user and checks Steam/CS2 state itself.

| Method and route | Purpose |
| --- | --- |
| `GET /v1/actions/session` | Create/refresh an `HttpOnly`, `Secure`, `SameSite=Strict` browser session and return a CSRF token for same-origin requests. |
| `POST /v1/actions` | Create an allowlisted profile or PC-detection request using a browser-generated 256-bit base64url request ID. |
| `POST /v1/actions/{requestId}/claim` | Check the runner version and atomically claim a compatible request. An outdated runner receives a terminal update-required result before it can claim or execute the action. |
| `POST /v1/actions/{requestId}/events` | Upload bounded progress steps and one terminal result using the claim capability. |
| `GET /v1/actions/{requestId}` | Read request progress/result from the same browser session that created it. |

Create body: `{"action":"detect-pc","profile":null,"clientRequestId":"<43-character base64url random ID>"}`. `play-exec` requires a registered `profile` name. The page obtains a CSRF token from the session route and sends it in `X-Cafe-CSRF`. The created request ID is the browser-generated ID; the database stores only its SHA-256 hash. If the response is lost, the page retries the same body and ID so one browser click cannot create a duplicate ticket.

Claim body: `{"runnerVersion":"0.7.0","protocolVersion":1,"claimCapability":"<runner-generated 43-character base64url value>"}`. The runner reuses that same capability if it must retry the claim request and then sends it as `Authorization: Bearer …` for result events. The server stores only its hash. Progress event body: `{"eventId":"<UUID>","state":"RUNNING","step":{"name":"Steam discovery","status":"SUCCESS","detail":"Steam detected."}}`. A terminal event has a terminal `state` and a bounded `result` object; its data shape is action-specific and rejects unknown fields.

Request tickets expire after 90 seconds if unclaimed. A claimed run has a bounded 3-minute result-upload window: the runner stops a launcher subprocess after two minutes, and the remaining minute allows it to report the outcome. A request with no final result after that window is reported as `INTERRUPTED`; the page must not launch it again automatically. Play + Exec results include `executionOutcomeKnown`; it must be `false` exactly when the runner reports `INTERRUPTED`. The page keeps actions locked until the player confirms they checked this PC. Request IDs and upload capabilities are stored as SHA-256 hashes and are redacted from HTTP access logs. Detection results may include the paths requested by the player, but exclude Steam account IDs. Other profile-edit/sync and cleanup actions are not enabled by this API.

The deployed runner checks GitHub's immutable runner release manifest before claiming an action and updates itself side-by-side when a newer release is available. The backend requires runner v0.7.0 or newer; older runners are reported as out of date instead of leaving the page stuck in `CLAIMED`. Runners older than v0.5.0 do not have the updater and must be updated once by downloading and opening the latest runner from the home page. The page shows the current action stage and its live elapsed time; downloaded reports include the server-recorded intervals between stages.

### Profile sync

Send a full bundle using `PUT /v1/profiles/{name}/sync` with `Authorization: Bearer <sync-token>`:

```json
{
  "expectedRevision": 0,
  "profile": {
    "SchemaVersion": 1,
    "ProfileName": "Example"
  },
  "graphics": {
    "SchemaVersion": 1,
    "ProfileName": "Example",
    "Settings": {}
  },
  "cfg": "sensitivity \"1.2\"\n"
}
```

The example is only a shape example; CafeLauncher profiles and graphics presets have additional fields and validation. `expectedRevision: 0` creates the first revision. Later writes must send the current revision. A stale revision returns `409 Conflict` and the current revision number. A successful write returns the revision and SHA-256 hashes for all three values. An identical bundle returns the existing revision with `unchanged: true`; it does not add history or queue another GitHub mirror generation.

Sync validation checks the launcher profile field types and ranges, supported push-to-talk key names, website URL shape, graphics setting ranges/enums and required values, refresh policy, and exactly one valid CFG `sensitivity` command in the range `(0, 20]`. Graphics `DisplayPolicy` is canonicalized to `ApplyPreset`, matching CafeLauncher's `ConvertTo-CafeGraphicsPreset`. It rejects unknown profile fields such as the retired `CS2Sensitivity` JSON field. Legacy raw GitHub CFG URLs are accepted only for the current profile-to-file mapping and normalized to backend routes. The launcher must still validate before applying values.

CFG downloads are limited to 2 MiB, matching the current launcher's CFG API limit. Mutable reads expose revision metadata and ETags.

### Release publishing

Upload each asset with the separate publishing token:

```text
PUT /v1/admin/releases/{version}/launcher
PUT /v1/admin/releases/{version}/graphics-module
PUT /v1/admin/releases/{version}/manifest
```

The manifest request is JSON and may contain a `releaseNotes` string. Both assets must be uploaded first. The server computes their sizes and SHA-256 hashes; clients retrieve these values from `GET /v1/releases/latest`. A staged asset cannot be replaced by different bytes, even before its manifest is published; identical upload retries are allowed. Use a new version after abandoning a partially staged release.

The optional helper mirror supports `PUT /v1/admin/tools/logihub/{version}` with the publishing token. It computes and returns the helper's size and SHA-256; anonymous clients can fetch the latest metadata and the immutable versioned asset. The public mirror currently has no helper version published.

Launcher release versions must use CafeLauncher's four-part dotted `CAFE_RELEASE` format (`YYYY.M.D.N`) and a real calendar date. The `/v1/releases/latest` route and GitHub mirror choose the numerically highest version even if an older release is uploaded later. Helper versions keep their independent tag format.

Launcher release uploads must be between 10,000 and 1,000,000 bytes, matching the current CafeLauncher updater's metadata validation. The graphics module is limited to 8 MiB.

`publish.py` uploads a launcher/module release or helper binary and checks the server-returned hashes. It can be used from a trusted local machine or a separate release workflow; the backend CI workflow does not publish launcher artifacts.

Manual publishing examples. This publisher is separate from the active CafeLauncher updater, which continues to use the Cs-script GitHub and Google Drive distribution paths:

```powershell
$env:CAFELAUNCHER_PUBLISH_TOKEN = '<publishing token>'
python .\publish.py release --base-url 'https://<server>.ts.net' --version '2026.11.07.1' --launcher 'C:\path\cafe.bat' --graphics-module 'C:\path\ApplyGraphics.ps1'
python .\publish.py tool --base-url 'https://<server>.ts.net' --tool logihub --version 'v0.1.0-c54d.1' --asset 'C:\path\logihub.exe'
```

The tool artifact is optional. The second command mirrors the existing Logitech helper release; it does not fetch the upstream binary by itself.

## Import existing profiles

The import tool reads the selected repository checkout and writes only to this backend's ignored `data/` directory. It does not edit source files. It validates all six profile JSON files, six graphics presets, and six CFGs before making a single SQLite transaction. It refuses to import if the database already contains profile revisions.

Dry-run:

```powershell
python .\import_repository.py --repo-root 'C:\Users\Admin\Desktop\ProjectCafe' --dry-run
```

Import:

```powershell
python .\import_repository.py --repo-root 'C:\Users\Admin\Desktop\ProjectCafe'
```

The initial local import has been performed. It created revision 1 for FabMode, ArliMode, BrileMode, ArmlMode, OliMode, and Provmode. The imported checkout's `profiles/`, `graphics/`, and CFG files match the local `origin/main` asset paths at import time; later profile/graphics changes must be imported or synced separately. No old GitHub commit history is imported.

## Backup

For separately reviewed automated backup staging, Linux's opt-in
`backup.py --published-only <new-private-directory>` uses the complete SQLite
online snapshot as the authoritative published release/tool inventory. It copies
and checks only those immutable asset paths, never unpublished staged upload
fragments or later releases. A concurrent profile edit or later publication
does not make the snapshot inconsistent. The existing manual full-copy default
remains unchanged and still requires pausing publishing. The opt-in candidate
must be independently sealed and verified before selection; this command does
not schedule backups, choose a snapshot, delete copies, or send alerts. The
producer performs point-in-time 1 GiB free-disk reserve checks (not guaranteed
allocation against other writers) and a total copied-data bound; its
120-second cooperative I/O deadline cannot interrupt a blocked kernel read
or write. The eventual automation must also enforce an external hard runtime
limit and disk reservation before sealing or switching any selection.
The opt-in source connection is read-only/query-only; an idle WAL database
without required sidecars under a read-only mount may refuse to open. This
must keep the previous verified selection, never open a live immutable URI
or escalate to writable access. Only the copied candidate is normalized to
DELETE journal mode, verified and checked for absence of SQLite sidecars.

Create each backup in a new or empty private directory outside the live backend data directory. The script uses SQLite's online backup API so committed WAL data is included, then copies the release and helper asset directories:

```powershell
python .\backup.py 'D:\CafeLauncherBackups\2026-11-07'
```

Pause publishing while the backup runs to keep the database and asset snapshot aligned. Restore by stopping the service, preserving the current data directory, copying the backed-up database and asset directories into the configured data directory, then starting the service and checking `/v1/health` and the latest profile/release endpoints. Keep backups off the public web root and do not include tokens.

Incomplete launcher uploads can leave files under `data/releases/<version>/` without a published database record. `inspect_staged_releases.py` reads the data directory resolved by `server._data_dir()`. From a local checkout this defaults to that checkout's `data/`; the deployed service uses `/var/lib/cafelauncher-backend`. Run the production commands on the Ubuntu backend host as the `cafelauncher` service user so they inspect the deployed database and files:

```bash
sudo -u cafelauncher env CAFELAUNCHER_DATA_DIR=/var/lib/cafelauncher-backend /usr/bin/python3 /opt/cafelauncher-backend/current/inspect_staged_releases.py
sudo -u cafelauncher env CAFELAUNCHER_DATA_DIR=/var/lib/cafelauncher-backend /usr/bin/python3 /opt/cafelauncher-backend/current/inspect_staged_releases.py --version 2026.11.09.1
```

These commands inspect the deployed server because they set its data directory explicitly. For a local development checkout, use `python .\inspect_staged_releases.py` from PowerShell and remember that it inspects local `data/`, not the deployed server. Same-byte retries are safe. If an unpublished staged version contains different intended bytes, use a new version or explicitly clean the orphan after reviewing the inspection report. Cleanup prompts for the exact version, rechecks under a SQLite write lock that it is unpublished, and verifies that the file names, sizes, and hashes still match the displayed inventory before removal. To clean one production orphan, pause publishing and run this on the backend host; automatic cleanup is not performed:

```bash
sudo -u cafelauncher env CAFELAUNCHER_DATA_DIR=/var/lib/cafelauncher-backend /usr/bin/python3 /opt/cafelauncher-backend/current/inspect_staged_releases.py --remove-version 2026.11.09.1
```

## Tailscale Funnel deployment shape

The Ubuntu service is bound to loopback and exposed through Funnel. CafeLauncher clients can use the HTTPS `*.ts.net` URL without joining the tailnet. Do not bind the application to `0.0.0.0` when relying on Funnel as the public entry point.

The API and mirror worker use separate `systemd` services, with secrets in root-readable environment files outside the project folder. The step-by-step Ubuntu checklist and pending automated-deployment bootstrap are in [`deploy/DEPLOYMENT.md`](deploy/DEPLOYMENT.md). Back up the SQLite database plus `data/releases/` and `data/tools/` together with `backup.py`.

## GitHub fallback mirror

The backend publishes its public data to the separate, public, data-only repository [`fabjoncela/cafelauncher-backend-mirror`](https://github.com/fabjoncela/cafelauncher-backend-mirror). For a new installation, initialize the configured branch (default `main`) with a README commit; the GitHub Git API cannot create a branch in an empty repository ([GitHub refs API](https://docs.github.com/en/rest/git/refs)). Create a fine-grained GitHub token scoped only to that repository with Contents: write permission. Store it on the Ubuntu server in `/etc/cafelauncher-github-mirror.env` (mode `0600`), separate from the API sync and publishing tokens:

```text
CAFELAUNCHER_GITHUB_REPO=fabjoncela/cafelauncher-backend-mirror
CAFELAUNCHER_GITHUB_BRANCH=main
CAFELAUNCHER_GITHUB_TOKEN=<fine-grained-token>
```

The backend records a new mirror generation in the same SQLite transaction as every changed profile bundle, release publication, helper publication, and repository import. Identical profile bundles do not create a revision or mirror job. Graphics history records only revisions where the graphics JSON changed, matching CafeLauncher's GitHub path history; profile-only or CFG-only syncs do not appear as graphics versions. Run `python3 github_mirror.py --watch` as a separate persistent service. It checks for new generations every 10 seconds, retries failures with increasing delays capped at 20 minutes, and resumes pending generations after process or machine restart. `python3 github_mirror.py --once` attempts one update; `--status` shows whether the last generation reached GitHub. The example systemd unit is `deploy/cafelauncher-github-mirror.service`; adjust its paths/user and use the same `CAFELAUNCHER_DATA_DIR` as the API service before installing it.

Each successful update is one GitHub commit containing a `mirror-manifest.json`, current profile/graphics/CFG files, recent graphics history, published releases, and mirrored helper assets. The manifest maps logical API resources to raw GitHub paths and includes revisions and SHA-256 values consumed by the current CafeLauncher mirror fallback. Existing binary limits stay below GitHub's 100 MiB per-blob limit, although frequent large-file updates increase mirror repository history and storage. [GitHub Git blobs API](https://docs.github.com/en/rest/git/blobs), [GitHub repository limits](https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits)

If GitHub is unreachable, the saved backend data and dirty generation remain in SQLite; the worker retries later. If the machine hosting the backend is powered off, new API saves cannot reach it. CafeLauncher keeps failed edits in a local pending queue and retries them when the backend returns while a session token is available. If a previous request may have committed but its response was lost, the editor requires the user to retry that exact queued request, review/discard it, or cancel before saving another edit.

## Current CafeLauncher integration and release boundaries

The **logFc** row below **Do All** sends the selected profile in an action ticket. It requires Web Runner 0.7.12 or newer. The runner uses that PC's Home PC settings and the same FACEIT routine as the desktop launcher. The API receives progress and result status only. Credentials stay on the Windows device. Older runners can still claim the existing web actions.

The backend-integrated CafeLauncher client is active on the source project's `main` branch and uses this API for profile, graphics, and CFG reads plus atomic profile-bundle writes. Reads fall back to the public GitHub mirror only after validating manifest identity, expected paths, and payload hashes. The client checks revisions, reads successful writes back, and keeps failed writes locally for retry.

Launcher distribution and profile data are separate. **Launcher updates remain on the original `Cs-script` GitHub update endpoints and the existing Google Drive distribution workflow.** The backend release manifest and publisher are available, but they are not wired into the launcher updater; no launcher release has been published through this backend as of 2026-11-09. Keep the graphics module's reviewed Git blob SHA pin and its GitHub source. The optional Logitech helper download also remains on its separate GitHub release. These are current boundaries, not unimplemented profile API integration.

The initial data import created revision 1 for each profile and did not import old GitHub commit history. Backend profile history begins with the first imported/synced bundle; graphics history includes only revisions that changed graphics data. A restored older database can lower profile revisions, so the launcher warns before accepting a lower primary-backend revision and defaults to cancel.

Keep mirrored validation rules synchronized with CafeLauncher's profile and graphics schema. The source project remains the authority for launcher behavior. Continue using the read-only profile viewer and public mirror as documented; do not treat backend release publishing as the active updater until a separate release-channel migration is planned, staged, and verified.

## Security notes

- Public read URLs expose the published profile, graphics, CFG, and release data to anyone who knows or discovers the URL.
- A bearer token entered on a shared PC may be recoverable from that PC. Do not embed the sync or publish token in the launcher.
- The GitHub mirror token belongs only on the server. The cafe client needs no GitHub credential for anonymous fallback reads.
- The app logs request method/path/status but not authorization headers or request bodies.
- The API binds to loopback locally and in deployment; Tailscale Funnel provides the public HTTPS entry point. Do not expose the API listener directly to the internet.
- Keep backups private. Do not commit `data/`, `.env`, or any real token.

### Review-only Web Runner connection acknowledgement

A separate default-off acceptance stage uses
`CAFELAUNCHER_RUNNER_READINESS_EXPLICIT_ENABLED=1` with the exact verified
`CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION` and automatic flag off.
Only a deliberate button requesting the distinct fixed
`/v1/actions/readiness/challenge/explicit` route can open the check scheme;
the old automatic challenge route remains unavailable, even from stale JS
or storage. The current page does not automatically warm up or launch the
check in this stage, and successful acknowledgement never stores an automatic
capability marker. Challenges are bound to this stage and exact release,
and still require session/CSRF, separate one-use native bearer, 20-second
expiry and same-session status. Both flags enabled together fail closed.
This is an all-deliberate-visitors stage, not an owner-specific authentication
feature. Keep it off until separately approved for genuine browser acceptance;
a successful native ACK does not itself authorize automatic rollout.

The optional `CAFELAUNCHER_RUNNER_READINESS_ENABLED=1` route is **off by default**
and must stay off until the independently reviewed compatible Windows Runner
has been released and owner approval obtained. The existing action session
cookie and CSRF authorize creation of a separate 20-second challenge. Two
independently random values are returned: a session-scoped check identifier and
a one-use native acknowledgement capability; only hashes are retained. One
challenge per session and 256 total active challenges are admitted. The native
check-only URI carries the capability to the fixed HTTPS acknowledgement route;
it cannot claim, cancel or execute any action. Status uses a fixed path and a
header, not a raw ID in the URL; it is readable only by the existing browser
session. Expired, malformed, cross-session and replayed checks fail closed.

First load paints the page and shows Checking, then makes at most one
same-session, no-store GET for a recent authenticated Runner action receipt.
Only a matching fresh server event with an exact version can show Connected.
The lookup has a five-second timeout; missing, old, malformed, blocked and
offline evidence is Connection not confirmed, never proof of Not installed.
The disposable Chromium/loopback HTTPS fixture in `test_runner_browser_review.py`
checks first open, refresh, a new tab, simulated one-use native acknowledgment,
session separation, offline and malformed receipt fallback. It simulates a
Windows browser identity on Linux CI and simulates the native acknowledgment;
this test does not qualify an installed Runner, external-app
consent, or the fixed private backend origin.
There is no automatic external-protocol launch, including the legacy warmup.
When the check-only route is disabled, the button says Refresh connection
status and only repeats the passive receipt lookup. When it is enabled, the
deliberate Check connection button uses the separate check-only scheme,
which the old cafelauncher action handler never receives. Its challenge is
bound to the exact configured release in both modes; another version cannot
acknowledge it. Browser/Windows external-app consent cannot be bypassed. A
browser may ask on first use, and the player decides whether to allow it.
No connected status, capability or protocol-support hint is stored in browser
storage. Responding does not attest the executable independently or prove
Steam/CS2 readiness; actions keep all existing checks. No action ticket or
update is launched by a connection check.


The historical automatic server flag remains separate from the explicit
staging flag. In this review, it only enables the normal challenge endpoint
for a deliberate click; it does not cause the browser to launch any protocol
on page load. With both flags off, the button retries only the passive recent
receipt lookup. Both flags remain off in production. The explicit flag and
exact release coordinate can be staged only after disposable installed-Runner
and real-browser acceptance and owner approval. Do not enable automatic
readiness or change the explicit 0.7.16 to 0.7.17 version coordinate here.
