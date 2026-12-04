# XYNOOS HyperCore — Physical Acceptance Plan

Target: Intel Pentium Silver N5000 / Intel UHD Graphics 605, Debian-family host.

Status: **OWNER_GATED / NOT RUN.** This plan does not authorize installation, service activation, runtime mutation, stress testing, or reboot. The current CI candidate package path and SHA-256 must be filled from the exact integrated source build before Stage A. The current public Debian package is Preview.3; Preview.4 is not publicly published.

## Current implementation gate

Stages A–I and K–O can be run only under their listed conditions. Stage J is **BLOCKED**: the packaged service runs as root, has no cgroup target, and defaults to a nonmutating mode; `WorkloadCgroup::open` refuses root; guided setup does not issue an exact-target grant; and the CLI has no supported exact-target runtime grant command. Do not improvise an authorization file or try a transactional command to bypass this gate. Track resolution in [issue #141](https://github.com/samuelindra123/xynoos-hypercore/issues/141).

The benchmark lab is remote-only. On the physical host, use normal daily workloads without adding memory pressure, CPU stress, compiler runs, synthetic browser load, or other benchmark load.

## Shared stop and recovery rules

- Preserve existing administrator-managed ZRAM, swap, sysctl, THP, EarlyOOM, CPU governor, GPU, and storage settings.
- Stop on an artifact hash/provenance mismatch, unexplained package ownership conflict, service activation, unexpected system-state change, daemon crash, or unknown recovery record.
- Do not use `swapoff`, force rollback, `purge`, or manual writes to `/sys`, `/proc/sys`, or cgroup control files as recovery.
- For an unexpected service state, stop the evaluation and use the existing distribution service manager only after the owner approves the specific action. Preserve logs and recovery state for diagnosis.
- Stages requiring root are individually owner-gated. This program did not execute them.

## Staged procedure

### A. Candidate artifact identity

**Command (no privilege):**

```bash
PKG="/path/to/verified-ci-artifact/xynoos-hypercore_0.1.0~preview.4-1_amd64.deb"
SOURCE_SHA="<approved-main-source-sha>"
VERSION="0.1.0~preview.4-1"
cd "$(dirname "$PKG")"
sha256sum -c SHA256SUMS
gh attestation verify "$PKG" \
  --repo samuelindra123/xynoos-hypercore \
  --signer-workflow samuelindra123/xynoos-hypercore/.github/workflows/apt-publish.yml \
  --source-digest "$SOURCE_SHA"
dpkg-deb --field "$PKG" Package Version Architecture
test "$(dpkg-deb --field "$PKG" Version)" = "$VERSION"
dpkg-deb --contents "$PKG"
```

**Expected:** all `SHA256SUMS` entries verify; the package attestation is from the approved repository/workflow/source commit; package/version/architecture match the approved source commit and `0.1.0~preview.4-1`; contents match the reviewed package manifest. Unattested CI artifacts are review material only and are not eligible for Stage F.

**Stop/recovery:** any mismatch means do not extract or install. Keep the file and logs unchanged, and report the manifest, source SHA, package SHA, and CI run.

### B. Current host baseline

**Command (no privilege):**

```bash
date -Is
cat /etc/os-release
uname -a
lscpu
free -b
cat /proc/swaps
zramctl --output-all 2>/dev/null || true
cat /proc/sys/vm/swappiness /proc/sys/vm/page-cluster
cat /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null || true
cat /sys/kernel/mm/transparent_hugepage/defrag 2>/dev/null || true
for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do printf '%s: ' "$f"; cat "$f"; done
for f in /sys/block/*/queue/scheduler; do printf '%s: ' "$f"; cat "$f"; done
systemctl is-active earlyoom 2>/dev/null || service earlyoom status 2>/dev/null || true
df -h /
```

**Expected:** a timestamped read-only snapshot of OS, kernel, CPU/GPU driver, memory, swap/ZRAM, tuning, service manager, and storage. Keep at least 8 GiB free.

**Stop/recovery:** if the host identity or available storage is unsuitable, stop. No host state should change.

### C. Rootless extraction and binary check

**Command (no privilege):**

```bash
WORK="$(mktemp -d "${TMPDIR:-/tmp}/xynoos-acceptance.XXXXXX")"
mkdir -m 0700 "$WORK/root" "$WORK/state"
dpkg-deb --extract "$PKG" "$WORK/root"
"$WORK/root/usr/bin/xynoos" --version
```

**Expected:** extraction succeeds under the user-owned temporary directory and the version matches Stage A. No installed files, services, or kernel settings change.

**Stop/recovery:** if paths or version differ from the manifest, stop and preserve the extracted tree for review; otherwise remove only this owner-created temporary directory after evidence is saved.

### D. Read-only diagnosis and setup plan

**Command (no privilege):**

```bash
BIN="$WORK/root/usr/bin/xynoos"
"$BIN" doctor --json --state-dir "$WORK/state"
"$BIN" setup --plan --json --state-dir "$WORK/state"
"$BIN" runtime status --json --state-dir "$WORK/state"
```

**Expected:** valid diagnostics and a plan that distinguishes preserved administrator settings from proposed actions. Runtime status reports no exact target binding and no authorized kernel mutation unless an independently reviewed grant flow has since been implemented.

**Stop/recovery:** any write, unbounded command, unexplained error, or claim that a target is authorized without an exact grant means stop. These commands should leave only the user-created `$WORK` directory.

### E. Plan review

**Action/command (no privilege):** review Stage D JSON beside Stage B. No apply command is run.

**Expected:** every preservation decision is understandable; no existing beneficial tuning is replaced without evidence and separate authorization.

**Stop/recovery:** if a proposed action conflicts with current administrator configuration or is unclear, mark it deferred and stop before Stage F.

### F. Package installation

**Command (OWNER_GATED; root required):**

```bash
sudo apt install "$PKG"
```

Run interactively so APT's proposed package and file changes can be reviewed. Do not add `-y`.

**Expected:** the exact approved package is installed through dpkg/APT authority. Package scripts do not activate a service or modify global kernel, swap, ZRAM, CPU, GPU, THP, or storage settings.

**Stop/recovery:** cancel before confirming if APT proposes an unexpected package/removal or if any foreign-file ownership conflict appears. Do not force-overwrite. Record output; use the distribution package manager for any separately approved rollback.

### G. Installation side-effect readback

**Command (no privilege for readback):**

```bash
dpkg-query -W -f='${Package} ${Version} ${Architecture}\n' xynoos-hypercore
command -v xynoos
systemctl is-active xynoos-hypercore 2>/dev/null || service xynoos-hypercore status 2>/dev/null || true
systemctl is-enabled xynoos-hypercore 2>/dev/null || true
```

Repeat the Stage B state snapshot and compare it with the captured baseline.

**Expected:** package metadata matches Stage A; installed paths are owned by the package; the service is inactive and disabled; administrator-managed tuning is unchanged.

**Stop/recovery:** any service start/enable or system-state drift blocks further stages. Preserve the diff and obtain owner direction before a package-manager rollback.

### H. ObserveOnly runtime

**Command (no privilege; bounded):**

```bash
xynoos daemon --mode observe-only --interval-ms 1000 --max-cycles 5 --no-pid-file --json
```

**Expected:** five bounded telemetry cycles, no kernel writes, no persistent service, no global state change.

**Stop/recovery:** stop on mutation attempt, crash, unexplained file creation outside the temporary state directory, or host instability. Save output and terminate only the foreground process.

### I. Advisory runtime

**Command (no privilege; bounded):**

```bash
xynoos daemon --mode advisory --interval-ms 1000 --max-cycles 5 --no-pid-file --json
```

**Expected:** bounded recommendations with explicit telemetry limitations; no kernel writes or service changes.

**Stop/recovery:** same as Stage H. Advisory recommendations are not evidence that an intervention was applied or effective.

### J. Authorized adaptive runtime

**Status: BLOCKED / DO NOT RUN.** There is currently no supported exact-target grant command or packaged-service delegation path. Do not run a handcrafted authorization contract, `transactional` mode, or direct cgroup writes. Revisit only after #141 records the reviewed delegation design, exact target flow, isolated CI mutation/readback/restoration evidence, and updated CLI instructions.

### K. Normal workload observation

**Command (no privilege):**

```bash
xynoos runtime status --json
```

Use the host only for its ordinary daily workload. Do not add benchmark or stress tasks. Record workload description, time window, resource state, and any application failure.

**Expected:** passive observation only. No universal performance claim follows from this stage.

**Stop/recovery:** stop the observation if it changes system state, affects normal work, or reports an unexplained failure; preserve logs.

### L. Runtime authorization revocation

**Command (OWNER_GATED; may require root for installed state):**

```bash
sudo xynoos runtime disable
```

**Expected:** authorization is persisted as revoked and the daemon declines new interventions. If no runtime grant exists, this records disabled state; it does not prove rollback.

**Stop/recovery:** if persistence fails or a durable intervention record is reported, do not delete it or force restoration. Proceed only to the safe recovery assessment in Stage M and retain all evidence.

### M. Service stop and safe recovery

**Command (OWNER_GATED; choose the detected init system):**

```bash
sudo systemctl stop xynoos-hypercore
# or, on SysVinit:
sudo service xynoos-hypercore stop
sudo xynoos runtime recover
```

Run recovery only when a durable record exists and the installed version supports the recorded schema. Recovery must verify target identity and current values before restoring.

**Expected:** service is stopped. Recovery reports `Restored`, `AlreadyRestored`, or `NoJournal` only when supported by readback; unresolved/conflicting records remain preserved.

**Stop/recovery:** on conflict, stale target, missing cgroup, or any non-success recovery outcome, stop. Do not force rollback or remove the ledger; escalate with the complete report.

### N. Final baseline comparison

**Command (no privilege):** repeat every command from Stage B and compare the result with its original output.

**Expected:** no unexplained changes to ZRAM, swap, sysctl, THP, EarlyOOM, CPU governor, GPU, storage scheduler, ownership, or service state.

**Stop/recovery:** record every difference. Do not automatically “correct” it; preserve evidence and obtain owner review.

### O. Optional reboot-persistence check

**Status: OWNER_GATED; not part of this program.** Only after Stages A–N pass and the owner separately approves a maintenance window may the owner reboot:

```bash
sudo reboot
```

After reboot, repeat Stages B, G, and N before starting any service. Stop if package/service state or administrator tuning differs unexpectedly. Do not use reboot to clear unresolved recovery state.

## Evidence record

Record the exact main commit, PR and CI run, package filename/version/SHA-256, archive signature status, host baseline timestamp, stage-by-stage output paths, operator, stop events, and final verdict (`PASS`, `FAIL`, `BLOCKED`, `OWNER_GATED`, `NOT RUN`, or `INCONCLUSIVE`). This plan itself is not physical acceptance evidence.
