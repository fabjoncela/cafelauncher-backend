# Disposable systemd observer fixture review (no cleanup authority)

The source is not imported or called by the production writer. The existing
CI uses Ubuntu-hosted runners with a trusted root test step; actual availability
of systemd, cgroup v2 and bind mount support remains to be proven in the hosted
run. The ordinary non-root/Windows tests cannot prove this. Run only on an
ephemeral GitHub-hosted Ubuntu runner, never self-hosted or a paired PC/server.
A proposed independently reviewed root step (no persistent unit or network):

    unit="cafe-backup-supervision-fixture-$(python -c 'import uuid; print(uuid.uuid4().hex)').service"
    sudo -n systemd-run --system --wait --collect --pipe --unit="$unit" \
      --property=Type=oneshot --property=KillMode=control-group \
      --property=Delegate=no --property=ProtectControlGroups=yes \
      --property=PrivateMounts=yes --property=TimeoutStartSec=60s \
      /usr/bin/python3 -B "$PWD/test_daily_backup_supervision_hosted_fixture.py"

The verifier derives the exact fixture unit/control group from real
/proc/self/cgroup, checks root/PID1 systemd and canonical transient unit
properties via systemctl, verifies a read-only cgroup mount, no nested or
unexpected child cgroups, and exactly its own process in the held cgroup.
The fixture proves temporary same-device bind-mount rejection by real kernel
mnt_id, and rejects a live setsid worker and an escaped-session descendant
after its leader exits. The latter exits naturally after eight seconds; the
unit hard timeout and KillMode=control-group are safety nets. The fixture checks
its mount namespace differs from PID1 before creating any temporary bind mount.

A separate negative invocation of the exact script outside the fixture unit
or with a deliberately mismatched non-destructive unit property should fail,
not be accepted as a test success; do not execute a different payload.
Do not create nested cgroups as part of this first fixture: the cgroup view
must be read-only, and genuine nested-child refusal would need a separately
reviewed native supervisor fixture demonstrating the prohibited state without
weakening the admitted unit. Any missing property, systemd or mount capability
fails closed. No production roots, backup files, configuration or deletion
are involved. Even a passing hosted fixture does not prove unrelated backend
UID processes lack open stage descriptors or authorize actual cleanup.
