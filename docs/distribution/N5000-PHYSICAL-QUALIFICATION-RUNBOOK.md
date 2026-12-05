# XYNOOS HyperCore — N5000 Physical Deployment and Acceptance Runbook

Audit date: **2026-12-05**. Target: Intel Pentium Silver N5000 / Intel UHD
Graphics 605 host running Debian-family Linux.

## Current verdict

**OWNER_GATED / NOT RUN.** No installation, persistent service, stress test,
reboot, or physical kernel mutation was performed for this qualification. This
runbook prepares a staged owner review; it does not authorize its privileged
stages.

The signed public Debian APT release is Preview.3 (`0.1.0~preview.3-1`). The
current Preview.4 source candidate is not published. The Preview.4 CI package
from source `9e6385db35a7c2065a9921702be8b47526f2b78e` had SHA256
`c626b213ca41a68009aeeb269cc1a814c7d2b4562402779fb66c788ecc1fd7b8` and
reproduced across two clean build roots. It is **unsigned, unattested, and not
eligible for installation**. Do not treat it as the physical candidate.

The package installs `/usr/bin/xynoos` and documentation only. It has no
`xynoosd` executable, service unit, maintainer scripts, or automatic service
activation. The CLI can create an explicit grant bound to one user-owned
delegated cgroup's path, device, and inode, but a grant does not demonstrate a
sustained, closed-loop adaptive lease under real workload contention. The
production daemon remains unqualified for that behavior. **Stage J is BLOCKED /
DO NOT RUN.** Do not handcraft an authorization contract or substitute direct
cgroup writes. The grant command does not install, start, or authorize a system
service; on a non-root invocation it requires a user-private `--state-dir` (the
default `/var/lib/xynoos` is system-owned).

## Current read-only host baseline

Captured on 2026-12-05 without `sudo` or system changes:

| Area | Observed value |
| --- | --- |
| OS / kernel / init | Debian GNU/Linux 13.8 Trixie; `6.12.118+deb13-amd64`; systemd |
| CPU / GPU | Intel Pentium Silver N5000, 4 cores / 4 threads; Intel UHD Graphics 605, `i915` |
| RAM | 3,926,458,368 bytes total; 2,158,710,784 bytes available at capture |
| ZRAM | `/dev/zram0`, 3,834,428 KiB active, LZ4 selected, priority 100, 563,576 KiB used |
| Disk swap | `/swap/swap`, 4,194,300 KiB, priority -2, 1,828 KiB used |
| VM / THP | `vm.swappiness=100`; `page-cluster=0`; THP `always`; defrag `madvise` |
| OOM / zswap | EarlyOOM active; systemd-oomd inactive; zswap disabled |
| CPU / storage | `schedutil` on four CPUs; `mq-deadline` on internal `mmcblk0` |
| Pressure / storage | Memory PSI avg10 was 0.00; root filesystem had 23 GiB available |

These are a timestamped observation, not a permanent host contract. Re-run Stage B
before an owner-approved operation. Preserve administrator-managed settings.

## Shared safety and stop rules

- Keep at least 8 GiB free before any owner-approved artifact inspection.
- Use the exact approved package from the signed public APT repository. Never
  install an unsigned Actions artifact or use `dpkg --force`.
- Do not use `swapoff`, change ZRAM/zswap/THP/sysctl/governor/frequency/GPU/I/O
  settings, create cgroups under `/sys/fs/cgroup`, or write to `/sys`, `/proc`,
  or cgroup control files as a manual workaround.
- Do not use force rollback, purge unresolved recovery state, or reboot to clear
  an error. Preserve logs and journals and stop for owner review.
- Stages marked OWNER_GATED require the owner to approve that exact stage. No
  approval is implied by this document or by a passing CI job.

## Staged owner procedure

### Stage A: Candidate artifact identity

**Privilege:** none. **Current status: BLOCKED for Preview.4.** A published and
owner-approved release is required before physical installation.

```bash
set -euo pipefail
PKG="./xynoos-hypercore_<approved-version>_amd64.deb"
sha256sum -c SHA256SUMS
dpkg-deb --field "$PKG" Package Version Architecture
dpkg-deb --contents "$PKG"
gh --version
if ! gh attestation verify --help >/dev/null 2>&1; then
  echo "STOP: this GitHub CLI does not support attestation verification" >&2
  exit 2
fi
gh attestation verify "$PKG" \
  --repo samuelindra123/xynoos-hypercore \
  --signer-workflow samuelindra123/xynoos-hypercore/.github/workflows/apt-publish.yml
```

Record the release URL, workflow run, exact source commit, package version,
package SHA256, attestation result, and independently pinned APT fingerprint
`494518E0726F9C019CFE091ECC02D315D84DD76E`. The installed GitHub CLI on the
developer host during this audit was 2.46.0 and does not provide `gh attestation
verify`; that host must stop here until the owner supplies an approved verifier.
Do not install or update tools as part of this plan. The current Preview.4
validation artifact has no release attestation and fails this stage.

**Expected state change:** none. **Stop/recovery:** any missing asset, unsupported
verification command, mismatch, or invalid attestation blocks installation. Keep
the bytes and output; do not rename or repair the artifact to make it pass.

### Stage B: Current host baseline

**Privilege:** none. Capture a fresh baseline immediately before any approved
installation.

```bash
date -Is
cat /etc/os-release
uname -a
lscpu
lspci -nnk
free -b
cat /proc/swaps
cat /sys/block/zram0/comp_algorithm 2>/dev/null || true
cat /proc/sys/vm/swappiness /proc/sys/vm/page-cluster
cat /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null || true
cat /sys/kernel/mm/transparent_hugepage/defrag 2>/dev/null || true
cat /sys/module/zswap/parameters/enabled 2>/dev/null || true
for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do printf '%s: ' "$f"; cat "$f"; done
for f in /sys/block/mmcblk0/queue/scheduler; do printf '%s: ' "$f"; cat "$f"; done
systemctl is-active earlyoom 2>/dev/null || true
systemctl is-active systemd-oomd 2>/dev/null || true
cat /proc/pressure/memory 2>/dev/null || true
df -h /
```

**Expected:** timestamped host identity and tuning snapshot; at least 8 GiB free.
**Expected state change:** none. **Stop/recovery:** if identity, disk headroom, or
administrator settings differ from the reviewed plan, stop and update the record;
do not tune the host to match this snapshot.

### Stage C: Rootless extraction and binary inspection

**Privilege:** none. Run only after Stage A approves a release artifact. Keep the
same shell session for Stages C–M so `$WORK`, `$BIN`, and `$PKG` remain bound to
the artifact and temporary directory inspected in these steps.

```bash
WORK="$(mktemp -d "${TMPDIR:-/tmp}/xynoos-acceptance.XXXXXX")"
mkdir -m 0700 "$WORK/root" "$WORK/state"
dpkg-deb --extract "$PKG" "$WORK/root"
BIN="$WORK/root/usr/bin/xynoos"
"$BIN" --version --json
dpkg-deb --contents "$PKG"
```

**Expected:** extracted version matches Stage A. The current package layout has
`/usr/bin/xynoos` and documentation only; no daemon binary, service unit, or
package hooks. Nothing is installed. **Expected state change:** files are created
only under the user-owned temporary directory. **Stop/recovery:** stop on any
unexpected package path or version mismatch; preserve output before removing
only this owner-created directory.

### Stage D: Rootless diagnosis and setup plan

**Privilege:** none. Use the temporary state directory from Stage C.

```bash
"$BIN" doctor --json --state-dir "$WORK/state"
"$BIN" tuning audit --json --state-dir "$WORK/state"
"$BIN" setup --plan --json --state-dir "$WORK/state"
"$BIN" runtime status --json --state-dir "$WORK/state"
```

**Expected:** read-only diagnostics and a plan that preserves existing tuning.
Runtime status should report no exact target binding and revoked/no authorization.
**Expected state change:** only owner-created files under `$WORK`. **Stop/recovery:**
stop if the plan proposes a THP or ZRAM change without workload evidence, claims
authorization without an exact target grant, or writes outside `$WORK`.

### Stage E: Plan review

**Privilege:** none. Compare Stage D output with Stage B. No apply command is run.

**Expected:** every proposal has a clear reason and avoids overwriting
administrator-owned configuration. **Stop/recovery:** defer any conflicting or
unclear action; do not proceed to installation on the assumption that a healthy
host must be changed.

### Stage F: Signed APT installation

**Privilege:** OWNER_GATED; requires a separate owner decision and a public,
signature-verified version selected in Stage A. Preview.4 is not currently
available. Do not install the unsigned Preview.4 CI artifact.

```bash
sudo apt update
apt-cache policy xynoos-hypercore
APPROVED_VERSION='<exact-version-from-Stage-A>'
sudo apt install "xynoos-hypercore=${APPROVED_VERSION}"
```

Run interactively; do not add `-y`. **Expected:** APT selects the exact approved
version from the verified source and dpkg owns the package files. The current
package has no service activation or global tuning side effects. **Stop/recovery:**
cancel if APT proposes another version, unexpected packages/removals, or a
foreign-file conflict. Do not force-overwrite; use only the normal package
manager after separate approval for a rollback.

### Stage G: Installation side-effect readback

**Privilege:** none for these checks. Compare against Stage B.

```bash
dpkg-query -W -f='${Package} ${Version} ${Architecture}\n' xynoos-hypercore
dpkg-query -S /usr/bin/xynoos
dpkg-query -L xynoos-hypercore
```

**Expected:** exact approved package version and ownership. There must be no
systemd/SysV service unit, sysctl file, or package hook. **Expected state change:**
package files only. **Stop/recovery:** any unit, automatic service activation,
kernel/tuning change, or unowned file blocks further stages. Preserve readback and
request owner review before package-manager rollback.

### Stage H: Bounded ObserveOnly runtime

**Privilege:** none. Use the extracted `BIN` or the package-owned `/usr/bin/xynoos`.

```bash
"$BIN" daemon --mode observe-only --interval-ms 1000 --max-cycles 5 --no-pid-file --json
```

**Expected:** at most five foreground telemetry cycles; no persistent service,
authorization, kernel write, or global state change. `last_recommendation` is not
an applied intervention. **Stop/recovery:** stop on a write attempt, crash,
unbounded run, unexplained file outside `$WORK`, or host instability. Save output
and terminate only the foreground process.

### Stage I: Bounded Advisory runtime

**Privilege:** none.

```bash
"$BIN" daemon --mode advisory --interval-ms 1000 --max-cycles 5 --no-pid-file --json
```

**Expected:** bounded recommendations and telemetry limitations; no kernel writes
or persistent service. **Stop/recovery:** same as Stage H. A recommendation does
not prove that a kernel change was authorized, applied, effective, or restored.

### Stage J: Authorized adaptive runtime

**Status: BLOCKED / DO NOT RUN on the physical reference host.** The CLI exposes
an experimental `continuous-adaptive` mode backed by exact-target grants and
durable lease state, but adaptive effectiveness and normal recovery have not yet
passed the full hosted qualification gate. Do not run `transactional` or
`continuous-adaptive`, create an authorization JSON file by hand, or write cgroup
controls directly on the N5000. The grant command is itself an explicit
authorization action and is not included in this runbook's approved physical
stages. Reopen this stage only after Issue #141 records hosted production-daemon
mutation/readback/restoration and crash-recovery evidence, safe closed-loop
workload evaluation, and an owner-reviewed staged physical procedure.

### Stage K: Normal workload observation

**Privilege:** none. Use ordinary daily workloads only; do not add a benchmark,
compiler run, stress task, or synthetic browser load.

```bash
"$BIN" runtime status --json --state-dir "$WORK/state"
```

**Expected:** passive status only. **Expected state change:** none. **Stop/recovery:**
stop on system-state change, application failure, or unexplained daemon state;
preserve the output. This stage cannot establish a performance benefit.

### Stage L: Runtime authorization revocation

**Current status: NOT APPLICABLE.** Stage J is blocked and this plan created no
grant. Do not run `sudo xynoos runtime disable` merely to create an empty record.

**Command if a future, separately approved grant exists:**

```bash
"$BIN" runtime disable --json --state-dir "$WORK/state"
```

Run as the same owner that created the grant; do not elevate unless a reviewed
implementation explicitly requires it. **Expected:** authorization is persisted
as revoked and new interventions are refused. If a durable intervention record
exists, proceed only to Stage M; do not delete it. **Stop/recovery:** any persistence
error or active intervention blocks further work.

### Stage M: Daemon stop and recovery assessment

**Current status: NOT APPLICABLE.** No service unit is packaged and this plan did
not start a persistent daemon. A bounded foreground run ends by itself; use
Ctrl-C only if that foreground command does not stop as expected.

**Command only if a supported recovery journal is reported and the exact target
has been independently verified:**

```bash
"$BIN" runtime recover --json --state-dir "$WORK/state"
```

**Expected:** recovery reports a verified restored/already-restored/no-journal
state. **Stop/recovery:** on identity mismatch, conflict, missing target, or any
non-success result, preserve the journal and logs. Do not force rollback, delete
the record, or assume multi-file/kernel operations were atomic.

### Stage N: Final baseline comparison

**Privilege:** none. Repeat every Stage B command and compare with its captured
output.

**Expected:** no unexplained changes to ZRAM, swap, sysctl, THP, EarlyOOM, CPU,
GPU, storage, package ownership, or service state. **Stop/recovery:** record all
differences; do not automatically “correct” them. Obtain owner review before any
change.

### Stage O: Optional reboot-persistence check

**Status: OWNER_GATED; not part of this qualification.** Do not reboot to recover
from a failed stage. A separately approved maintenance window is required after
all preceding applicable stages pass. No reboot command is authorized here.
After an owner-approved reboot, repeat Stages B, G, and N before considering any
runtime operation.

## Evidence record

Record the exact source commit, PR and current-head CI run, release URL, package
version and SHA256, APT fingerprint/signature result, host baseline timestamp,
stage outputs, operator, owner approvals, state changes, stop events, and final
classification (`PASS`, `FAIL`, `BLOCKED`, `OWNER_GATED`, `NOT RUN`, or
`INCONCLUSIVE`). This plan and the rootless CI checks are not physical acceptance
evidence. The physical acceptance issue remains [#42](https://github.com/samuelindra123/xynoos-hypercore/issues/42).
