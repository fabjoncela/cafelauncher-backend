# Optional Home Remote notifications and backend health alerts

**Status:** Review source only. The feature is disabled by default. Installation, enabling subscriptions, and real device delivery require independent acceptance; a source merge does not activate it.

## User experience

Open the private Home Remote dashboard, then Settings → Phone notifications. Enable notifications on this device, choose all action results or failures/uncertain results only, and optionally enable backend health alerts. On iPhone use the Home Screen web app. A test notification is explicitly requested by the owner; disable removes the device subscription. Tapping an alert opens the private Activity or Settings view, never runs an action. Private connectivity remains required to open the website. No offline cache is added.

## Architecture

Home Remote observes committed terminal job results after the original action transaction. It does not write notification state into the job database, run additional Windows polling, modify pairing or retry actions. Initial startup and pairing changes establish a baseline: an unobserved result near a restart may be omitted rather than replaying historical results. Activity is authoritative. `notification_delivery.py` owns the private per-device subscription and durable outbox, bounded retries and expiry, and exact provider restrictions. Ambiguous provider outcomes are not retried. Delivery is separate from action execution; provider acceptance does not prove phone receipt. A stable operator-provisioned Web Push identity and independently reviewed optional dependency are required; no keys or subscriptions belong in the repository.

`backend_health_alerts.py` separately observes recorded mirror publication generations and verifies explicitly selected completed backup evidence read-only. It emits a closed, minimal status projection to the Home trust domain. Unknown/stale evidence is not failure or recovery. Persistent lag and verified backup failure can generate deduplicated alerts, followed by fresh confirmed recovery. No backup is restored, no public endpoint or shared credential is introduced.

### Mirror-only local RPC (source review)

A strict read-only service mount cannot reliably open a WAL database after the
last writer closes and SQLite removes its transient WAL/SHM files. Do not make
the backend data directory writable to the collector or use immutable SQLite
on a changing live database. The optional same-UID Linux AF_UNIX bridge is
disabled unless the backend is explicitly configured with
`CAFELAUNCHER_MIRROR_HEALTH_RPC_ENABLED=1`. It uses a fixed independent private
socket, owner-only directory/node permissions, kernel peer UID verification,
exact request and response framing, bounded deadlines and no caller arguments.
The existing backend process opens only the existing database (mode=rw for
ordinary SQLite WAL coordination, PRAGMA query_only=ON) and selects the three
publication-state fields in one read. No profile/CFG/JSON read or write, public
route, editor/admin credential or publication operation is introduced.

The collector's explicit `project --mirror-local-rpc --projection ...` mode
uses no backend database path and, by default, backup remains Unknown.
Missing, invalid, timed-out or disabled RPC yields fresh Unknown instead of a
cached result. The old `--backend-db` mode and consumer contract remain
unchanged. The optional bridge does not stop the existing backend if unavailable.

### Completed backup verification with local mirror RPC (source review)

An operator may separately select a genuine **completed** private, publishing-paused
`backup.py` snapshot using `--backup-dir` with `--mirror-local-rpc`. This only
verifies an existing backup; it does not run backup creation, pause publication,
restore data or find/select a backup automatically. No snapshot is configured by
default and no deployment or permission change is performed by this code.

For this combined mode the selected directory must be an exact direct child of
`/var/lib/cafelauncher-backup-snapshots`, with a simple component name. The
dedicated root, selected directory and required asset directories must be root
owned, backend-service group, mode 0750; required DB/assets must be root owned,
same group, mode 0640 and single-linked. No symlinks, live data path, other
snapshot roots, or SQLite WAL/SHM/journal sidecars are accepted. A separately
reviewed operator process must provision this read-only closed copy and verify
its genuine completion/provenance; the path alone cannot prove a backup ran.
Do not grant the collector write access to the backup or live backend data.

The existing integrity and copied asset hashes are checked against only that
static snapshot. SQLite immutable read-only is appropriate only for this
independently closed snapshot, never for an active backend database. A 20-second
verification budget (SQLite progress handler, bounded asset reads and a final
revalidation of at most 4096 observed nested directory/file or missing-path
witnesses) yields Unknown if timed out or evidence is uncertain; genuine missing/corrupt content
within a trusted selected snapshot is Failed. Fresh mirror evidence is still
projected if backup is Unknown. Confirm the optional collector's effective
sandbox, timer/runtime deadline and read-only snapshot access before separately
enabling this mode. The current projection schema and consumer are unchanged;
no automatic backup creation, live DB read or synthetic alert is introduced.
An operator must separately provision the fixed socket directory and reviewed
unit policy; normal deployment does not enable that policy. Validate exact
socket ownership and process identity, then the new collector output, before
enabling the consumer, and keep rollback to disabled monitoring available.
No root-owned files, services, profiles or backups are changed by source review.

### Optional automated backup selection receipt (source review)

Static `--backup-dir` and ordinary mirror-only projection remain version 1.
An explicitly opted-in `--mirror-local-rpc --backup-selection` collector reads
only the fixed root's `selected.json` and the selected automated snapshot's
`completion.json`, which must be byte-identical, root-owned/backend-group
0640 single-link canonical sorted compact ASCII JSON plus newline (max 1024
bytes). Exact version-1 receipt fields are `version`, `snapshot` (canonical
`auto-YYYYMMDDTHHMMSSZ-<32 lowercase hex>`), integer UTC `completed_at`,
`snapshot_dev`, `snapshot_inode`, `db_dev`, `db_inode`. The name's creation
timestamp is only a bounded consistency check (completion within 3600 seconds),
not a freshness source. Receipt and snapshot/DB identity are checked before
and after the existing independent integrity/asset verifier. Only the
trusted future writer may issue the completion receipt after sealing and
verifying the snapshot, then atomically commit the selected pointer.
The receipt itself is metadata, not a published asset or part of the copied
database inventory.

The opt-in collector emits closed projection version 2, adding only
`backup_age` (`current`, `stale`, `unknown`), independent of `backup` integrity.
Age is stale strictly after 86400 seconds from the genuine completion, never
from directory mtime or verification polling. Invalid/future/missing/replaced
receipt or identity is Unknown for both. The new reader validates both closed
versions; existing installed consumers must not be given version 2 until
the coordinated upgrade. The reviewed age consumer emits a separate health
incident only after a genuine current receipt baseline, then a confirmed stale
receipt; first-observation stale or Unknown is not a historical incident.
Unknown or v1 fallback does not confirm recovery and cannot drain uncertain age
notifications. A confirmed current receipt recovers an active age incident.
The existing bounded pending/dedup and opted-in health subscription rules
apply; no new Sentry mirror events, provider sends or profile/action changes
are added. This review provides no writer, selection mutation, retention,
automatic job or activation.

**Rollback boundary:** stop the optional automated producer/selection rollout
and return the collector to static version 1 while retaining the newly
reviewed backward-compatible Home health consumer. It excludes or discards
uncertain age pending events on V1 without changing mirror or integrity
delivery. Do not select the older pre-V2 consumer binary while new age rows
or pending events can exist: its generic pending drain does not recognize the
age boundary. Reverting that binary requires a separately reviewed migration
that safely clears only age pending state under the consumer lock; no raw
outbox, existing incident, pairing, subscription or backup deletion is part
of this rollback.

### Consumer host UID boundary (source review)

Render the [consumer-only unit template](cafe-home-notification-health-consume.service.in)
with the independently verified nonroot publisher UID. Leave the exact
publisher UID check in the reader and the projection ACL unchanged. A per-user
systemd service with `PrivateTmp=yes` can implicitly enter a restricted user
namespace, even when the configured `PrivateUsers` property is false. An
otherwise readable projection then appears owned by the overflow UID rather
than the real publisher. The consumer-only unit explicitly uses `PrivateTmp=no`
to retain host UID identity, keeping `NoNewPrivileges=yes`, `UMask=0077` and
the private absolute state/outbox paths. Its consume path does not use the
temporary-file writer used by the separate projection producer. Do not accept
an overflow publisher UID, expand ACLs, or change the existing Home Remote
dashboard, sender, admin, backend or collector sandbox. A disposable stat-only
user-service probe verified the two namespace mappings without reading or
writing any consumer state. Installation and genuine application baseline remain
separate acceptance steps; a template change itself does not enable monitoring.

### Optional Sentry incident logging (source review, explicitly disabled)

The independent [mirror Sentry observer](mirror_sentry.py) is a secondary,
best-effort log of genuine committed mirror health events. It does not change
the collector, incident calculation, private dashboard, phone sender or public
error-report route. The existing outbox records the fixed mirror transition
even with no subscribed devices. The observer opens that exact existing
private outbox read-only and selects only closed mirror health event fields,
validates the known literals, then constructs a separate fixed sanitized
envelope. No raw stored payload, profile/CFG/JSON data, account, endpoint,
generation details, credential, or path is sent. Initial healthy/Unknown
observations and individual polling cycles are not incidents.

The optional owner-side service and timer templates remain off unless explicitly
staged and enabled. The operator must stage the exact reviewed
mirror_sentry.py and existing pinned error_reports.py as owner-private siblings;
the observer verifies the fixed transport source digest and reuses its
stdlib HTTPS transport without redirects, proxy, SDK, new project or token.
The separate opt-in setting CAFE_HOME_MIRROR_SENTRY_ENABLED=1 does not reuse the
public browser relay's automatic origin activation. No existing user consent
or public validator is widened.

A separate private ledger records an activation baseline (no historical
backfill), resets after a monitoring gap, ignores stale and future evidence,
and commits one bounded attempt before any transport call. Unknown delivery
results and interrupted attempts are never retried. The stable event ID and
bounded retained ledger prevent replay; rolling limits cap attempts at four
per minute and 24 per day, with at most one per run. A fixed fingerprint
groups each transition type; Sentry acceptance is not proof of email or phone
delivery, which depends on existing project rules and device preferences.
No synthetic live event is required for acceptance. A health transition that
never reached the existing private outbox is not recovered by this observer.

## Review and acceptance

The ordinary dashboard must continue working with notification modules absent or disabled. Companion modules and their optional dependencies require explicit staged review; the dashboard updater does not automatically install them. Preserve privacy and ownership boundaries, verified rollback, and ordinary job permissions. Run existing backend/Home suites plus the notification delivery, acceptance, transport, and health tests with disposable fixtures. Independently verify actual browser permission and subscription, app-closed phone delivery, tap navigation, duplicate/interrupted outcomes, stale health and recovery, and notification transport failures. Never report a shutdown acknowledgment as confirmation that the PC powered off.

## Disable and rollback

Stop optional delivery and health workers before turning off notifications. Restore the previously verified dashboard if necessary; retain existing private pairing, jobs, state and stable Web Push identity. Do not resend uncertain actions or restore backups automatically. Deployment-specific provisioning instructions remain operator-private.
