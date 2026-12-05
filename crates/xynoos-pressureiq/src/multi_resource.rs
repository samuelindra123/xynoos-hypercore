//! Read-only multi-resource PressureIQ telemetry (CPU, memory, I/O PSI, meminfo, and authorized cgroup stats).
//! Unavailable, permission-denied, reset, or malformed sources remain explicit errors and are never fabricated.
use crate::{
    cgroup_pressure::{
        CgroupIdentity, CgroupTelemetryFile, CgroupTelemetrySource, PathCgroupTelemetrySource,
    },
    intelligence::{diagnose, diagnose_cgroup, Diagnosis, Observation},
    parse_psi, parse_vmstat,
    system::{cpu_utilization, parse_cpu, Cpu},
    Error, Psi,
};
use std::{
    collections::BTreeMap,
    fs::File,
    io::Read,
    path::{Path, PathBuf},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

fn read_bounded(path: &Path) -> Result<String, Error> {
    let mut f = File::open(path).map_err(|e| match e.kind() {
        std::io::ErrorKind::NotFound => Error::Unsupported,
        std::io::ErrorKind::PermissionDenied => Error::Permission,
        _ => Error::Io(e.kind().to_string()),
    })?;
    let mut text = String::new();
    f.by_ref()
        .take(1_048_577)
        .read_to_string(&mut text)
        .map_err(|e| match e.kind() {
            std::io::ErrorKind::PermissionDenied => Error::Permission,
            _ => Error::Io(e.kind().to_string()),
        })?;
    if text.len() > 1_048_576 {
        return Err(Error::Bounds);
    }
    Ok(text)
}

fn parse_u64_cgroup_value(text: &str) -> Result<u64, Error> {
    let trimmed = text.trim();
    if trimmed == "max" {
        return Ok(u64::MAX);
    }
    trimmed.parse::<u64>().map_err(|e| {
        if matches!(e.kind(), std::num::IntErrorKind::PosOverflow) {
            Error::Overflow("cgroup".into())
        } else {
            Error::Malformed("cgroup".into())
        }
    })
}

fn read_psi_resource(
    proc_root: &Path,
    cgroup_path: Option<&Path>,
    resource: &str,
) -> Result<Psi, Error> {
    // When a target is configured, only its cgroup PSI describes that workload. Do not
    // silently substitute host-wide /proc PSI when target telemetry is unavailable.
    let path = match cgroup_path {
        Some(cgroup) => cgroup.join(format!("{resource}.pressure")),
        None => proc_root.join(format!("pressure/{resource}")),
    };
    read_bounded(&path).and_then(|text| parse_psi(&text))
}

/// Multi-resource point-in-time snapshot from read-only procfs/cgroupfs interfaces.
#[derive(Debug, Clone)]
pub struct MultiResourceSnapshot {
    pub monotonic: Instant,
    pub collection_ms: u64,
    pub memory_obs: Observation,
    pub cpu_psi: Result<Psi, Error>,
    pub memory_psi: Result<Psi, Error>,
    pub io_psi: Result<Psi, Error>,
    pub cpu: Result<Cpu, Error>,
    pub cgroup_path: Option<PathBuf>,
    pub cgroup_identity: Option<Result<CgroupIdentity, Error>>,
    pub cgroup_memory_current: Result<u64, Error>,
    pub cgroup_memory_low: Result<u64, Error>,
    pub cgroup_memory_high: Result<u64, Error>,
    pub cgroup_memory_max: Result<u64, Error>,
    pub cgroup_swap_current: Result<u64, Error>,
    pub cgroup_swap_max: Result<u64, Error>,
    pub cgroup_memory_stat: Result<BTreeMap<String, u64>, Error>,
    pub cgroup_memory_events: Result<BTreeMap<String, u64>, Error>,
}

/// Collect multi-resource telemetry from a configurable proc root (e.g. `/proc` or test fixture)
/// and an optional explicit cgroup directory.
pub fn collect_multi_resource_from(
    proc_root: &Path,
    cgroup_path: Option<&Path>,
) -> MultiResourceSnapshot {
    let source = cgroup_path.map(PathCgroupTelemetrySource::new);
    collect_multi_resource_with_source(
        proc_root,
        source.as_ref().map(|s| s as &dyn CgroupTelemetrySource),
    )
}

/// Collect telemetry with an optionally pinned target cgroup source. Transactional callers
/// should pass the same retained `WorkloadCgroup` backend that will perform any authorized write.
pub fn collect_multi_resource_with_source(
    proc_root: &Path,
    cgroup_source: Option<&dyn CgroupTelemetrySource>,
) -> MultiResourceSnapshot {
    let start = Instant::now();
    let source_identity_before = cgroup_source.map(CgroupTelemetrySource::cgroup_identity);
    let memory_snap = cgroup_source
        .is_none()
        .then(|| crate::collect_from(proc_root));

    let read_target_file = |file: CgroupTelemetryFile| {
        cgroup_source
            .ok_or(Error::Unsupported)
            .and_then(|source| source.read_cgroup_file(file))
    };
    let read_target_psi =
        |file: CgroupTelemetryFile| read_target_file(file).and_then(|text| parse_psi(&text));
    let (cpu_psi, memory_psi, io_psi) = if cgroup_source.is_some() {
        (
            read_target_psi(CgroupTelemetryFile::CpuPressure),
            read_target_psi(CgroupTelemetryFile::MemoryPressure),
            read_target_psi(CgroupTelemetryFile::IoPressure),
        )
    } else {
        (
            read_psi_resource(proc_root, None, "cpu"),
            read_psi_resource(proc_root, None, "memory"),
            read_psi_resource(proc_root, None, "io"),
        )
    };
    let cpu = read_bounded(&proc_root.join("stat")).and_then(|s| parse_cpu(&s));

    let mem = memory_snap
        .as_ref()
        .and_then(|snapshot| snapshot.mem.result.as_ref().ok());
    let get_mem = |k: &str| mem.and_then(|m| m.bytes.get(k).copied());

    let cgroup_memory_current = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryCurrent)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_memory_low = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryLow)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_memory_high = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryHigh)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_memory_max = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryMax)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_swap_current = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemorySwapCurrent)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_swap_max = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemorySwapMax)
                .and_then(|s| parse_u64_cgroup_value(&s))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_memory_stat = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryStat)
                .and_then(|s| parse_vmstat(&s).map(|v| v.counters))
        })
        .unwrap_or(Err(Error::Unsupported));
    let cgroup_memory_events = cgroup_source
        .map(|_| {
            read_target_file(CgroupTelemetryFile::MemoryEvents)
                .and_then(|s| parse_cgroup_counters(&s))
        })
        .unwrap_or(Err(Error::Unsupported));

    let source_identity_after = cgroup_source.map(CgroupTelemetrySource::cgroup_identity);
    let cgroup_identity = match (source_identity_before, source_identity_after) {
        (None, None) => None,
        (Some(Ok(before)), Some(Ok(after))) if before == after => Some(Ok(after)),
        (Some(Ok(_)), Some(Ok(_))) => Some(Err(Error::Malformed(
            "cgroup identity changed during telemetry collection".into(),
        ))),
        (Some(Err(error)), _) | (_, Some(Err(error))) => Some(Err(error)),
        _ => Some(Err(Error::Malformed("cgroup identity unavailable".into()))),
    };

    let cgroup_memory_max_finite = cgroup_memory_max
        .as_ref()
        .ok()
        .copied()
        .filter(|max| *max > 0 && *max != u64::MAX);
    let cgroup_memory_available = cgroup_memory_max_finite
        .zip(cgroup_memory_current.as_ref().ok().copied())
        .and_then(|(max, current)| max.checked_sub(current));
    let cgroup_swap_max_finite = cgroup_swap_max
        .as_ref()
        .ok()
        .copied()
        .filter(|max| *max != u64::MAX);
    let cgroup_swap_free = cgroup_swap_max_finite
        .zip(cgroup_swap_current.as_ref().ok().copied())
        .and_then(|(max, current)| max.checked_sub(current));

    let (mem_total, mem_available, swap_total, swap_free, vm) = if cgroup_source.is_some() {
        (
            cgroup_memory_max_finite,
            cgroup_memory_available,
            cgroup_swap_max_finite,
            cgroup_swap_free,
            cgroup_memory_stat.as_ref().ok().cloned(),
        )
    } else {
        (
            get_mem("MemTotal"),
            get_mem("MemAvailable"),
            get_mem("SwapTotal"),
            get_mem("SwapFree"),
            memory_snap.as_ref().and_then(|snapshot| {
                snapshot
                    .vm
                    .result
                    .as_ref()
                    .ok()
                    .map(|vm| vm.counters.clone())
            }),
        )
    };

    let memory_obs = Observation {
        timestamp_ms: SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .ok()
            .and_then(|d| u64::try_from(d.as_millis()).ok()),
        collection_ms: start.elapsed().as_millis() as u64,
        mem_total,
        mem_available,
        swap_total,
        swap_free,
        memory_some_10: memory_psi.as_ref().ok().map(|p| p.some.avg10),
        memory_some_60: memory_psi.as_ref().ok().map(|p| p.some.avg60),
        memory_full_10: memory_psi
            .as_ref()
            .ok()
            .and_then(|p| p.full.as_ref().map(|f| f.avg10)),
        io_some_10: io_psi.as_ref().ok().map(|p| p.some.avg10),
        // With a target, these counters come from that cgroup's memory.stat. Host vmstat
        // remains available only when no target cgroup was configured. In target mode,
        // mem_available is the headroom below memory.max, not host MemAvailable.
        vm,
        disks: None,
        zram: None,
    };

    MultiResourceSnapshot {
        monotonic: start,
        collection_ms: start.elapsed().as_millis() as u64,
        memory_obs,
        cpu_psi,
        memory_psi,
        io_psi,
        cpu,
        cgroup_path: cgroup_source.map(|source| source.cgroup_path().to_path_buf()),
        cgroup_identity,
        cgroup_memory_current,
        cgroup_memory_low,
        cgroup_memory_high,
        cgroup_memory_max,
        cgroup_swap_current,
        cgroup_swap_max,
        cgroup_memory_stat,
        cgroup_memory_events,
    }
}

fn parse_cgroup_counters(input: &str) -> Result<BTreeMap<String, u64>, Error> {
    let mut counters = BTreeMap::new();
    for line in input.lines() {
        let mut fields = line.split_whitespace();
        let Some(key) = fields.next() else { continue };
        if !matches!(
            key,
            "low" | "high" | "max" | "oom" | "oom_kill" | "oom_group_kill"
        ) {
            continue;
        }
        let raw = fields
            .next()
            .ok_or_else(|| Error::Missing(key.to_string()))?;
        let value = raw
            .parse::<u64>()
            .map_err(|_| Error::Malformed(key.to_string()))?;
        if fields.next().is_some() {
            return Err(Error::Malformed(key.to_string()));
        }
        if counters.insert(key.to_string(), value).is_some() {
            return Err(Error::Duplicate(key.to_string()));
        }
    }
    if counters.is_empty() {
        return Err(Error::Missing("memory.events counters".into()));
    }
    Ok(counters)
}

/// Collect multi-resource telemetry from `/proc` and optionally the current process's cgroup.
pub fn collect_multi_resource(cgroup_path: Option<&Path>) -> MultiResourceSnapshot {
    collect_multi_resource_from(Path::new("/proc"), cgroup_path)
}

/// Multi-resource diagnosis preserving explicit source reliability without fabricated fallbacks.
#[derive(Debug, Clone)]
pub struct MultiResourceDiagnosis {
    pub memory_diagnosis: Diagnosis,
    pub cgroup_identity: Option<CgroupIdentity>,
    pub cpu_psi_some_10: Option<f64>,
    pub cpu_psi_full_10: Option<f64>,
    pub cpu_utilization_pct: Option<f64>,
    pub io_psi_some_10: Option<f64>,
    pub io_psi_full_10: Option<f64>,
    pub mem_available_bytes: Option<u64>,
    pub mem_total_bytes: Option<u64>,
    pub cgroup_memory_current_bytes: Option<u64>,
    pub cgroup_swap_current_bytes: Option<u64>,
    /// `None` when the target swap limit is unavailable or unlimited.
    pub cgroup_swap_limit_bytes: Option<u64>,
    pub cgroup_memory_events_delta: Option<BTreeMap<String, u64>>,
    pub cpu_pressure_reliable: bool,
    pub io_pressure_reliable: bool,
    pub memory_pressure_reliable: bool,
    pub telemetry_age_ms: u64,
    pub limitations: Vec<String>,
}

fn validate_psi_val(v: f64) -> Option<f64> {
    (v.is_finite() && (0.0..=100.0).contains(&v)).then_some(v)
}

/// Diagnose multi-resource contention across two sequential snapshots.
pub fn diagnose_multi_resource(
    prev: &MultiResourceSnapshot,
    curr: &MultiResourceSnapshot,
    now: Instant,
    max_age: Duration,
) -> MultiResourceDiagnosis {
    let interval = curr
        .monotonic
        .checked_duration_since(prev.monotonic)
        .unwrap_or(Duration::ZERO);
    let age = now
        .checked_duration_since(curr.monotonic)
        .unwrap_or(Duration::MAX);

    let target_cgroup = curr.cgroup_path.is_some();
    let same_identity = match (&prev.cgroup_identity, &curr.cgroup_identity) {
        (None, None) => true,
        (Some(Ok(previous)), Some(Ok(current))) => previous == current,
        _ => false,
    };
    let identities_match_paths = match (
        prev.cgroup_path.as_ref(),
        prev.cgroup_identity.as_ref(),
        curr.cgroup_path.as_ref(),
        curr.cgroup_identity.as_ref(),
    ) {
        (None, None, None, None) => true,
        (Some(previous_path), Some(Ok(previous)), Some(current_path), Some(Ok(current))) => {
            previous_path == &previous.path
                && current_path == &current.path
                && previous_path == current_path
        }
        _ => false,
    };
    let same_cgroup_scope = same_identity && identities_match_paths;
    let mut memory_diagnosis = if target_cgroup {
        diagnose_cgroup(&prev.memory_obs, &curr.memory_obs, interval, age)
    } else {
        diagnose(&prev.memory_obs, &curr.memory_obs, interval, age)
    };
    if !same_cgroup_scope {
        memory_diagnosis.reliable = false;
        memory_diagnosis.classes.clear();
        memory_diagnosis
            .classes
            .push("incomplete_or_unreliable".into());
        memory_diagnosis.evidence.clear();
        for rate in memory_diagnosis.rates_per_second.values_mut() {
            *rate = None;
        }
        memory_diagnosis.disk_bytes_per_second.clear();
        memory_diagnosis
            .limitations
            .push("cgroup target path or identity changed between observations".into());
    }
    if curr.cgroup_path.is_some() {
        memory_diagnosis.limitations.push(
            "target memory headroom is memory.max minus memory.current; it is not host MemAvailable"
                .into(),
        );
        let swap_io_counters_available = ["pswpin", "pswpout"].iter().all(|key| {
            memory_diagnosis
                .rates_per_second
                .get(*key)
                .is_some_and(Option::is_some)
        });
        if !swap_io_counters_available {
            memory_diagnosis.limitations.push(
                "target memory.stat swap I/O counters are unavailable or reset; memory.swap.current records occupancy, not I/O"
                    .into(),
            );
        }
        if !matches!(curr.cgroup_identity.as_ref(), Some(Ok(_))) {
            memory_diagnosis.reliable = false;
            memory_diagnosis
                .limitations
                .push("target cgroup identity is unavailable or changed during collection".into());
        }
        if !matches!(curr.cgroup_memory_max.as_ref(), Ok(max) if *max > 0 && *max != u64::MAX)
            || !matches!((curr.cgroup_memory_current.as_ref(), curr.cgroup_memory_max.as_ref()), (Ok(current), Ok(max)) if current <= max)
        {
            memory_diagnosis.reliable = false;
            memory_diagnosis.limitations.push(
                "target cgroup requires a finite memory.max and a valid memory.current reading"
                    .into(),
            );
        }
        if curr.cgroup_memory_stat.is_err() {
            memory_diagnosis.reliable = false;
            memory_diagnosis
                .limitations
                .push("target cgroup memory.stat counters are unavailable or malformed".into());
        }
    }
    let cgroup_memory_events_delta: Option<BTreeMap<String, u64>> = if same_cgroup_scope {
        match (
            prev.cgroup_memory_events.as_ref(),
            curr.cgroup_memory_events.as_ref(),
        ) {
            (Ok(previous), Ok(current)) if previous.keys().eq(current.keys()) => previous
                .iter()
                .map(|(key, old)| {
                    current
                        .get(key)?
                        .checked_sub(*old)
                        .map(|delta| (key.clone(), delta))
                })
                .collect(),
            _ => None,
        }
    } else {
        None
    };
    if curr.cgroup_path.is_some() && cgroup_memory_events_delta.is_none() {
        memory_diagnosis
            .limitations
            .push("target memory.events delta unavailable or counters reset".into());
    }
    let mut limitations = memory_diagnosis.limitations.clone();

    let stale_or_slow = age > max_age || curr.collection_ms > 5000 || interval.is_zero();
    if age > max_age {
        limitations.push("multi-resource observation exceeded freshness limit".into());
    }

    let cpu_psi_some_10 = curr
        .cpu_psi
        .as_ref()
        .ok()
        .and_then(|p| validate_psi_val(p.some.avg10));
    let cpu_psi_full_10 = curr
        .cpu_psi
        .as_ref()
        .ok()
        .and_then(|p| p.full.as_ref().and_then(|f| validate_psi_val(f.avg10)));
    if let Err(e) = &curr.cpu_psi {
        limitations.push(format!("cpu_psi unavailable: {e}"));
    }

    let io_psi_some_10 = curr
        .io_psi
        .as_ref()
        .ok()
        .and_then(|p| validate_psi_val(p.some.avg10));
    let io_psi_full_10 = curr
        .io_psi
        .as_ref()
        .ok()
        .and_then(|p| p.full.as_ref().and_then(|f| validate_psi_val(f.avg10)));
    if let Err(e) = &curr.io_psi {
        limitations.push(format!("io_psi unavailable: {e}"));
    }

    let cpu_utilization_pct = match (&prev.cpu, &curr.cpu) {
        (Ok(a), Ok(b)) if !interval.is_zero() => match cpu_utilization(a, b, interval) {
            Ok(pct) if pct.is_finite() && (0.0..=100.0).contains(&pct) => Some(pct),
            Ok(_) => {
                limitations.push("cpu utilization out of bounds".into());
                None
            }
            Err(e) => {
                limitations.push(format!("cpu utilization unavailable: {e}"));
                None
            }
        },
        (Err(e), _) | (_, Err(e)) => {
            limitations.push(format!("cpu stat unavailable: {e}"));
            None
        }
        _ => None,
    };

    let mem_total_bytes = curr.memory_obs.mem_total;
    let mem_available_bytes = match (curr.memory_obs.mem_total, curr.memory_obs.mem_available) {
        (Some(total), Some(avail)) if total > 0 && avail <= total => Some(avail),
        (Some(_), Some(_)) => {
            limitations.push("contradictory meminfo: MemAvailable > MemTotal".into());
            None
        }
        _ => None,
    };

    let cpu_pressure_reliable = !stale_or_slow
        && same_cgroup_scope
        && (cpu_psi_some_10.is_some()
            || (curr.cgroup_path.is_none() && cpu_utilization_pct.is_some()));
    let io_pressure_reliable = !stale_or_slow && same_cgroup_scope && io_psi_some_10.is_some();
    let memory_pressure_reliable =
        !stale_or_slow && memory_diagnosis.reliable && mem_available_bytes.is_some();

    MultiResourceDiagnosis {
        memory_diagnosis,
        cgroup_identity: curr
            .cgroup_identity
            .as_ref()
            .and_then(|identity| identity.as_ref().ok().cloned()),
        cpu_psi_some_10,
        cpu_psi_full_10,
        cpu_utilization_pct,
        io_psi_some_10,
        io_psi_full_10,
        mem_available_bytes,
        mem_total_bytes,
        cgroup_memory_current_bytes: curr.cgroup_memory_current.as_ref().ok().copied(),
        cgroup_swap_current_bytes: curr.cgroup_swap_current.as_ref().ok().copied(),
        cgroup_swap_limit_bytes: curr
            .cgroup_swap_max
            .as_ref()
            .ok()
            .copied()
            .filter(|limit| *limit != u64::MAX),
        cgroup_memory_events_delta,
        cpu_pressure_reliable,
        io_pressure_reliable,
        memory_pressure_reliable,
        telemetry_age_ms: age.as_millis().min(u64::MAX as u128) as u64,
        limitations,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn missing_psi_and_counter_reset_never_fabricates_metrics() {
        let dir = std::env::temp_dir().join(format!("xynoos_piq_multi_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("pressure")).unwrap();

        // Only meminfo and vmstat exist; /proc/pressure/cpu and /proc/pressure/io are missing
        fs::write(
            dir.join("meminfo"),
            "MemTotal: 4096000 kB\nMemAvailable: 2048000 kB\n",
        )
        .unwrap();
        fs::write(
            dir.join("vmstat"),
            "pgfault 100\npgmajfault 1\npswpin 0\npswpout 0\npgscan_direct 0\n",
        )
        .unwrap();
        fs::write(
            dir.join("stat"),
            "cpu 200 0 50 1000 0 0 0 0 0 0\ncpu0 100 0 25 500 0 0 0 0 0 0\n",
        )
        .unwrap();

        let snap1 = collect_multi_resource_from(&dir, None);
        assert!(matches!(snap1.cpu_psi, Err(Error::Unsupported)));
        assert!(matches!(snap1.io_psi, Err(Error::Unsupported)));

        // Simulate CPU counter reset on second snapshot
        fs::write(
            dir.join("stat"),
            "cpu 100 0 10 500 0 0 0 0 0 0\ncpu0 50 0 5 250 0 0 0 0 0 0\n",
        )
        .unwrap();
        std::thread::sleep(Duration::from_millis(120));
        let snap2 = collect_multi_resource_from(&dir, None);

        let diag = diagnose_multi_resource(&snap1, &snap2, Instant::now(), Duration::from_secs(5));
        assert_eq!(diag.cpu_psi_some_10, None);
        assert_eq!(diag.io_psi_some_10, None);
        assert_eq!(diag.cpu_utilization_pct, None);
        assert!(!diag.cpu_pressure_reliable);
        assert!(!diag.io_pressure_reliable);
        assert!(!diag.memory_pressure_reliable);
        assert!(diag.limitations.iter().any(|l| l.contains("cpu_psi")));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn valid_multi_resource_telemetry_computes_exact_signals() {
        let dir = std::env::temp_dir().join(format!("xynoos_piq_ok_{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("pressure")).unwrap();

        fs::write(
            dir.join("pressure/cpu"),
            "some avg10=18.50 avg60=12.00 avg300=5.00 total=1000\n",
        )
        .unwrap();
        fs::write(
            dir.join("pressure/memory"),
            "some avg10=4.00 avg60=2.00 avg300=1.00 total=500\nfull avg10=0.50 avg60=0.10 avg300=0.00 total=100\n",
        )
        .unwrap();
        fs::write(
            dir.join("pressure/io"),
            "some avg10=2.25 avg60=1.00 avg300=0.50 total=300\n",
        )
        .unwrap();
        fs::write(
            dir.join("meminfo"),
            "MemTotal: 4096000 kB\nMemAvailable: 1024000 kB\n",
        )
        .unwrap();
        fs::write(
            dir.join("vmstat"),
            "pgfault 100\npgmajfault 1\npswpin 0\npswpout 0\npgscan_direct 0\n",
        )
        .unwrap();
        fs::write(
            dir.join("stat"),
            "cpu 100 0 0 100 0 0 0 0 0 0\ncpu0 100 0 0 100 0 0 0 0 0 0\n",
        )
        .unwrap();

        let snap1 = collect_multi_resource_from(&dir, None);
        std::thread::sleep(Duration::from_millis(120));
        fs::write(
            dir.join("stat"),
            "cpu 150 0 0 150 0 0 0 0 0 0\ncpu0 150 0 0 150 0 0 0 0 0 0\n",
        )
        .unwrap();
        let snap2 = collect_multi_resource_from(&dir, None);

        let diag = diagnose_multi_resource(&snap1, &snap2, Instant::now(), Duration::from_secs(5));
        assert!(diag.cpu_pressure_reliable);
        assert!(diag.io_pressure_reliable);
        assert!(diag.memory_pressure_reliable);
        assert_eq!(diag.cpu_psi_some_10, Some(18.5));
        assert_eq!(diag.io_psi_some_10, Some(2.25));
        assert_eq!(diag.cpu_utilization_pct, Some(50.0));
        assert_eq!(diag.mem_available_bytes, Some(1024000 * 1024));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn target_cgroup_psi_is_exact_scoped_and_missing_target_never_uses_host_fallback() {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let proc_root = std::env::temp_dir().join(format!(
            "xynoos_piq_target_proc_{}_{unique}",
            std::process::id()
        ));
        let cgroup = std::env::temp_dir().join(format!(
            "xynoos_piq_target_cgroup_{}_{unique}",
            std::process::id()
        ));
        fs::create_dir_all(proc_root.join("pressure")).unwrap();
        fs::create_dir(&cgroup).unwrap();

        let host_psi = "some avg10=91.00 avg60=90.00 avg300=89.00 total=9000\nfull avg10=81.00 avg60=80.00 avg300=79.00 total=8000\n";
        for kind in ["memory", "cpu", "io"] {
            fs::write(proc_root.join(format!("pressure/{kind}")), host_psi).unwrap();
        }
        fs::write(
            proc_root.join("meminfo"),
            "MemTotal: 4096000 kB\nMemAvailable: 1024000 kB\nSwapTotal: 1048576 kB\nSwapFree: 524288 kB\n",
        )
        .unwrap();
        fs::write(
            proc_root.join("vmstat"),
            "pgfault 100\npgmajfault 1\npswpin 0\npswpout 0\npgscan_direct 0\npgsteal_direct 0\npgscan_kswapd 0\npgsteal_kswapd 0\n",
        )
        .unwrap();
        fs::write(
            proc_root.join("stat"),
            "cpu 100 0 0 100 0 0 0 0 0 0\ncpu0 100 0 0 100 0 0 0 0 0 0\n",
        )
        .unwrap();
        fs::write(cgroup.join("memory.current"), "2048\n").unwrap();
        fs::write(cgroup.join("memory.low"), "0\n").unwrap();
        fs::write(cgroup.join("memory.high"), "8192\n").unwrap();
        fs::write(cgroup.join("memory.max"), "4096\n").unwrap();
        fs::write(cgroup.join("memory.swap.current"), "0\n").unwrap();
        fs::write(cgroup.join("memory.swap.max"), "2048\n").unwrap();
        fs::write(
            cgroup.join("memory.stat"),
            "anon 1024\nfile 1024\npgfault 1000\npgmajfault 20\npswpin 100\npswpout 200\npgscan 14\npgsteal 10\npgscan_direct 6\npgsteal_direct 3\npgscan_kswapd 8\npgsteal_kswapd 7\nworkingset_refault_anon 2\n",
        )
        .unwrap();
        fs::write(
            cgroup.join("memory.events"),
            "low 0\nhigh 4\nmax 0\noom 0\noom_kill 0\n",
        )
        .unwrap();
        fs::write(
            cgroup.join("memory.pressure"),
            "some avg10=2.50 avg60=2.00 avg300=1.00 total=250\nfull avg10=0.25 avg60=0.20 avg300=0.10 total=25\n",
        )
        .unwrap();
        fs::write(
            cgroup.join("cpu.pressure"),
            "some avg10=5.50 avg60=5.00 avg300=4.00 total=550\n",
        )
        .unwrap();
        fs::write(
            cgroup.join("io.pressure"),
            "some avg10=3.50 avg60=3.00 avg300=2.00 total=350\nfull avg10=0.35 avg60=0.30 avg300=0.20 total=35\n",
        )
        .unwrap();

        let first = collect_multi_resource_from(&proc_root, Some(&cgroup));
        assert_eq!(first.memory_psi.as_ref().unwrap().some.avg10, 2.5);
        assert_eq!(
            first
                .memory_psi
                .as_ref()
                .unwrap()
                .full
                .as_ref()
                .unwrap()
                .avg10,
            0.25
        );
        assert_eq!(first.memory_obs.memory_some_10, Some(2.5));
        assert_eq!(first.cpu_psi.as_ref().unwrap().some.avg10, 5.5);
        assert_eq!(first.io_psi.as_ref().unwrap().some.avg10, 3.5);
        assert_eq!(first.memory_obs.mem_total, Some(4096));
        assert_eq!(first.memory_obs.mem_available, Some(2048));
        assert_eq!(first.memory_obs.vm.as_ref().unwrap()["pgscan_direct"], 6);
        assert_eq!(first.memory_obs.swap_total, Some(2048));
        assert_eq!(first.memory_obs.swap_free, Some(2048));

        std::thread::sleep(Duration::from_millis(120));
        fs::write(
            proc_root.join("vmstat"),
            "pgfault 999999\npgmajfault 999999\npswpin 999999\npswpout 999999\npgscan_direct 999999\npgsteal_direct 999999\npgscan_kswapd 999999\npgsteal_kswapd 999999\n",
        )
        .unwrap();
        fs::write(cgroup.join("memory.swap.current"), "512\n").unwrap();
        fs::write(
            cgroup.join("memory.stat"),
            "anon 1024\nfile 1024\npgfault 2000\npgmajfault 30\npswpin 160\npswpout 300\npgscan 24\npgsteal 20\npgscan_direct 16\npgsteal_direct 13\npgscan_kswapd 18\npgsteal_kswapd 17\nworkingset_refault_anon 5\n",
        )
        .unwrap();
        fs::write(
            cgroup.join("memory.events"),
            "low 0\nhigh 9\nmax 1\noom 0\noom_kill 0\n",
        )
        .unwrap();
        let second = collect_multi_resource_from(&proc_root, Some(&cgroup));
        let diagnosis =
            diagnose_multi_resource(&first, &second, Instant::now(), Duration::from_secs(5));
        assert!(diagnosis.memory_diagnosis.reliable);
        assert!(diagnosis.memory_pressure_reliable);
        assert_eq!(diagnosis.memory_diagnosis.available_pct, Some(50.0));
        assert!(!diagnosis
            .memory_diagnosis
            .limitations
            .iter()
            .any(|limitation| limitation.contains("swap I/O counters")));
        let interval = diagnosis.memory_diagnosis.interval_seconds.unwrap();
        assert_eq!(
            diagnosis.memory_diagnosis.rates_per_second["pswpin"],
            Some(60.0 / interval)
        );
        assert_eq!(
            diagnosis.memory_diagnosis.rates_per_second["pswpout"],
            Some(100.0 / interval)
        );
        assert_eq!(
            diagnosis.memory_diagnosis.rates_per_second["pgscan_direct"],
            Some(10.0 / interval)
        );
        assert_eq!(
            diagnosis.cgroup_memory_events_delta.as_ref().unwrap()["high"],
            5
        );
        assert_eq!(diagnosis.cgroup_swap_current_bytes, Some(512));
        assert_eq!(diagnosis.cgroup_swap_limit_bytes, Some(2048));
        assert_eq!(second.cgroup_swap_current.as_ref().unwrap(), &512);
        assert!(diagnosis.cpu_pressure_reliable);
        assert!(diagnosis.io_pressure_reliable);

        let mut old_kernel_first = first.clone();
        let mut old_kernel_second = second.clone();
        for snapshot in [&mut old_kernel_first, &mut old_kernel_second] {
            if let Some(counters) = snapshot.memory_obs.vm.as_mut() {
                counters.remove("pswpin");
                counters.remove("pswpout");
            }
        }
        let old_kernel_diagnosis = diagnose_multi_resource(
            &old_kernel_first,
            &old_kernel_second,
            Instant::now(),
            Duration::from_secs(5),
        );
        assert_eq!(
            old_kernel_diagnosis.memory_diagnosis.rates_per_second["pswpin"],
            None
        );
        assert_eq!(
            old_kernel_diagnosis.memory_diagnosis.rates_per_second["pswpout"],
            None
        );
        assert!(old_kernel_diagnosis
            .memory_diagnosis
            .limitations
            .iter()
            .any(|limitation| limitation.contains("swap I/O counters")));

        let mut changed_target = second.clone();
        changed_target.cgroup_path = Some(cgroup.join("replacement"));
        let changed_scope = diagnose_multi_resource(
            &first,
            &changed_target,
            Instant::now(),
            Duration::from_secs(5),
        );
        assert!(!changed_scope.cpu_pressure_reliable);
        assert!(!changed_scope.io_pressure_reliable);
        assert!(!changed_scope.memory_pressure_reliable);
        assert_eq!(
            changed_scope.memory_diagnosis.classes,
            ["incomplete_or_unreliable"]
        );
        assert!(changed_scope
            .memory_diagnosis
            .rates_per_second
            .values()
            .all(Option::is_none));
        assert!(changed_scope.cgroup_memory_events_delta.is_none());

        fs::write(cgroup.join("memory.max"), "max\n").unwrap();
        let unbounded = collect_multi_resource_from(&proc_root, Some(&cgroup));
        assert_eq!(unbounded.memory_obs.mem_total, None);
        assert_eq!(unbounded.memory_obs.mem_available, None);
        let unbounded_diag =
            diagnose_multi_resource(&second, &unbounded, Instant::now(), Duration::from_secs(5));
        assert!(!unbounded_diag.memory_diagnosis.reliable);
        assert!(!unbounded_diag.memory_pressure_reliable);

        let mut replaced = second.clone();
        replaced.cgroup_identity = Some(Ok(CgroupIdentity {
            path: cgroup.clone(),
            device: 1,
            inode: 2,
        }));
        let replaced_diag =
            diagnose_multi_resource(&first, &replaced, Instant::now(), Duration::from_secs(5));
        assert!(!replaced_diag.memory_diagnosis.reliable);
        assert!(!replaced_diag.memory_pressure_reliable);
        assert!(changed_scope
            .limitations
            .iter()
            .any(|limitation| limitation.contains("cgroup target path or identity changed")));

        for kind in ["memory", "cpu", "io"] {
            fs::remove_file(cgroup.join(format!("{kind}.pressure"))).unwrap();
        }
        let missing_target = collect_multi_resource_from(&proc_root, Some(&cgroup));
        assert!(matches!(missing_target.memory_psi, Err(Error::Unsupported)));
        assert!(matches!(missing_target.cpu_psi, Err(Error::Unsupported)));
        assert!(matches!(missing_target.io_psi, Err(Error::Unsupported)));
        assert_eq!(missing_target.memory_obs.memory_some_10, None);

        fs::remove_dir_all(proc_root).unwrap();
        fs::remove_dir_all(cgroup).unwrap();
    }
}
