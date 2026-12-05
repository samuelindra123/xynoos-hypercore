#![cfg(target_os = "linux")]
//! Production-dispatch mutation check. Run only in the hosted delegated-cgroup job.

use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use xynoos_aura::{AuraDaemon, DaemonConfig, DaemonMode};
use xynoos_linux_control::{
    config::{AuthorizationScope, RuntimeAuthorizationContract, RuntimeCgroupIdentity},
    journal::{DurableInterventionLedger, LeasePhase, TransactionJournal},
    transaction::{Backend, WorkloadCgroup},
};
use xynoos_pressureiq::{
    cgroup_pressure::CgroupIdentity, intelligence::Diagnosis,
    multi_resource::MultiResourceDiagnosis,
};

fn epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock after UNIX epoch")
        .as_millis() as u64
}

#[test]
#[ignore = "requires an isolated delegated cgroup v2 parent and explicit hosted-CI opt-in"]
fn production_daemon_dispatch_applies_verifies_and_releases_exact_target_lease() {
    assert_eq!(
        std::env::var("XYNOOS_KERNEL_TEST").as_deref(),
        Ok("1"),
        "explicit hosted-CI opt-in required"
    );
    let parent = PathBuf::from(
        std::env::var("XYNOOS_CGROUP_PARENT")
            .expect("XYNOOS_CGROUP_PARENT must identify a delegated disposable parent"),
    );
    assert_ne!(
        xynoos_linux_control::current_euid(),
        0,
        "root cgroup mutation is refused"
    );

    let target_path = parent.join(format!("xynoos-adaptive-daemon-{}", std::process::id()));
    let state_dir = std::env::temp_dir().join(format!(
        "xynoos-adaptive-daemon-{}-{}",
        std::process::id(),
        epoch_ms()
    ));
    let journal_path = state_dir.join("transaction.json");
    let ledger_path = state_dir.join("active-interventions.json");
    let auth_path = state_dir.join("authorization.json");
    let mut backend: Option<WorkloadCgroup> = None;
    let mut child: Option<Child> = None;
    let mut daemon: Option<AuraDaemon> = None;

    let result = (|| -> Result<(), String> {
        fs::create_dir(&target_path).map_err(|error| error.to_string())?;
        fs::create_dir(&state_dir).map_err(|error| error.to_string())?;
        backend = Some(
            WorkloadCgroup::open(&target_path, true)
                .map_err(|error| format!("open delegated target: {error}"))?,
        );
        let backend = backend.as_mut().expect("backend created");
        let original_low = backend
            .read_low()
            .map_err(|error| format!("read original memory.low: {error}"))?;
        let identity = backend
            .identity()
            .map_err(|error| format!("read delegated target identity: {error}"))?;
        let relative_target = target_path
            .strip_prefix(Path::new("/sys/fs/cgroup"))
            .map_err(|_| "target escaped cgroup mount".to_string())?
            .to_str()
            .ok_or_else(|| "target path is not UTF-8".to_string())?;
        let target_identity =
            RuntimeCgroupIdentity::new(relative_target, identity.device, identity.inode)
                .map_err(str::to_string)?;

        // Put a real resident workload in the disposable target. It is not treated as
        // pressure evidence; this gives the production policy a live working set to bind to.
        child = Some(
            Command::new("python3")
            .arg("-c")
            .arg("import sys,time; sys.stdin.readline(); data=bytearray(16*1024*1024); [data.__setitem__(i,1) for i in range(0,len(data),4096)]; time.sleep(60)")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|error| format!("start cgroup workload: {error}"))?,
        );
        let worker = child.as_mut().expect("worker spawned");
        fs::write(target_path.join("cgroup.procs"), worker.id().to_string())
            .map_err(|error| format!("join worker to delegated cgroup: {error}"))?;
        worker
            .stdin
            .take()
            .ok_or_else(|| "worker stdin unavailable".to_string())?
            .write_all(b"\n")
            .map_err(|error| format!("release worker: {error}"))?;
        let mut current = 0;
        for _ in 0..50 {
            current = backend
                .read_current_bytes()
                .map_err(|error| format!("read target memory.current: {error}"))?;
            if current > 0 {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        if current == 0 {
            return Err("resident cgroup workload did not become visible".into());
        }

        let now = epoch_ms();
        let mut authorization = RuntimeAuthorizationContract::new(
            "hosted-disposable-cgroup-test",
            "test-plan-exact-target",
            now,
            300_000,
        );
        authorization.allowed_scopes = vec![AuthorizationScope::MemoryOptimization];
        authorization.allowed_controls = vec!["memory.low".into()];
        authorization.max_intervention_duration_secs = 120;
        authorization.max_interventions_per_minute = 1;
        authorization = authorization
            .with_exact_target_identity(target_identity)
            .map_err(str::to_string)?;
        authorization
            .save_to(&auth_path, now)
            .map_err(|error| format!("persist test authorization: {error}"))?;

        daemon = Some(
            AuraDaemon::new(DaemonConfig {
                mode: DaemonMode::ContinuousAdaptive,
                cgroup_target: Some(target_path.clone()),
                auth_file: Some(auth_path.clone()),
                journal_file: Some(journal_path.clone()),
                active_interventions_file: Some(ledger_path.clone()),
                pid_file: None,
                ..Default::default()
            })
            .map_err(|error| format!("construct daemon: {error}"))?,
        );

        let diagnosis = Diagnosis {
            classes: vec!["elevated_pressure".into()],
            evidence: vec!["test-only deterministic policy input".into()],
            limitations: vec!["not a pressure or effectiveness measurement".into()],
            available_pct: Some(20.0),
            rates_per_second: Default::default(),
            disk_bytes_per_second: Default::default(),
            zram_ratios: Default::default(),
            interval_seconds: Some(1.0),
            reliable: true,
        };
        let multi = MultiResourceDiagnosis {
            memory_diagnosis: diagnosis,
            cgroup_identity: Some(CgroupIdentity {
                path: target_path.clone(),
                device: identity.device,
                inode: identity.inode,
            }),
            cpu_psi_some_10: Some(0.0),
            cpu_psi_full_10: Some(0.0),
            cpu_utilization_pct: Some(0.0),
            io_psi_some_10: Some(0.0),
            io_psi_full_10: Some(0.0),
            mem_available_bytes: Some(2 * 1024 * 1024 * 1024),
            mem_total_bytes: Some(4 * 1024 * 1024 * 1024),
            cgroup_memory_current_bytes: Some(current),
            cgroup_swap_current_bytes: Some(0),
            cgroup_swap_limit_bytes: None,
            cgroup_memory_events_delta: Some(Default::default()),
            cpu_pressure_reliable: true,
            io_pressure_reliable: true,
            memory_pressure_reliable: true,
            telemetry_age_ms: 0,
            limitations: vec!["test-only deterministic policy input".into()],
        };
        let system = xynoos_pressureiq::system::collect_system();
        daemon
            .as_mut()
            .expect("daemon created")
            .step_multi_resource(&multi, Some(&system), Some(&mut *backend))
            .map_err(|error| format!("production daemon dispatch: {error}"))?;

        let applied = backend
            .read_low()
            .map_err(|error| format!("read applied memory.low: {error}"))?;
        if applied == original_low {
            return Err("production daemon did not apply an authorized cgroup intervention".into());
        }
        if !journal_path.exists() {
            return Err("durable transaction journal missing after verified apply".into());
        }
        let journal = TransactionJournal::load(&journal_path)
            .map_err(|error| error.to_string())?
            .ok_or_else(|| "durable transaction journal missing".to_string())?;
        if journal.status != LeasePhase::Applied || journal.requested_value != applied {
            return Err("journal readback does not match the applied kernel value".into());
        }
        let ledger = DurableInterventionLedger::load(&ledger_path)
            .map_err(|error| error.to_string())?
            .ok_or_else(|| "durable intervention ledger missing".to_string())?;
        if ledger.records.len() != 1 || ledger.records[0].applied_value != applied {
            return Err("durable ledger readback does not match the applied kernel value".into());
        }

        let released = daemon
            .as_mut()
            .expect("daemon created")
            .release_active_interventions_with_backend(backend)
            .map_err(|error| format!("production daemon release: {error}"))?;
        let restored = backend
            .read_low()
            .map_err(|error| format!("read restored memory.low: {error}"))?;
        if released != 1 || restored != original_low {
            return Err(format!(
                "release readback mismatch: count={released}, original={original_low}, restored={restored}"
            ));
        }
        if journal_path.exists() || ledger_path.exists() {
            return Err("durable state remained after verified normal release".into());
        }
        println!(
            "PRODUCTION_LEASE_PASS target={} cgroup_inode={} control_inode={} original={} applied={} restored={} journal_readback=true ledger_readback=true policy_input=deterministic_test_only",
            target_identity_path(&target_path)?, identity.inode, journal.identity.control_inode, original_low, applied, restored
        );
        Ok(())
    })();

    if let Some(mut worker) = child.take() {
        let _ = worker.kill();
        let _ = worker.wait();
    }
    let release_safe = if let (Some(daemon), Some(backend)) = (daemon.as_mut(), backend.as_mut()) {
        match daemon.release_active_interventions_with_backend(backend) {
            Ok(_) => true,
            Err(error) => {
                eprintln!("cleanup retained target and journal after failed release: {error}");
                false
            }
        }
    } else {
        !journal_path.exists() && !ledger_path.exists()
    };
    drop(daemon);
    drop(backend);
    if release_safe {
        let _ = fs::remove_dir(&target_path);
        let _ = fs::remove_dir_all(&state_dir);
    }
    result.unwrap_or_else(|error| panic!("{error}"));
}

fn target_identity_path(path: &Path) -> Result<String, String> {
    path.strip_prefix("/sys/fs/cgroup")
        .map_err(|_| "target escaped cgroup mount".to_string())?
        .to_str()
        .map(str::to_owned)
        .ok_or_else(|| "target path is not UTF-8".to_string())
}
