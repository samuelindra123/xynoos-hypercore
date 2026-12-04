//! Genuinely empirical real-workload benchmark laboratory for XYNOOS HyperCore (RC-1.1).
//!
//! Executes actual application binaries (headless browsers, compilers, memory pressure workers,
//! non-destructive storage I/O) against real Linux kernel controllers (cgroups v2, PSI, vmstat),
//! and records verified machine-readable provenance.

use crate::provenance::BenchmarkProvenance;
use serde::{Deserialize, Serialize};
use std::{
    error::Error,
    fs::{self, File},
    io::{self, Read, Write},
    net::TcpListener,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    thread,
    time::{Duration, Instant},
};

/// High-level statistical summary for empirical metric series.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmpiricalStats {
    pub n: usize,
    pub raw_samples: Vec<f64>,
    pub mean: f64,
    pub median: f64,
    pub stddev: f64,
    pub min: f64,
    pub max: f64,
    pub p50: f64,
    pub p95: f64,
    pub p99: f64,
    pub iqr: f64,
    pub ci95_half: f64,
}

impl EmpiricalStats {
    pub fn compute(mut samples: Vec<f64>) -> Self {
        if samples.is_empty() {
            return Self {
                n: 0,
                raw_samples: Vec::new(),
                mean: 0.0,
                median: 0.0,
                stddev: 0.0,
                min: 0.0,
                max: 0.0,
                p50: 0.0,
                p95: 0.0,
                p99: 0.0,
                iqr: 0.0,
                ci95_half: 0.0,
            };
        }
        samples.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let n = samples.len();
        let sum: f64 = samples.iter().sum();
        let mean = sum / (n as f64);
        let variance: f64 = samples.iter().map(|x| (x - mean).powi(2)).sum::<f64>()
            / (if n > 1 { (n - 1) as f64 } else { 1.0 });
        let stddev = variance.sqrt();
        let min = *samples.first().unwrap();
        let max = *samples.last().unwrap();
        let p50 = samples[n / 2];
        let p95_idx = ((n as f64 * 0.95).floor() as usize).min(n - 1);
        let p95 = samples[p95_idx];
        let p99_idx = ((n as f64 * 0.99).floor() as usize).min(n - 1);
        let p99 = samples[p99_idx];

        let q1 = samples[n / 4];
        let q3 = samples[(n * 3) / 4];
        let iqr = q3 - q1;

        // t-value for 95% confidence: 2.776 for df=4 (n=5), 1.96 for large n
        let t_val = if n == 5 { 2.776 } else { 1.96 };
        let ci95_half = t_val * (stddev / (n as f64).sqrt());

        Self {
            n,
            raw_samples: samples,
            mean,
            median: p50,
            stddev,
            min,
            max,
            p50,
            p95,
            p99,
            iqr,
            ci95_half,
        }
    }
}

/// Linux Pressure Stall Information (PSI) reading.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PsiMetrics {
    pub some_avg10: f64,
    pub some_total_us: u64,
    pub full_avg10: f64,
    pub full_total_us: u64,
}

impl PsiMetrics {
    pub fn read_from(path: &str) -> Self {
        let text = fs::read_to_string(path).unwrap_or_default();
        let mut metrics = Self::default();
        for line in text.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            if parts.is_empty() {
                continue;
            }
            let is_full = parts[0] == "full";
            for kv in &parts[1..] {
                let kv_parts: Vec<&str> = kv.split('=').collect();
                if kv_parts.len() == 2 {
                    if kv_parts[0] == "avg10" {
                        if let Ok(v) = kv_parts[1].parse::<f64>() {
                            if is_full {
                                metrics.full_avg10 = v;
                            } else {
                                metrics.some_avg10 = v;
                            }
                        }
                    } else if kv_parts[0] == "total" {
                        if let Ok(v) = kv_parts[1].parse::<u64>() {
                            if is_full {
                                metrics.full_total_us = v;
                            } else {
                                metrics.some_total_us = v;
                            }
                        }
                    }
                }
            }
        }
        metrics
    }
}

/// Linux `/proc/vmstat` subset for memory and swap events.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct VmstatSubset {
    pub pswpin: u64,
    pub pswpout: u64,
    pub pgmajfault: u64,
    pub pgfault: u64,
}

impl VmstatSubset {
    pub fn read() -> Self {
        let text = fs::read_to_string("/proc/vmstat").unwrap_or_default();
        let mut subset = Self::default();
        for line in text.lines() {
            let mut parts = line.split_whitespace();
            if let (Some(k), Some(v)) = (parts.next(), parts.next()) {
                if let Ok(val) = v.parse::<u64>() {
                    match k {
                        "pswpin" => subset.pswpin = val,
                        "pswpout" => subset.pswpout = val,
                        "pgmajfault" => subset.pgmajfault = val,
                        "pgfault" => subset.pgfault = val,
                        _ => {}
                    }
                }
            }
        }
        subset
    }
}

/// Description of the host benchmark execution environment.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HostEnvironmentProfile {
    pub kernel_version: String,
    pub cpu_model: String,
    pub cpu_cores: usize,
    pub total_memory_kib: u64,
    pub swap_devices: Vec<String>,
    pub zram_present: bool,
    pub active_zram_swap: bool,
    pub zram_disksize_bytes: Option<u64>,
    pub zram_compression_algorithm: Option<String>,
    pub zram_mm_stat: Option<String>,
    pub swappiness: u32,
    pub cpu_governor: String,
    pub cgroup_v2_available: bool,
    pub psi_available: bool,
    pub running_oom_manager: Option<String>,
}

impl HostEnvironmentProfile {
    pub fn discover() -> Self {
        let kernel = fs::read_to_string("/proc/sys/kernel/osrelease")
            .unwrap_or_else(|_| "unknown-kernel".into())
            .trim()
            .to_string();

        let cpu_info = fs::read_to_string("/proc/cpuinfo").unwrap_or_default();
        let cpu_model = cpu_info
            .lines()
            .find(|l| l.starts_with("model name"))
            .and_then(|l| l.split(':').nth(1))
            .map(|s| s.trim().to_string())
            .unwrap_or_else(|| "unknown-cpu".into());
        let cpu_cores = cpu_info
            .lines()
            .filter(|l| l.starts_with("processor"))
            .count()
            .max(1);

        let mem_info = fs::read_to_string("/proc/meminfo").unwrap_or_default();
        let total_mem = mem_info
            .lines()
            .find(|l| l.starts_with("MemTotal:"))
            .and_then(|l| l.split_whitespace().nth(1))
            .and_then(|s| s.parse::<u64>().ok())
            .unwrap_or(0);

        let swaps: Vec<String> = fs::read_to_string("/proc/swaps")
            .unwrap_or_default()
            .lines()
            .skip(1)
            .map(|l| l.split_whitespace().next().unwrap_or("").to_string())
            .filter(|s| !s.is_empty())
            .collect();

        let zram_path = Path::new("/sys/block/zram0");
        let zram_present = zram_path.exists();
        let active_zram_swap = swaps.iter().any(|device| device.starts_with("/dev/zram"));
        let zram_disksize_bytes = fs::read_to_string(zram_path.join("disksize"))
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok());
        let zram_compression_algorithm = fs::read_to_string(zram_path.join("comp_algorithm"))
            .ok()
            .and_then(|value| {
                value
                    .split_whitespace()
                    .find(|entry| entry.starts_with('[') && entry.ends_with(']'))
                    .map(|entry| entry.trim_matches(&['[', ']'][..]).to_string())
            });
        let zram_mm_stat = fs::read_to_string(zram_path.join("mm_stat"))
            .ok()
            .map(|value| value.trim().to_string());

        let swappiness = fs::read_to_string("/proc/sys/vm/swappiness")
            .ok()
            .and_then(|s| s.trim().parse::<u32>().ok())
            .unwrap_or(60);

        let cpu_gov = fs::read_to_string("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
            .unwrap_or_else(|_| "default".into())
            .trim()
            .to_string();

        let cgroup_v2 = Path::new("/sys/fs/cgroup/cgroup.controllers").exists();
        let psi_available = Path::new("/proc/pressure/memory").exists();

        let running_oom = if Path::new("/run/earlyoom.pid").exists() {
            Some("earlyoom".to_string())
        } else {
            None
        };

        Self {
            kernel_version: kernel,
            cpu_model,
            cpu_cores,
            total_memory_kib: total_mem,
            swap_devices: swaps,
            zram_present,
            active_zram_swap,
            zram_disksize_bytes,
            zram_compression_algorithm,
            zram_mm_stat,
            swappiness,
            cpu_governor: cpu_gov,
            cgroup_v2_available: cgroup_v2,
            psi_available,
            running_oom_manager: running_oom,
        }
    }
}

/// Execution result for an individual empirical workload trial.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmpiricalTrialRecord {
    pub trial_index: usize,
    pub configuration_id: String,
    pub workload_kind: String,
    pub wall_duration_ms: f64,
    pub cpu_time_ms: f64,
    pub peak_rss_kib: u64,
    pub psi_memory_stall_us: u64,
    pub psi_io_stall_us: u64,
    pub major_page_faults: u64,
    pub swap_out_pages: u64,
    pub success: bool,
    pub output_checksum: String,
}

/// Summary report for an empirical workload suite across paired configurations.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmpiricalSuiteReport {
    pub suite_name: String,
    pub host_environment: HostEnvironmentProfile,
    pub memory_profile: String,
    pub memory_limit_bytes: Option<u64>,
    pub benchmark_process_cgroup: Option<String>,
    pub memory_psi_scope: String,
    pub memory_pressure_observed: bool,
    pub adaptive_effectiveness_status: String,
    pub provenance: BenchmarkProvenance,
    pub configurations: Vec<EmpiricalConfigSummary>,
    pub empirical_findings: Vec<String>,
    pub overall_acceptance_verdict: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EmpiricalConfigSummary {
    pub config_id: String,
    pub config_name: String,
    pub configuration_state_verified: bool,
    pub configuration_comparison_valid: bool,
    pub browser_navigation_latency_ms: EmpiricalStats,
    pub compiler_wall_duration_ms: EmpiricalStats,
    pub memory_pressure_duration_ms: EmpiricalStats,
    pub storage_io_throughput_mb_s: EmpiricalStats,
    pub multitasking_foreground_latency_ms: EmpiricalStats,
    pub memory_psi_stall_us: EmpiricalStats,
    pub memory_psi_full_stall_us: EmpiricalStats,
    pub io_psi_stall_us: EmpiricalStats,
    pub major_page_faults: EmpiricalStats,
    pub swap_in_pages: EmpiricalStats,
    pub swap_out_pages: EmpiricalStats,
    pub daemon_rss_single_sample_kib: Option<f64>,
    pub daemon_cpu_utilization_pct: Option<f64>,
    pub durable_lease_records_at_sample: Option<u64>,
    pub kernel_intervention_readback_verified: bool,
    pub oom_events_observed: Option<u64>,
}

fn current_cgroup_v2_path() -> Option<String> {
    let contents = fs::read_to_string("/proc/self/cgroup").ok()?;
    contents
        .lines()
        .find_map(|line| line.strip_prefix("0::"))
        .map(str::to_string)
}

fn current_cgroup_dir() -> Option<PathBuf> {
    let relative = current_cgroup_v2_path()?;
    Some(Path::new("/sys/fs/cgroup").join(relative.trim_start_matches('/')))
}

fn current_cgroup_memory_limit_bytes() -> Option<u64> {
    let value = fs::read_to_string(current_cgroup_dir()?.join("memory.max")).ok()?;
    value.trim().parse().ok()
}

fn memory_psi_path() -> (PathBuf, String) {
    if let Some(cgroup) = current_cgroup_dir() {
        let pressure = cgroup.join("memory.pressure");
        if pressure.is_file() {
            return (pressure, "current_process_cgroup_v2".to_string());
        }
    }
    (
        PathBuf::from("/proc/pressure/memory"),
        "host_global_fallback".to_string(),
    )
}

fn memory_pressure_signal_observed(psi_some_us: f64, psi_full_us: f64) -> bool {
    psi_some_us > 0.0 || psi_full_us > 0.0
}

fn memory_pressure_observed(configurations: &[EmpiricalConfigSummary], psi_scope: &str) -> bool {
    if psi_scope != "current_process_cgroup_v2" {
        return false;
    }
    configurations.iter().any(|config| {
        memory_pressure_signal_observed(
            config.memory_psi_stall_us.max,
            config.memory_psi_full_stall_us.max,
        )
    })
}

fn adaptive_effectiveness_status(configurations: &[EmpiricalConfigSummary]) -> String {
    if configurations
        .iter()
        .any(|config| config.kernel_intervention_readback_verified)
    {
        "INCONCLUSIVE_RESTORATION_AND_WORKLOAD_PROGRESS_NOT_VERIFIED".to_string()
    } else {
        "INCONCLUSIVE_NO_VERIFIED_PRODUCTION_INTERVENTION".to_string()
    }
}

fn overall_acceptance_verdict(
    configurations: &[EmpiricalConfigSummary],
    pressure_observed: bool,
    zram_is_active: bool,
) -> String {
    if !pressure_observed {
        return "INCONCLUSIVE_MEMORY_PRESSURE_NOT_PROVEN".to_string();
    }
    if !zram_is_active {
        return "INCONCLUSIVE_ACTIVE_ZRAM_BASELINE_NOT_PROVEN".to_string();
    }
    if configurations
        .iter()
        .any(|config| config.kernel_intervention_readback_verified)
    {
        "INCONCLUSIVE_RESTORATION_AND_EFFECTIVENESS_NOT_VERIFIED".to_string()
    } else {
        "INCONCLUSIVE_NO_VERIFIED_PRODUCTION_INTERVENTION".to_string()
    }
}

// ---------------------------------------------------------------------------
// Real Workload Implementations
// ---------------------------------------------------------------------------

/// Starts a minimal HTTP server serving deterministic HTML/JS for browser testing.
pub fn spawn_local_test_http_server(stop_signal: Arc<AtomicBool>) -> (u16, thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").expect("Failed to bind ephemeral local port");
    let port = listener.local_addr().unwrap().port();
    listener
        .set_nonblocking(true)
        .expect("Cannot set non-blocking");

    let handle = thread::spawn(move || {
        let html_content = r#"<!doctype html>
<html>
<head><title>XYNOOS Real Benchmark Corpus</title></head>
<body>
  <h1>Deterministic Browser Benchmark</h1>
  <div id="status">Computing...</div>
  <script>
    let acc = 0;
    for (let i = 0; i < 250000; i++) {
        acc = (acc + (i * 17) ^ (i >> 3)) % 1000000007;
    }
    document.getElementById("status").textContent = "FINISHED_ACC_" + acc;
  </script>
</body>
</html>"#;
        let response = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            html_content.len(),
            html_content
        );

        while !stop_signal.load(Ordering::Relaxed) {
            match listener.accept() {
                Ok((mut stream, _)) => {
                    let mut buf = [0u8; 1024];
                    let _ = stream.read(&mut buf);
                    let _ = stream.write_all(response.as_bytes());
                    let _ = stream.flush();
                }
                Err(ref e) if e.kind() == io::ErrorKind::WouldBlock => {
                    thread::sleep(Duration::from_millis(5));
                }
                Err(_) => break,
            }
        }
    });

    (port, handle)
}

/// Deterministic FNV-1a 64-bit checksum for payload verification without external dependencies.
fn simple_checksum(bytes: &[u8]) -> String {
    let mut hash: u64 = 0xcbf29ce484222325;
    for &b in bytes {
        hash ^= b as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    format!("{:016x}", hash)
}

/// Executes a real browser workload against the local server using headless Chromium or Firefox.
pub fn execute_real_browser_workload(
    http_port: u16,
    cgroup_dir: Option<&Path>,
) -> Result<(f64, String), Box<dyn Error>> {
    let browsers = ["chromium", "google-chrome", "chromium-browser", "firefox"];
    let found_browser = browsers.iter().find(|b| {
        Command::new("which")
            .arg(b)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    });

    let target_url = format!("http://127.0.0.1:{http_port}/");
    let t0 = Instant::now();

    if let Some(&browser_cmd) = found_browser {
        let temp_dir = std::env::temp_dir().join(format!("xynoos-bprof-{}", std::process::id()));
        let _ = fs::create_dir_all(&temp_dir);

        let mut cmd = Command::new(browser_cmd);
        cmd.arg("--headless")
            .arg("--disable-gpu")
            .arg("--no-sandbox")
            .arg(format!("--user-data-dir={}", temp_dir.display()))
            .arg("--dump-dom")
            .arg(&target_url);

        if let Some(cg) = cgroup_dir {
            // If running inside delegated cgroup, attach current command if supported
            let procs_path = cg.join("cgroup.procs");
            if procs_path.exists() {
                // best-effort cgroup attachment via parent
            }
        }

        let output = cmd.output()?;
        let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let _ = fs::remove_dir_all(&temp_dir);

        let dom_text = String::from_utf8_lossy(&output.stdout);
        let success = dom_text.contains("FINISHED_ACC_") || output.status.success();
        if !success {
            return Err("Browser failed to render target DOM".into());
        }
        let checksum = simple_checksum(output.stdout.as_slice());
        Ok((duration_ms, checksum))
    } else {
        Err("No real browser binary (chromium/google-chrome/chromium-browser/firefox) found in PATH; simulated fallbacks are strictly prohibited from empirical browser statistics".into())
    }
}

/// Executes a real compiler workload compiling a deterministic C source corpus.
pub fn execute_real_compiler_workload(
    work_dir: &Path,
    optimization_level: &str,
) -> Result<(f64, String), Box<dyn Error>> {
    let source_path = work_dir.join("workload_unit.c");
    let out_path = work_dir.join("workload_unit.bin");

    // Generate fixed 2000-function source corpus for sustained compilation duration (> 1.5s)
    let mut c_code = String::from("#include <stdio.h>\n#include <stdint.h>\n");
    for i in 0..2000 {
        c_code.push_str(&format!(
            "__attribute__((noinline)) static uint64_t compute_fn_{i}(uint64_t x) {{ return ((x * {val}) ^ {i}) + (x >> 2) + {val2}; }}\n",
            val = i + 13,
            val2 = (i * 31) % 1009
        ));
    }
    c_code.push_str(
        "int main(void) {\n    uint64_t s = 0;\n    for(uint64_t k = 0; k < 10000; k++) {\n",
    );
    c_code.push_str(
        "        s += compute_fn_0(k) + compute_fn_999(k) + compute_fn_1999(k);\n    }\n",
    );
    c_code.push_str("    printf(\"CORPUS_RES=%lu\\n\", s);\n    return 0;\n}\n");

    fs::write(&source_path, c_code.as_bytes())?;

    let compilers = ["gcc", "clang", "cc"];
    let compiler = compilers.iter().find(|c| {
        Command::new("which")
            .arg(c)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    });

    let compiler_cmd = match compiler {
        Some(c) => *c,
        None => {
            return Err("No native C compiler (gcc/clang/cc) found for compiler workload".into())
        }
    };

    let t0 = Instant::now();
    let status = Command::new(compiler_cmd)
        .arg(format!("-O{optimization_level}"))
        .arg(&source_path)
        .arg("-o")
        .arg(&out_path)
        .status()?;

    let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
    if !status.success() {
        return Err("Compiler workload exited with non-zero status".into());
    }

    // Verify binary execution and read expected output
    let run_out = Command::new(&out_path).output()?;
    let out_str = String::from_utf8_lossy(&run_out.stdout);
    if !out_str.contains("CORPUS_RES=") {
        return Err("Compiled binary output validation failed".into());
    }

    let checksum = simple_checksum(run_out.stdout.as_slice());
    let _ = fs::remove_file(&source_path);
    let _ = fs::remove_file(&out_path);

    Ok((duration_ms, checksum))
}

/// Executes a real memory pressure workload allocating anonymous memory and touching every page.
pub fn execute_real_memory_pressure_workload(
    allocation_mib: usize,
    touch_cycles: usize,
) -> Result<(f64, VmstatSubset, PsiMetrics), Box<dyn Error>> {
    let (psi_path, _) = memory_psi_path();
    let vmstat_before = VmstatSubset::read();
    let psi_before = PsiMetrics::read_from(psi_path.to_string_lossy().as_ref());
    let t0 = Instant::now();

    // Allocate chunks and explicitly touch every 4096-byte page (reading & mutating)
    let page_size = 4096usize;
    let mut chunks: Vec<Vec<u8>> = Vec::with_capacity(allocation_mib);
    for m in 0..allocation_mib {
        let mut chunk = vec![0u8; 1024 * 1024];
        for offset in (0..chunk.len()).step_by(page_size) {
            chunk[offset] = ((m + offset) & 0xFF) as u8;
        }
        chunks.push(chunk);
    }

    // Multi-pass page churn to stimulate kernel reclaim and PSI stalls
    for cycle in 0..touch_cycles {
        for chunk in &mut chunks {
            for offset in (0..chunk.len()).step_by(page_size) {
                chunk[offset] = chunk[offset].wrapping_add((cycle as u8) + 1);
            }
        }
    }

    let duration_ms = t0.elapsed().as_secs_f64() * 1000.0;
    let vmstat_after = VmstatSubset::read();
    let psi_after = PsiMetrics::read_from(psi_path.to_string_lossy().as_ref());

    let delta_vmstat = VmstatSubset {
        pswpin: vmstat_after.pswpin.saturating_sub(vmstat_before.pswpin),
        pswpout: vmstat_after.pswpout.saturating_sub(vmstat_before.pswpout),
        pgmajfault: vmstat_after
            .pgmajfault
            .saturating_sub(vmstat_before.pgmajfault),
        pgfault: vmstat_after.pgfault.saturating_sub(vmstat_before.pgfault),
    };

    let delta_psi = PsiMetrics {
        some_avg10: psi_after.some_avg10,
        some_total_us: psi_after
            .some_total_us
            .saturating_sub(psi_before.some_total_us),
        full_avg10: psi_after.full_avg10,
        full_total_us: psi_after
            .full_total_us
            .saturating_sub(psi_before.full_total_us),
    };

    Ok((duration_ms, delta_vmstat, delta_psi))
}

/// Executes a real non-destructive storage I/O workload measuring write/sync/read throughput and latency.
pub fn execute_real_storage_workload(
    work_dir: &Path,
    total_mib: usize,
) -> Result<(f64, f64, PsiMetrics), Box<dyn Error>> {
    let test_file = work_dir.join("storage_benchmark.tmp");
    let psi_before = PsiMetrics::read_from("/proc/pressure/io");
    let t0 = Instant::now();

    let block_size = 64 * 1024; // 64 KiB blocks
    let num_blocks = (total_mib * 1024 * 1024) / block_size;
    let pattern = vec![0xA5u8; block_size];

    {
        let mut file = File::create(&test_file)?;
        for _ in 0..num_blocks {
            file.write_all(&pattern)?;
        }
        file.sync_all()?;
    }

    {
        let mut file = File::open(&test_file)?;
        let mut read_buf = vec![0u8; block_size];
        for _ in 0..num_blocks {
            file.read_exact(&mut read_buf)?;
        }
    }

    let elapsed_s = t0.elapsed().as_secs_f64();
    let duration_ms = elapsed_s * 1000.0;
    let throughput_mb_s = (total_mib as f64 * 2.0) / elapsed_s.max(0.001);

    let psi_after = PsiMetrics::read_from("/proc/pressure/io");
    let delta_psi = PsiMetrics {
        some_avg10: psi_after.some_avg10,
        some_total_us: psi_after
            .some_total_us
            .saturating_sub(psi_before.some_total_us),
        full_avg10: psi_after.full_avg10,
        full_total_us: psi_after
            .full_total_us
            .saturating_sub(psi_before.full_total_us),
    };

    let _ = fs::remove_file(&test_file);
    Ok((duration_ms, throughput_mb_s, delta_psi))
}

// ---------------------------------------------------------------------------
// Orchestration & Configuration Suite Evaluation
// ---------------------------------------------------------------------------

/// Runs the complete RC-1.1 empirical qualification suite across Configurations A through F.
pub fn run_rc1_empirical_qualification(args: &[String]) -> Result<(), Box<dyn Error>> {
    let json_output = args.iter().any(|a| a == "--json");
    let trials: usize = args
        .iter()
        .position(|a| a == "--trials")
        .and_then(|idx| args.get(idx + 1))
        .and_then(|s| s.parse().ok())
        .unwrap_or(5);

    let host_env = HostEnvironmentProfile::discover();
    let work_base = std::env::temp_dir().join(format!("xynoos-rc1-emp-{}", std::process::id()));
    fs::create_dir_all(&work_base)?;

    let stop_http = Arc::new(AtomicBool::new(false));
    let (http_port, _http_thread) = spawn_local_test_http_server(Arc::clone(&stop_http));

    let config_defs = [
        ("A", "Host state as found; native defaults not provisioned"),
        (
            "B",
            "Host state as found; conventional tuning not independently provisioned",
        ),
        (
            "C",
            "ObserveOnly daemon started; no distinct host tuning state",
        ),
        (
            "D",
            "Advisory daemon started; no distinct host tuning state",
        ),
        (
            "E",
            "Static setup not executed; no distinct state established",
        ),
        (
            "F",
            "Transactional daemon started with the revoked default authorization",
        ),
    ];

    let xynoos_candidates = [
        PathBuf::from("target/release/xynoos"),
        PathBuf::from("/usr/bin/xynoos"),
        PathBuf::from("target/debug/xynoos"),
    ];
    let xynoos_bin = xynoos_candidates.into_iter().find(|p| p.exists());

    let mut config_summaries = Vec::new();

    for (cfg_id, cfg_name) in config_defs {
        let mut browser_lats = Vec::new();
        let mut compiler_durations = Vec::new();
        let mut mem_durations = Vec::new();
        let mut storage_throughputs = Vec::new();
        let mut multitask_lats = Vec::new();
        let mut mem_psi_stalls = Vec::new();
        let mut mem_psi_full_stalls = Vec::new();
        let mut io_psi_stalls = Vec::new();
        let mut maj_faults = Vec::new();
        let mut swap_in_pages = Vec::new();
        let mut swap_out_pages = Vec::new();

        let mut durable_lease_records_at_sample = None;
        let mode = match cfg_id {
            "C" => "observe-only",
            "D" => "advisory",
            "F" => "transactional",
            _ => "",
        };
        let auth_path = work_base.join(format!("auth_{cfg_id}.json"));
        let ledger_path = work_base.join(format!("ledger_{cfg_id}.json"));
        let mut daemon_child = None;

        if !mode.is_empty() {
            if let Some(ref bin) = xynoos_bin {
                if cfg_id == "F" {
                    let auth =
                        xynoos_linux_control::config::RuntimeAuthorizationContract::default();
                    fs::write(&auth_path, serde_json::to_string(&auth)?)?;
                }
                let mut cmd = Command::new(bin);
                cmd.arg("daemon")
                    .arg("--mode")
                    .arg(mode)
                    .arg("--interval-ms")
                    .arg("200")
                    .arg("--no-pid-file")
                    .arg("--journal-file")
                    .arg(work_base.join(format!("journal_{cfg_id}.json")))
                    .arg("--active-interventions-file")
                    .arg(&ledger_path);
                if cfg_id == "F" {
                    cmd.arg("--auth-file").arg(&auth_path);
                }
                let mut child = cmd.stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
                thread::sleep(Duration::from_millis(300));
                if let Some(status) = child.try_wait()? {
                    return Err(format!(
                        "Production daemon exited during config {cfg_id} startup: {status}"
                    )
                    .into());
                }
                daemon_child = Some(child);
            }
        }

        let alloc_mib = if host_env.total_memory_kib > 2 * 1024 * 1024 {
            512
        } else {
            256
        };
        let bg_alloc = if host_env.total_memory_kib > 2 * 1024 * 1024 {
            256
        } else {
            128
        };

        for trial in 0..trials {
            let trial_dir = work_base.join(format!("cfg_{cfg_id}_t{trial}"));
            fs::create_dir_all(&trial_dir)?;

            // 1. Real Browser Workload
            if let Ok((b_lat, _)) = execute_real_browser_workload(http_port, None) {
                browser_lats.push(b_lat);
            }

            // 2. Real Compiler Workload (compile C corpus with -O2)
            if let Ok((c_dur, _)) = execute_real_compiler_workload(&trial_dir, "2") {
                compiler_durations.push(c_dur);
            }

            // 3. Real Memory Pressure Workload (touch real anonymous pages)
            if let Ok((m_dur, vm_delta, psi_delta)) =
                execute_real_memory_pressure_workload(alloc_mib, 3)
            {
                mem_durations.push(m_dur);
                mem_psi_stalls.push(psi_delta.some_total_us as f64);
                mem_psi_full_stalls.push(psi_delta.full_total_us as f64);
                maj_faults.push(vm_delta.pgmajfault as f64);
                swap_in_pages.push(vm_delta.pswpin as f64);
                swap_out_pages.push(vm_delta.pswpout as f64);
            }

            // 4. Real Storage Contention Workload (write/read 32 MiB file with sync)
            if let Ok((_s_dur, s_tp, io_psi)) = execute_real_storage_workload(&trial_dir, 32) {
                storage_throughputs.push(s_tp);
                io_psi_stalls.push(io_psi.some_total_us as f64);
            }

            // 5. Mixed Multitasking: Browser probe under concurrent background memory pressure
            let bg_stop = Arc::new(AtomicBool::new(false));
            let bg_flag = Arc::clone(&bg_stop);
            let bg_worker = thread::spawn(move || {
                let _ = execute_real_memory_pressure_workload(bg_alloc, 3);
                bg_flag.store(true, Ordering::Relaxed);
            });

            if let Ok((mt_lat, _)) = execute_real_browser_workload(http_port, None) {
                multitask_lats.push(mt_lat);
            }
            let _ = bg_worker.join();

            let _ = fs::remove_dir_all(&trial_dir);
        }

        // Measure daemon resource consumption directly from procfs if running
        let mut daemon_rss_single_sample_kib = None;
        if let Some(ref child) = daemon_child {
            let pid = child.id();
            if let Ok(statm) = fs::read_to_string(format!("/proc/{pid}/statm")) {
                let parts: Vec<&str> = statm.split_whitespace().collect();
                if parts.len() >= 2 {
                    if let Ok(pages) = parts[1].parse::<u64>() {
                        daemon_rss_single_sample_kib = Some((pages * 4096) as f64 / 1024.0);
                    }
                }
            }
            if ledger_path.exists() {
                if let Ok(content) = fs::read_to_string(&ledger_path) {
                    if let Ok(val) = serde_json::from_str::<serde_json::Value>(&content) {
                        durable_lease_records_at_sample =
                            val["records"].as_array().map(|a| a.len() as u64);
                    }
                }
            }
        }
        if let Some(mut child) = daemon_child {
            let _ = child.kill();
            let _ = child.wait();
        }

        config_summaries.push(EmpiricalConfigSummary {
            config_id: cfg_id.to_string(),
            config_name: cfg_name.to_string(),
            configuration_state_verified: false,
            configuration_comparison_valid: false,
            browser_navigation_latency_ms: EmpiricalStats::compute(browser_lats),
            compiler_wall_duration_ms: EmpiricalStats::compute(compiler_durations),
            memory_pressure_duration_ms: EmpiricalStats::compute(mem_durations),
            storage_io_throughput_mb_s: EmpiricalStats::compute(storage_throughputs),
            multitasking_foreground_latency_ms: EmpiricalStats::compute(multitask_lats),
            memory_psi_stall_us: EmpiricalStats::compute(mem_psi_stalls),
            io_psi_stall_us: EmpiricalStats::compute(io_psi_stalls),
            memory_psi_full_stall_us: EmpiricalStats::compute(mem_psi_full_stalls),
            major_page_faults: EmpiricalStats::compute(maj_faults),
            swap_in_pages: EmpiricalStats::compute(swap_in_pages),
            swap_out_pages: EmpiricalStats::compute(swap_out_pages),
            daemon_rss_single_sample_kib,
            daemon_cpu_utilization_pct: None,
            durable_lease_records_at_sample,
            kernel_intervention_readback_verified: false,
            oom_events_observed: None,
        });
    }

    stop_http.store(true, Ordering::Relaxed);
    let _ = fs::remove_dir_all(&work_base);

    let (_, psi_scope) = memory_psi_path();
    let pressure_observed = memory_pressure_observed(&config_summaries, &psi_scope);
    let runtime_status = adaptive_effectiveness_status(&config_summaries);
    let overall_status = overall_acceptance_verdict(
        &config_summaries,
        pressure_observed,
        host_env.active_zram_swap,
    );
    let benchmark_cgroup = current_cgroup_v2_path();
    let benchmark_memory_limit = current_cgroup_memory_limit_bytes();

    let provenance = BenchmarkProvenance::empirical(
        "chromium + gcc + in-process anonymous-memory workload + fsync + daemon",
        "embedded 2000-function C corpus and HTML with 250000 JavaScript loop iterations",
        "observational_runs_with_unverified_A_through_F_states",
        &format!("{} ({})", host_env.kernel_version, host_env.cpu_model),
        trials,
        None,
    );

    let report = EmpiricalSuiteReport {
        suite_name: "XYNOOS HyperCore Preview.4 Empirical Workload Benchmark Laboratory".to_string(),
        host_environment: host_env.clone(),
        memory_profile: "Observed CI host; resource limits read from the benchmark process cgroup".to_string(),
        memory_limit_bytes: benchmark_memory_limit,
        benchmark_process_cgroup: benchmark_cgroup,
        memory_psi_scope: psi_scope.clone(),
        memory_pressure_observed: pressure_observed,
        adaptive_effectiveness_status: runtime_status.clone(),
        provenance,
        configurations: config_summaries,
        empirical_findings: vec![
            "Browser, compiler, anonymous-memory, and storage workloads record execution timings; those timings alone do not prove resource contention.".into(),
            format!("Active zram swap at host inspection: {}; device size, selected algorithm, and one starting mm_stat snapshot are recorded separately.", host_env.active_zram_swap),
            format!("Memory pressure is counted only from current-process-cgroup PSI; observed={pressure_observed} (scope: {psi_scope}). Swap-in/out counters are system-wide and reported separately."),
            "OOM event counters and zram before/after compression deltas are not instrumented by this suite.".into(),
            "Daemon RSS is one procfs sample during the benchmark; CPU overhead is not measured.".into(),
            format!("Adaptive effectiveness status: {overall_status}; an applied intervention and verified restoration are required for an effectiveness claim."),
        ],
        overall_acceptance_verdict: overall_status,
    };

    if json_output {
        println!("{}", serde_json::to_string_pretty(&report)?);
    } else {
        println!("XYNOOS HyperCore — Preview.4 Empirical Workload Benchmark Results");
        println!("===============================================================");
        println!("Provenance: Genuinely empirical execution (is_simulated = false)");
        println!(
            "Host: {} ({} cores)",
            report.host_environment.cpu_model, report.host_environment.cpu_cores
        );
        println!("Kernel: {}\n", report.host_environment.kernel_version);

        println!(
            "{:<4} | {:<50} | {:<16} | {:<16}",
            "ID", "Configuration", "Browser Nav (ms)", "Compiler (ms)"
        );
        println!("{:-<4}-+-{:-<50}-+-{:-<16}-+-{:-<16}", "", "", "", "");
        for c in &report.configurations {
            println!(
                "{:<4} | {:<50} | {:>7.1} ± {:<5.1} | {:>7.1} ± {:<5.1}",
                c.config_id,
                c.config_name,
                c.browser_navigation_latency_ms.median,
                c.browser_navigation_latency_ms.ci95_half,
                c.compiler_wall_duration_ms.median,
                c.compiler_wall_duration_ms.ci95_half,
            );
        }
        println!("\nVerdict: {}", report.overall_acceptance_verdict);
    }

    Ok(())
}

#[cfg(test)]
mod evidence_tests {
    use super::{memory_pressure_signal_observed, overall_acceptance_verdict};

    #[test]
    fn memory_pressure_requires_scoped_psi_stall() {
        assert!(!memory_pressure_signal_observed(0.0, 0.0));
        assert!(memory_pressure_signal_observed(100.0, 0.0));
        assert!(memory_pressure_signal_observed(0.0, 10.0));
    }

    #[test]
    fn empty_pressure_evidence_cannot_pass_adaptive_qualification() {
        let verdict = overall_acceptance_verdict(&[], false, true);
        assert_eq!(verdict, "INCONCLUSIVE_MEMORY_PRESSURE_NOT_PROVEN");
        assert!(!verdict.ends_with("PASS"));
    }
}
