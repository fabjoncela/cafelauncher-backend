# Optional daily backup retention (source review only)

The existing producer's pure seven-success retention plan is unchanged. This
separate companion is **not called by the producer yet**, has no executable
command, timer, installer or production setting, and is disabled by default.
No source merge alone enables deletion. A separately reviewed explicit
operator rollout must wire the call directly after a new durable,
independently verified selection, retaining the original producer lock
continuously, the prior receipt and the same hard runtime deadline/cgroup.
Never invoke as a standalone cleanup of historical snapshots.

The function counts only exact `auto-YYYYMMDDTHHMMSSZ-<32 lower hex>` snapshots
whose canonical root-owned completion receipt agrees with the exact directory
and DB inodes, whose closed inventory equals the copied published DB inventory,
and whose existing static integrity verifier succeeds independently under the
real nonroot backend UID. Root-owned directories and files must have exact
0750/0640 modes, single-link files, and same Linux mount ID (including
bind-mount rejection), no-follow held descriptors, bounded component/depth/
entry limits, stable identity and no sidecars. Failed, malformed, unknown,
manual, staging and quarantine entries are never eligible. Unknown state is
not counted; a protected receipt absent from verified inputs aborts all
retention. At most 128 automatic candidates may be inspected per invocation;
the producer deadline bounds all work, with external service timeout required.

Retain newest seven genuinely verified completions plus exact current and
prior selection even if older. Reverify the candidate before each mutation,
reopen and compare exact root/file identities and unchanged protected selection
and completion receipts. Under the same producer lock, atomically rename the
eligible directory to a fresh non-selected root-owned quarantine in the same
root, fsync, compare complete inventory again, then unlink only the exact
previously inventoried entries via held directory descriptors, no wildcard,
no recursive path deletion and no mount traversal. Recheck the root,
selection and quarantine identity before each unlink/rmdir; fsync each directory.
On interruption or any uncertainty the isolated quarantine remains excluded,
never resumed automatically. Failed staging/seal/scratch cleanup is a separate
review; enough disk headroom is required even with retention enabled.

This design assumes the separately provisioned fixed root and immutable
release tree are root-owned/non-writable by backend or unrelated principals,
and all root snapshot/selector mutations use the same producer lock. It does
not claim protection against arbitrary malicious root or external
out-of-contract privileged mutation. Before enabling real deletion, review
mount/ancestor/permissions/service sandbox contract, real root Linux
disposable tests and integration with the exact backend UID verifier/reader.
No manual or failed snapshot is automatically removed. No test should use
production paths; the private test seam receives a unique temporary root,
synthetic fixture verifier and inventory, and is not production admission.

Tests: `python -B -m unittest -v test_daily_backup_retention.py`. The default-off
test is portable; `RootRetentionTests` require actual disposable Linux root
and exercise exact eligibility, unexpected inventory, symlink/hardlink,
protected receipt mismatch, changed selection and changed candidate. They
test mechanics only; integrated real database/UID verification and negative
interruption tests must still complete before production rollout.
