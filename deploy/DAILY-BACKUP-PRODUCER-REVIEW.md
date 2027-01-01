# Daily backup producer review (source only)

`daily_backup_producer.py --create-one` is an explicit one-shot entry, not a
scheduler, installer, or privilege grant. Optional retention is separately
reviewed and disabled unless explicit `--retain-seven` accompanies creation. It refuses the
normal nonroot invocation and all alternate directory arguments. Do not install,
run, or grant sudo for it on a production server based on this source review.
Actual deployment, exact source/receipt integration, independent privileged
Linux fixtures and operator acceptance are separate prerequisites. No service,
timer, flag, selected snapshot, or live backend state changed in this review.

## Required reviewed host contract

- Use exact trusted root-owned deployed source in the immutable current release
  directory. Fixed data root `/var/lib/cafelauncher-backend`; never read the
  backend environment file or pass credentials to the subprocess.
- Independently provision `/var/lib/cafelauncher-backup-staging` root:backend
  group 0710 and `/var/lib/cafelauncher-backup-snapshots` root:backend group
  0750 on the same filesystem, not beneath one another, with reviewed mount/
  ancestors and capacity. The backend service identity is `cafelauncher`.
- External scheduler/one-shot service must have a hard runtime limit and
  `KillMode=control-group`; restrict writable paths to these dedicated roots
  and the existing SQLite open/WAL requirements. The internal 600-second
  deadline and process-group kill are bounded best effort, not a guarantee of
  interrupting a blocked kernel I/O. Run no concurrent producer; the fixed
  root-owned `.daily.lock` serializes this writer. Do not acquire the API DB
  write lock for the entire backup or stop profile/CFG editing.
- Reserve space for **both** private backend-owned staging and independent
  root-owned copy, plus data growth and retained history. Source and seal
  check caps and a 1 GiB free-space reserve; these are point-in-time checks,
  not guaranteed allocation. External quota/reservation and hard runtime
  supervision are still necessary. No daily schedule can be admitted before
  reviewed scratch cleanup and retention are actually supported.

## Writer/selection boundary

Run the existing `backup.py --published-only` through a credential-free,
nonroot backend-UID child, pinned to the trusted checkout. A private unique
stage is not a completed backup. A second fresh *root-private* copy is created
with no-follow source handles, regular single-link owner checks and bounded
closed inventory from the copied SQLite database; source files are never
chowned in place, including the database. Root-owned sealed paths have
backend-group read/traverse only (0750 directories and 0640 regular files).
Fsync files and directories; expose the unselected closed candidate by
same-filesystem rename. Independently invoke existing completed static backup
verifier as the backend UID on that exact candidate, including SQLite integrity
and every published release/tool asset size/hash. Any failure leaves it
unselected with no completion receipt. This is not defense against a malicious
root or compromised live backend service account fabricating a whole coherent
snapshot; the trusted producer and live service are the source authority.

After verification write `completion.json` create-new, root:backend 0640,
regular single link, canonical compact ASCII sorted JSON plus final newline,
maximum 1024 bytes. The only fields are `version:1`, `snapshot` with exact
`auto-YYYYMMDDTHHMMSSZ-<32 lower hex>` name, `completed_at` Unix UTC seconds,
`snapshot_dev`, `snapshot_inode`, `db_dev`, `db_inode`. Time is bounded and
never inferred from the filename. The eventual reader's independent age test
is strictly greater than 86400 seconds. No extra DB hash operation is required
for selection because the existing independent integrity and asset verifier
remains authoritative inside the static root-owned trust domain. Root writer
re-opens prior selection and exact completed identities, refuses malformed or
changed state, and replaces `selected.json` atomically with identical bytes
only after the complete candidate is verified. Fsync the containing directory.
If failure occurs after selector rename but before durable readback, report
uncertain and never infer which selection survived or start retention. Before
rename any failure preserves existing selection. No automatic retry.

Retention planning preserves seven newest verified snapshots plus exact
current and previous even if older. The optional retention companion
(DAILY-BACKUP-RETENTION-REVIEW.md) is called only from the durable post-switch
branch under the original continuously held producer lock after capturing the
prior exact receipt, and only after successful selected scratch identity readback.
Scratch uncertainty after durable selection returns a closed retention-unavailable
status when retention would otherwise run; it does not delete or roll back.
First selection without prior skips deletion. It remains
off by default, and independently reviewed explicit rollout and native Linux
tests are prerequisites. Failed, unknown and manual paths are never admitted
as inputs or deletion targets. No scratch cleanup is included in this branch;
do not schedule unattended until the separate scratch review is completed.

## Test status

`python -B -m unittest -v test_daily_backup_producer.py` includes pure receipt,
retention, and actual Linux root-only disposable temporary tree tests. No fake
UID checks are used for privileged test admission. The latter tests require a
real disposable Linux root runner, never the live backend. An actual fixture
must additionally verify the full fixed-root one-shot in a disposable namespace
with real nonroot backend UID, deployed exact root-owned source, producer exit,
static verifier readback, interruption/failure atomicity, and external
supervision before the implementation is admitted. Cross-test canonical receipt
with exact selection reader after branch integration. Windows pure tests do
not establish Linux privilege or deployment readiness.


## Scratch evidence prerequisite only (no cleanup authority)

The writer retains the exact input directory descriptor through the completed
selector transition under the existing producer lock. It records closed
source entry identities during seal, verifies them again after copying, then
rechecks the same selected receipt and input root/entry identities after the
durable transition. The same-suffix input alone is eligible for later review;
the renamed seal is the completed snapshot and is not scratch. A failed
post-selection scratch check is reported separately from the successful
snapshot selection. Both outcomes deliberately retain the input and forbid
unattended scheduling; failed, unknown and manual paths remain untouched.

The existing child wait confirms only the fixed child leader exited, not
absence of descendants or unrelated backend-UID open descriptors. No recursive
deletion or cleanup call is admitted. A later separately reviewed cleanup
implementation must establish bounded, genuine child/supervisor quiescence and
keep held input/selector/producer lock evidence, use a backend-UID no-follow
dirfd cleanup rather than privileged recursive deletion, and allow root to
remove only the verified empty same-run directory under its held trusted
parent. Any mismatch/uncertainty retains the path. Do not infer global FD
absence or schedule periodic writes pending real Linux cleanup tests.
