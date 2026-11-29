# XYNOOS HyperCore — Physical Hardware Acceptance & Deployment Runbook

## Target Hardware & Environment Profile
- **Processor**: Intel Pentium Silver N5000 (4 cores, 4 threads, Gemini Lake, 1.10 GHz base up to 2.70 GHz burst)
- **Graphics**: Intel UHD Graphics 605 (Gen9 LP, i915 driver)
- **Memory**: ~3.7 GiB usable physical DDR4 RAM
- **Storage**: Internal eMMC storage (~57 GB, `mmcblk0`)
- **Distribution**: Debian 13 (Trixie) / MX Linux 23+ (sysvinit & systemd compatible)
- **Kernel Baseline**: Linux 6.12+ (unified cgroup v2, PSI controllers enabled)
- **Status of Issue #42**: **OPEN** — Tracking physical hardware acceptance and deployment verification.

## Protected Pre-existing Administrator Tuning
HyperCore is designed to **respect, preserve, and coexist** with beneficial pre-existing administrator tuning.
The following physical baseline settings must **never** be degraded, overwritten, or disrupted:
1. **ZRAM Swap**: `/dev/zram0` (~3.7 GiB), LZ4 compression, swap priority 100.
2. **Disk Swap**: `/swap/swap` (~4 GiB partition/file), swap priority -2.
3. **VM Swappiness**: `vm.swappiness = 100` (optimal for ZRAM-first paging).
4. **VM Page-Cluster**: `vm.page-cluster = 0` (single-page I/O for ZRAM, avoiding disk swap amplification).
5. **OOM Protection**: EarlyOOM daemon active in background.
6. **CPU Frequency Governor**: `schedutil` (kernel-driven energy-aware scheduling).
7. **Storage Scheduler**: `mq-deadline` (latency-bounded for eMMC flash storage).
8. **Transparent Huge Pages (THP)**: Workload-dependent; preserve system default unless empirical evidence justifies change.

---

## Command Reference & Syntax Clarifications
Prior historical documentation referenced commands that have been reconciled with actual binary CLI implementation:
- **`xynoos daemon --mode observe-only`**: Valid. Runs passive background monitoring without kernel mutations.
- **`xynoos daemon --mode advisory`**: Valid. Computes recommendations and logs advice; no kernel writes.
- **`xynoos daemon --mode transactional`** (or `--mode continuous-adaptive`): Valid. Executes bounded, leased cgroup v2 memory/CPU adjustments governed by an authorization contract.
- **`xynoos daemon --auth-file <PATH>`**: Valid. Specifies custom runtime authorization contract.
- **`xynoos runtime recover`**: Valid. Reconciles orphaned leases or recovers from ungraceful crashes.
- **`xynoos setup --rollback`**: Valid. Reverts persistent configuration mutations applied by `xynoos setup --apply`.
- **Package Rollback**: For Debian packages, package rollback is handled via native APT authority (`apt install --allow-downgrades xynoos-hypercore=<VERSION>`). Standalone builds use `xynoos rollback`. Force flags (`--force`) are not default procedures and must not be used without diagnostic triage.

---

## Staged Physical Hardware Acceptance Runbook (Stages A – N)

> [!IMPORTANT]
> **Owner-Controlled Execution Gate**: AI agents are strictly prohibited from executing any privileged commands on the physical workstation. All privileged stages below must be executed solely by the hardware owner after manual review.

### Stage A: Exact Artifact Identity Verification
- **Purpose**: Verify release candidate binary integrity before touching the physical system.
- **Exact Command**:
  ```bash
  sha256sum -c SHA256SUMS
  gh attestation verify xynoos-hypercore_0.1.0~preview.4-1_amd64.deb --repo samuelindra123/xynoos-hypercore
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: SHA-256 matches exact build; GitHub Actions Sigstore attestation validates commit SHA.
- **Expected State Change**: None.
- **Stop Condition**: Digest mismatch, missing attestation, or unreviewed source SHA.
- **Recovery Procedure**: Delete corrupted artifact; re-download from verified GitHub release.

### Stage B: Read-Only Physical Baseline Inventory
- **Purpose**: Record pre-installation hardware, memory, swap, and kernel baseline state.
- **Exact Command**:
  ```bash
  date -u && uname -a
  cat /proc/swaps
  cat /proc/sys/vm/swappiness
  cat /proc/sys/vm/page-cluster
  cat /sys/block/zram0/comp_algorithm 2>/dev/null || true
  cat /sys/kernel/mm/transparent_hugepage/enabled
  cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
  cat /sys/block/mmcblk0/queue/scheduler 2>/dev/null || true
  pgrep -l earlyoom || echo "earlyoom not running"
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Readout matches documented N5000 baseline.
- **Expected State Change**: None.
- **Stop Condition**: Critical monitoring signal unreadable or hardware degraded.
- **Recovery Procedure**: N/A (read-only stage).

### Stage C: Isolated Package Extraction
- **Purpose**: Inspect package contents, control scripts, and file layout without installing.
- **Exact Command**:
  ```bash
  dpkg-deb --info xynoos-hypercore_0.1.0~preview.4-1_amd64.deb
  dpkg-deb --contents xynoos-hypercore_0.1.0~preview.4-1_amd64.deb
  mkdir -p /tmp/xynoos-deb-inspect && dpkg-deb -x xynoos-hypercore_0.1.0~preview.4-1_amd64.deb /tmp/xynoos-deb-inspect
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Binaries `/usr/bin/xynoos` and `/usr/bin/xynoosd` present; no dangerous pre/post-inst mutators.
- **Expected State Change**: Temporary extracted files in `/tmp/xynoos-deb-inspect`.
- **Stop Condition**: Foreign files or suspicious scripts detected in payload.
- **Recovery Procedure**: `rm -rf /tmp/xynoos-deb-inspect`.

### Stage D: Rootless CLI and Doctor Execution
- **Purpose**: Verify user-space diagnostics, hardware discovery, and platform contract without privileges.
- **Exact Command**:
  ```bash
  /tmp/xynoos-deb-inspect/usr/bin/xynoos --version --json
  /tmp/xynoos-deb-inspect/usr/bin/xynoos doctor --json
  /tmp/xynoos-deb-inspect/usr/bin/xynoos resources --json
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Version reports `0.1.0-preview.4`; `physical_kernel_mutation: false`; valid schema v1.
- **Expected State Change**: None.
- **Stop Condition**: Panic, crash, attempted write to `/sys` or `/etc`.
- **Recovery Procedure**: N/A; binary is read-only.

### Stage E: Read-Only Setup Plan Generation
- **Purpose**: Generate capability-aware optimization plan and check for tuning conflicts.
- **Exact Command**:
  ```bash
  /tmp/xynoos-deb-inspect/usr/bin/xynoos tuning audit --json
  /tmp/xynoos-deb-inspect/usr/bin/xynoos setup --plan --json
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Detects existing ZRAM and EarlyOOM; plan marks conflicting actions as skipped or unmanaged.
- **Expected State Change**: None.
- **Stop Condition**: Plan proposes overwriting existing administrator ZRAM or EarlyOOM configuration.
- **Recovery Procedure**: Do not proceed to Stage F; review policy planner rules.

### Stage F: Owner Review of Proposed Configuration Actions
- **Purpose**: Manual verification of setup plan against system stability criteria.
- **Exact Command**: Owner manually reviews output of Stage E.
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Plan respects conservative headroom; zero disruptive actions.
- **Expected State Change**: None.
- **Stop Condition**: Owner withholds authorization.
- **Recovery Procedure**: Abort deployment; file issue detailing conflict.

### Stage G: Owner-Approved Package Installation
- **Purpose**: Install `.deb` package via dpkg/apt under owner supervision.
- **Exact Command**:
  ```bash
  sudo apt install ./xynoos-hypercore_0.1.0~preview.4-1_amd64.deb
  dpkg -V xynoos-hypercore
  ```
- **Required Privilege**: Superuser (`sudo` — owner executed).
- **Expected Result**: Clean installation in `/usr/bin/xynoos`; no services started automatically.
- **Expected State Change**: Package registered in dpkg database; binaries in `/usr/bin`.
- **Stop Condition**: dpkg verification error or dependency conflict.
- **Recovery Procedure**: `sudo apt remove --purge xynoos-hypercore`.

### Stage H: ObserveOnly Runtime Validation
- **Purpose**: Run continuous daemon in passive observation mode to verify zero mutation.
- **Exact Command**:
  ```bash
  xynoos daemon --mode observe-only --interval-ms 1000 --max-cycles 10 --human
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Completes 10 cycles; RSS < 5 MiB; zero interventions; zero kernel changes.
- **Expected State Change**: None.
- **Stop Condition**: Daemon attempts writes or consumes > 15 MiB RSS.
- **Recovery Procedure**: `kill -9 <PID>`.

### Stage I: Advisory Runtime Validation
- **Purpose**: Run continuous daemon in advisory mode to evaluate telemetry intelligence.
- **Exact Command**:
  ```bash
  xynoos daemon --mode advisory --interval-ms 1000 --max-cycles 10 --human
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: Emits tuning recommendations based on real PSI/memory; applies zero mutations.
- **Expected State Change**: None.
- **Stop Condition**: Any unauthorized kernel modification detected.
- **Recovery Procedure**: N/A; advisory mode is read-only.

### Stage J: Separately Authorized Bounded Adaptive Runtime
- **Purpose**: Run continuous adaptive daemon inside an explicitly authorized disposable test cgroup.
- **Exact Command**:
  ```bash
  # Create disposable test cgroup owned by $USER
  sudo mkdir -p /sys/fs/cgroup/xynoos-test
  sudo chown $USER:$USER /sys/fs/cgroup/xynoos-test
  chmod 0755 /sys/fs/cgroup/xynoos-test

  # Run daemon targeting disposable cgroup
  xynoos daemon --mode transactional --interval-ms 500 --max-cycles 20 --cgroup-target /sys/fs/cgroup/xynoos-test --human
  ```
- **Required Privilege**: Unprivileged user (`$USER`) targeting user-owned test cgroup.
- **Expected Result**: Daemon evaluates pressure; exercises licensed adjustments; releases leases on cycle completion.
- **Expected State Change**: Leased adjustments only inside `/sys/fs/cgroup/xynoos-test`; reverted on exit.
- **Stop Condition**: Target cgroup corrupted or daemon fails to restore original baseline.
- **Recovery Procedure**: `xynoos runtime recover` or `sudo rmdir /sys/fs/cgroup/xynoos-test`.

### Stage K: Revocation and Service Stop
- **Purpose**: Test emergency revocation contract and ensure immediate cease of interventions.
- **Exact Command**:
  ```bash
  xynoos runtime disable --json
  xynoos runtime status --json
  ```
- **Required Privilege**: Unprivileged user (`$USER`) or `sudo` if `/var/lib/xynoos` is protected.
- **Expected Result**: Status reports `REVOKED (emergency disabled)`; daemon refuses all actions.
- **Expected State Change**: Authorization contract marked revoked in `/var/lib/xynoos/authorization.json`.
- **Stop Condition**: Daemon continues intervening despite revocation.
- **Recovery Procedure**: Terminate daemon; delete `/var/lib/xynoos/authorization.json`.

### Stage L: Safe Rollback Verification
- **Purpose**: Exercise safe configuration rollback and crash recovery reconciliation.
- **Exact Command**:
  ```bash
  xynoos runtime recover --json
  xynoos setup --rollback --json
  ```
- **Required Privilege**: Superuser (`sudo` if system configs were touched) or rootless if unprivileged.
- **Expected Result**: Returns `Outcome: Restored` or confirms zero pending leases; restores initial values.
- **Expected State Change**: Restores configuration parameters to original baseline recorded in ledger.
- **Stop Condition**: Ledger tampering detected or restoration fails.
- **Recovery Procedure**: Manually verify and restore files listed in ownership ledger.

### Stage M: Final Configuration Comparison
- **Purpose**: Verify that physical system state is 100% identical to Stage B baseline.
- **Exact Command**:
  ```bash
  cat /proc/swaps
  cat /proc/sys/vm/swappiness
  cat /proc/sys/vm/page-cluster
  cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
  pgrep -l earlyoom
  ```
- **Required Privilege**: Unprivileged user (`$USER`).
- **Expected Result**: All parameters match Stage B inventory byte-for-byte; EarlyOOM active; ZRAM intact.
- **Expected State Change**: None.
- **Stop Condition**: Any divergence from Stage B baseline.
- **Recovery Procedure**: Re-apply administrator baseline settings from Stage B.

### Stage N: Optional Separately Approved Reboot Persistence
- **Purpose**: Only after Stages A–M pass and owner explicitly desires reboot testing.
- **Exact Command**:
  ```bash
  sudo reboot
  ```
- **Required Privilege**: Superuser (`sudo`).
- **Expected Result**: Clean boot; no orphaned leases; EarlyOOM and ZRAM restore as configured by admin.
- **Expected State Change**: System restarted.
- **Stop Condition**: Boot delay or service startup hang.
- **Recovery Procedure**: Boot with standard kernel parameters; inspect systemd journal.
