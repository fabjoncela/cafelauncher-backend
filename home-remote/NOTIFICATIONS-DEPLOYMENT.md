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
uses no backend database path; it cannot be combined with backup verification.
It writes the same authenticated closed projection, with backup Unknown.
Missing, invalid, timed-out or disabled RPC yields fresh Unknown instead of a
cached result. The old `--backend-db` mode and consumer contract remain
unchanged. The optional bridge does not stop the existing backend if unavailable.
An operator must separately provision the fixed socket directory and reviewed
unit policy; normal deployment does not enable that policy. Validate exact
socket ownership and process identity, then the new collector output, before
enabling the consumer, and keep rollback to disabled monitoring available.
No root-owned files, services, profiles or backups are changed by source review.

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

## Review and acceptance

The ordinary dashboard must continue working with notification modules absent or disabled. Companion modules and their optional dependencies require explicit staged review; the dashboard updater does not automatically install them. Preserve privacy and ownership boundaries, verified rollback, and ordinary job permissions. Run existing backend/Home suites plus the notification delivery, acceptance, transport, and health tests with disposable fixtures. Independently verify actual browser permission and subscription, app-closed phone delivery, tap navigation, duplicate/interrupted outcomes, stale health and recovery, and notification transport failures. Never report a shutdown acknowledgment as confirmation that the PC powered off.

## Disable and rollback

Stop optional delivery and health workers before turning off notifications. Restore the previously verified dashboard if necessary; retain existing private pairing, jobs, state and stable Web Push identity. Do not resend uncertain actions or restore backups automatically. Deployment-specific provisioning instructions remain operator-private.
