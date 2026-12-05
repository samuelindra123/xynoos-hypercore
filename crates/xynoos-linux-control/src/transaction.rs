//! A temporary memory.low transaction. The backend must represent a disposable,
//! isolated target and return a stable identity. No operation is atomic with other writers.
use crate::{validate_telemetry, Action};
use serde::{Deserialize, Serialize};
use std::{
    fs::File,
    io::{self, Read},
    os::{
        fd::{AsRawFd, FromRawFd},
        unix::fs::MetadataExt,
    },
    path::{Path, PathBuf},
    time::Instant,
};
use xynoos_pressureiq::{
    cgroup_pressure::{CgroupIdentity, CgroupTelemetryFile, CgroupTelemetrySource},
    system::SystemSnapshot,
    Error,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
pub struct Identity {
    pub device: u64,
    pub inode: u64,
    pub control_inode: u64,
    #[serde(default)]
    pub mount_id: Option<u64>,
}

impl Identity {
    pub const fn new(device: u64, inode: u64, control_inode: u64) -> Self {
        Self {
            device,
            inode,
            control_inode,
            mount_id: None,
        }
    }
}

/// Implementations must confine operations to one disposable target.
pub trait Backend {
    fn identity(&mut self) -> Result<Identity, String>;
    /// Return the cgroup identity plus the inode of the specific control used by `action`.
    /// Backends that cannot inspect per-control identity retain their legacy identity; the
    /// production cgroup backend overrides this so journals bind to the actual control file.
    fn identity_for(&mut self, _action: Action) -> Result<Identity, String> {
        self.identity()
    }
    fn read_low(&mut self) -> Result<u64, String>;
    /// Read live usage from the exact target represented by this backend.
    /// Implementations without a trustworthy target-scoped source must fail closed.
    fn read_current_bytes(&mut self) -> Result<u64, String> {
        Err("target memory.current not implemented".into())
    }
    fn write_low(&mut self, value: u64) -> Result<(), String>;

    fn read_high(&mut self) -> Result<u64, String> {
        Err("read_high not implemented".into())
    }
    fn write_high(&mut self, _value: u64) -> Result<(), String> {
        Err("write_high not implemented".into())
    }
    fn read_max(&mut self) -> Result<u64, String> {
        Err("read_max not implemented".into())
    }
    fn write_max(&mut self, _value: u64) -> Result<(), String> {
        Err("write_max not implemented".into())
    }

    fn read_control(&mut self, action: Action) -> Result<u64, String> {
        match action {
            Action::MemoryLow { .. } => self.read_low(),
            Action::MemoryHigh { .. } => self.read_high(),
            Action::MemoryMax { .. } => self.read_max(),
        }
    }

    fn write_control(&mut self, action: Action, value: u64) -> Result<(), String> {
        match action {
            Action::MemoryLow { .. } => self.write_low(value),
            Action::MemoryHigh { .. } => self.write_high(value),
            Action::MemoryMax { .. } => self.write_max(value),
        }
    }
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub enum Outcome {
    Restored,
    Declined,
    Conflict,
    ApplyFailed,
    VerificationFailed,
    RollbackFailed,
}
#[derive(Debug, Serialize)]
pub struct TransactionReport {
    pub outcome: Outcome,
    pub original: Option<u64>,
    pub requested: u64,
    pub identity: Option<Identity>,
    pub events: Vec<String>,
}

/// Apply temporarily and restore before returning. A conflict never triggers a blind
/// rollback. Even identity/value checks cannot close the kernel's check/write race.
pub fn run<B: Backend + ?Sized>(
    backend: &mut B,
    snapshot: &SystemSnapshot,
    action: Action,
    authorized: bool,
) -> TransactionReport {
    let bytes = action.bytes();
    let mut report = TransactionReport {
        outcome: Outcome::Declined,
        original: None,
        requested: bytes,
        identity: None,
        events: Vec::new(),
    };
    if !authorized {
        report.events.push("explicit authorization required".into());
        return report;
    }
    if let Err(e) = validate_telemetry(snapshot, Instant::now(), action) {
        report.events.push(e);
        return report;
    }
    let id = match backend.identity_for(action) {
        Ok(v) => v,
        Err(e) => {
            report.events.push(e);
            return report;
        }
    };
    report.identity = Some(id);
    let original = match backend.read_control(action) {
        Ok(v) => v,
        Err(e) => {
            report.events.push(e);
            return report;
        }
    };
    report.original = Some(original);
    if let Err(e) = check(backend, id, action, original) {
        report.outcome = Outcome::Conflict;
        report.events.push(e);
        return report;
    }
    // Recheck freshness immediately before writing.
    if let Err(e) = validate_telemetry(snapshot, Instant::now(), action) {
        report.events.push(e);
        return report;
    }
    if original == bytes {
        report.outcome = Outcome::Restored;
        report
            .events
            .push("already at requested value; no write".into());
        return report;
    }
    let applied = backend.write_control(action, bytes);
    if let Err(e) = &applied {
        report.events.push(format!("apply failed: {e}"));
    }
    let verification = check(backend, id, action, bytes);
    if let Err(e) = &verification {
        report.events.push(format!("verification: {e}"));
    }
    if verification.is_err() {
        // A failed/partial write may have left the original value. Otherwise it is
        // ambiguous and must not be overwritten as though it were ours.
        if check(backend, id, action, original).is_ok() {
            report.outcome = if applied.is_err() {
                Outcome::ApplyFailed
            } else {
                Outcome::VerificationFailed
            };
            report.events.push("original state verified".into());
        } else {
            report.outcome = Outcome::Conflict;
            report
                .events
                .push("state ambiguous; rollback skipped".into());
        }
        return report;
    }
    // Revalidate immediately before restoring; never intentionally overwrite a known change.
    if let Err(e) = check(backend, id, action, bytes) {
        report.outcome = Outcome::Conflict;
        report.events.push(e);
        return report;
    }
    if let Err(e) = backend.write_control(action, original) {
        report.outcome = Outcome::RollbackFailed;
        report.events.push(format!("rollback write: {e}"));
        return report;
    }
    if let Err(e) = check(backend, id, action, original) {
        report.outcome = Outcome::RollbackFailed;
        report.events.push(format!("rollback verification: {e}"));
        return report;
    }
    report.outcome = if applied.is_err() {
        Outcome::ApplyFailed
    } else {
        Outcome::Restored
    };
    report
        .events
        .push("original state verified after restore".into());
    report
}
pub fn check<B: Backend + ?Sized>(
    backend: &mut B,
    id: Identity,
    action: Action,
    value: u64,
) -> Result<(), String> {
    if backend.identity_for(action)? != id {
        return Err("target identity changed".into());
    }
    if backend.read_control(action)? != value {
        return Err(format!(
            "{} changed unexpectedly",
            action.control_filename()
        ));
    }
    Ok(())
}

/// Owns a freshly created empty cgroup under a caller-specified delegated parent.
/// The caller must ensure no other unprivileged controller uses this subtree.
pub struct DisposableCgroup {
    parent: File,
    dir: File,
    control: File,
    name: std::ffi::CString,
    id: Identity,
    cleanup_on_drop: bool,
}
impl DisposableCgroup {
    /// Creates an empty child only after authorization and ownership/delegation checks.
    /// A non-root effective uid is required; no elevation is attempted.
    pub fn create(parent: &Path, authorized: bool) -> Result<Self, String> {
        if !authorized {
            return Err("explicit authorization required".into());
        }
        // SAFETY: geteuid has no preconditions.
        let uid = unsafe { libc::geteuid() };
        if uid == 0 {
            return Err("root execution refused".into());
        }
        let parent = open_absolute_dir(parent)?;
        let meta = parent.metadata().map_err(|e| e.to_string())?;
        if meta.uid() != uid || meta.mode() & 0o022 != 0 {
            return Err(
                "parent must be exclusively owner-writable and owned by effective user".into(),
            );
        }
        let mut st = std::mem::MaybeUninit::<libc::statfs>::uninit();
        // SAFETY: valid file descriptor and writable statfs buffer.
        if unsafe { libc::fstatfs(parent.as_raw_fd(), st.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
        // SAFETY: successful fstatfs initialized st.
        if unsafe { st.assume_init() }.f_type as u64 != 0x6367_7270 {
            return Err("parent is not cgroup v2".into());
        }
        // parent is not the visible mount root: '..' must have same filesystem and different identity.
        let up = openat(
            parent.as_raw_fd(),
            c"..",
            libc::O_RDONLY | libc::O_DIRECTORY,
        )?;
        let um = up.metadata().map_err(|e| e.to_string())?;
        if um.dev() != meta.dev() || um.ino() == meta.ino() {
            return Err("cgroup mount root refused".into());
        }
        let controllers = read_at(&parent, c"cgroup.subtree_control")?;
        if !controllers.split_whitespace().any(|v| v == "memory") {
            return Err("memory controller is not delegated to children".into());
        }
        let mut random = [0u8; 16];
        File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut random))
            .map_err(|e| e.to_string())?;
        let name = std::ffi::CString::new(format!(
            "xynoos-test-{}",
            random
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
        ))
        .unwrap();
        // SAFETY: valid directory descriptor and NUL-terminated single component.
        if unsafe { libc::mkdirat(parent.as_raw_fd(), name.as_ptr(), 0o700) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
        let dir = openat(
            parent.as_raw_fd(),
            &name,
            libc::O_RDONLY | libc::O_DIRECTORY,
        )
        .map_err(|e| {
            format!(
                "open created child {}: {e}; cleanup not attempted because identity is unknown",
                name.to_string_lossy()
            )
        })?;
        let created = dir.metadata().map_err(|e| {
            format!(
                "stat created child {}: {e}; cleanup not attempted because identity is unknown",
                name.to_string_lossy()
            )
        })?;
        let result = (|| {
            let dm = dir.metadata().map_err(|e| e.to_string())?;
            if dm.uid() != uid || dm.dev() != meta.dev() || dm.mode() & 0o022 != 0 {
                return Err("new cgroup ownership mismatch".into());
            }
            if !read_at(&dir, c"cgroup.procs")?.trim().is_empty() {
                return Err("new cgroup is not empty".into());
            }
            let control = openat(dir.as_raw_fd(), c"memory.low", libc::O_RDWR)?;
            let cm = control.metadata().map_err(|e| e.to_string())?;
            if cm.dev() != dm.dev() || cm.uid() != uid {
                return Err("control ownership or filesystem mismatch".into());
            }
            let id = Identity {
                device: dm.dev(),
                inode: dm.ino(),
                control_inode: cm.ino(),
                mount_id: crate::journal::cgroup2_mount_id(),
            };
            Ok(Self {
                parent: parent.try_clone().map_err(|e| e.to_string())?,
                dir,
                control,
                name: name.clone(),
                id,
                cleanup_on_drop: true,
            })
        })();
        if let Err(error) = result {
            let same = openat(
                parent.as_raw_fd(),
                &name,
                libc::O_RDONLY | libc::O_DIRECTORY,
            )
            .and_then(|f| f.metadata().map_err(|e| e.to_string()))
            .is_ok_and(|m| m.dev() == created.dev() && m.ino() == created.ino());
            if !same {
                return Err(format!(
                    "{error}; cleanup of {} skipped: identity changed or unavailable",
                    name.to_string_lossy()
                ));
            }
            // SAFETY: identity was checked; removal still races another writer.
            if unsafe { libc::unlinkat(parent.as_raw_fd(), name.as_ptr(), libc::AT_REMOVEDIR) } != 0
            {
                return Err(format!(
                    "{error}; cleanup of {} failed: {}",
                    name.to_string_lossy(),
                    io::Error::last_os_error()
                ));
            }
            return Err(error);
        }
        result
    }
}
impl DisposableCgroup {
    /// Remove the empty disposable target explicitly and report cleanup errors.
    pub fn cleanup(mut self) -> Result<(), String> {
        // A failed explicit cleanup must not be followed by an unreported retry in Drop.
        self.cleanup_on_drop = false;
        self.identity()?;
        // SAFETY: valid descriptor and name; kernel rejects populated groups.
        if unsafe {
            libc::unlinkat(
                self.parent.as_raw_fd(),
                self.name.as_ptr(),
                libc::AT_REMOVEDIR,
            )
        } != 0
        {
            return Err(io::Error::last_os_error().to_string());
        }
        Ok(())
    }
}
impl Backend for DisposableCgroup {
    fn identity(&mut self) -> Result<Identity, String> {
        let current = openat(
            self.parent.as_raw_fd(),
            &self.name,
            libc::O_RDONLY | libc::O_DIRECTORY,
        )?;
        let dm = current.metadata().map_err(|e| e.to_string())?;
        let control = openat(current.as_raw_fd(), c"memory.low", libc::O_RDONLY)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if !read_at(&current, c"cgroup.procs")?.trim().is_empty()
            || !read_at(&current, c"cgroup.stat")?
                .lines()
                .any(|l| l.trim() == "nr_descendants 0")
        {
            return Err("cgroup no longer empty or has descendants".into());
        }
        let id = Identity {
            device: dm.dev(),
            inode: dm.ino(),
            control_inode: cm.ino(),
            mount_id: crate::journal::cgroup2_mount_id(),
        };
        if id != self.id {
            return Err("cgroup identity changed".into());
        }
        Ok(id)
    }
    fn read_low(&mut self) -> Result<u64, String> {
        read_at(&self.dir, c"memory.low")?
            .trim()
            .parse()
            .map_err(|_| "invalid memory.low".into())
    }
    fn write_low(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let s = value.to_string();
        let n = self
            .control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }
    fn read_high(&mut self) -> Result<u64, String> {
        let text = read_at(&self.dir, c"memory.high")?;
        let trimmed = text.trim();
        if trimmed == "max" {
            Ok(u64::MAX)
        } else {
            trimmed.parse().map_err(|_| "invalid memory.high".into())
        }
    }
    fn write_high(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let control = openat(self.dir.as_raw_fd(), c"memory.high", libc::O_RDWR)?;
        let s = if value == u64::MAX {
            "max".to_string()
        } else {
            value.to_string()
        };
        let n = control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }
    fn read_max(&mut self) -> Result<u64, String> {
        let text = read_at(&self.dir, c"memory.max")?;
        let trimmed = text.trim();
        if trimmed == "max" {
            Ok(u64::MAX)
        } else {
            trimmed.parse().map_err(|_| "invalid memory.max".into())
        }
    }
    fn write_max(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let control = openat(self.dir.as_raw_fd(), c"memory.max", libc::O_RDWR)?;
        let s = if value == u64::MAX {
            "max".to_string()
        } else {
            value.to_string()
        };
        let n = control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }
}
impl Drop for DisposableCgroup {
    fn drop(&mut self) {
        if !self.cleanup_on_drop {
            return;
        }
        // Do not deliberately remove a replacement target. The final check/removal is not atomic.
        if self.identity().is_err() {
            return;
        }
        // SAFETY: removal fails for a populated cgroup.
        unsafe {
            libc::unlinkat(
                self.parent.as_raw_fd(),
                self.name.as_ptr(),
                libc::AT_REMOVEDIR,
            );
        }
    }
}
fn openat(fd: i32, name: &std::ffi::CStr, flags: i32) -> Result<File, String> {
    // SAFETY: valid C string; O_NOFOLLOW prevents final symlink traversal.
    let raw = unsafe {
        libc::openat(
            fd,
            name.as_ptr(),
            flags | libc::O_CLOEXEC | libc::O_NOFOLLOW,
        )
    };
    if raw < 0 {
        Err(io::Error::last_os_error().to_string())
    } else {
        // SAFETY: openat returned a new owned descriptor.
        Ok(unsafe { File::from_raw_fd(raw) })
    }
}
fn open_absolute_dir(path: &Path) -> Result<File, String> {
    use std::os::unix::ffi::OsStrExt;
    if !path.is_absolute() {
        return Err("parent must be absolute".into());
    }
    let mut dir = openat(libc::AT_FDCWD, c"/", libc::O_RDONLY | libc::O_DIRECTORY)?;
    for component in path.components().skip(1) {
        let std::path::Component::Normal(name) = component else {
            return Err("unsafe parent path".into());
        };
        let name = std::ffi::CString::new(name.as_bytes()).map_err(|_| "invalid parent path")?;
        dir = openat(dir.as_raw_fd(), &name, libc::O_RDONLY | libc::O_DIRECTORY)?;
    }
    Ok(dir)
}
fn read_at(dir: &File, name: &std::ffi::CStr) -> Result<String, String> {
    read_at_bounded(dir, name, 4096)
}
fn read_at_bounded(dir: &File, name: &std::ffi::CStr, max_bytes: u64) -> Result<String, String> {
    let f = openat(dir.as_raw_fd(), name, libc::O_RDONLY)?;
    let mut s = String::new();
    f.take(max_bytes.saturating_add(1))
        .read_to_string(&mut s)
        .map_err(|e| e.to_string())?;
    if s.len() as u64 > max_bytes {
        return Err("control read too large".into());
    }
    Ok(s)
}

/// Explicitly authorized backend bound to an existing delegated non-root workload cgroup.
/// Unlike `DisposableCgroup`, processes may execute inside this cgroup while a bounded
/// `SustainedLease` protects foreground latency or throttles background allocation.
pub struct WorkloadCgroup {
    parent: File,
    dir: File,
    name: std::ffi::CString,
    target_path: PathBuf,
    id: Identity,
}

impl WorkloadCgroup {
    pub fn open(target: &Path, authorized: bool) -> Result<Self, String> {
        use std::os::unix::ffi::OsStrExt;
        if !authorized {
            return Err("explicit authorization required".into());
        }
        // SAFETY: geteuid has no preconditions.
        let uid = unsafe { libc::geteuid() };
        if uid == 0 {
            return Err("root execution refused".into());
        }
        let parent_path = target
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .ok_or("target must have a parent directory")?;
        let name_os = target
            .file_name()
            .ok_or("target must have a directory name")?;
        let name_str = name_os.to_string_lossy();
        if name_str == "system.slice"
            || name_str == "user.slice"
            || name_str == "machine.slice"
            || name_str == "init.scope"
            || name_str == "-.slice"
            || name_str.ends_with(".mount")
            || name_str.ends_with(".swap")
            || name_str.ends_with(".automount")
        {
            return Err("system infrastructure cgroup targets are strictly prohibited".into());
        }
        let name = std::ffi::CString::new(name_os.as_bytes()).map_err(|_| "invalid target name")?;

        let parent = open_absolute_dir(parent_path)?;
        let dir = openat(
            parent.as_raw_fd(),
            &name,
            libc::O_RDONLY | libc::O_DIRECTORY,
        )?;
        let dm = dir.metadata().map_err(|e| e.to_string())?;
        if dm.uid() != uid || dm.mode() & 0o022 != 0 {
            return Err(
                "target cgroup must be exclusively owner-writable by effective user".into(),
            );
        }
        let mut st = std::mem::MaybeUninit::<libc::statfs>::uninit();
        // SAFETY: valid fd and writable statfs buffer.
        if unsafe { libc::fstatfs(dir.as_raw_fd(), st.as_mut_ptr()) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
        // SAFETY: fstatfs succeeded.
        if unsafe { st.assume_init() }.f_type as u64 != 0x6367_7270 {
            return Err("target is not cgroup v2".into());
        }
        let pm = parent.metadata().map_err(|e| e.to_string())?;
        if pm.dev() != dm.dev() || pm.ino() == dm.ino() {
            return Err("cgroup mount root refused".into());
        }
        let control = openat(dir.as_raw_fd(), c"memory.low", libc::O_RDWR)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if cm.dev() != dm.dev() || cm.uid() != uid {
            return Err("control ownership or filesystem mismatch".into());
        }
        Ok(Self {
            parent,
            dir,
            name,
            target_path: target.to_path_buf(),
            id: Identity {
                device: dm.dev(),
                inode: dm.ino(),
                control_inode: cm.ino(),
                mount_id: crate::journal::cgroup2_mount_id(),
            },
        })
    }

    pub fn read_current_bytes(&self) -> Result<u64, String> {
        read_at(&self.dir, c"memory.current")?
            .trim()
            .parse()
            .map_err(|_| "invalid memory.current".into())
    }

    fn validated_identity(&self) -> Result<Identity, String> {
        // Validate the retained descriptor still identifies the original cgroup.
        let retained_dm = self.dir.metadata().map_err(|e| e.to_string())?;
        if retained_dm.dev() != self.id.device || retained_dm.ino() != self.id.inode {
            return Err("workload cgroup retained handle invalidated".into());
        }

        // Reopen the final name relative to the retained parent descriptor to detect replacement.
        let current = openat(
            self.parent.as_raw_fd(),
            &self.name,
            libc::O_RDONLY | libc::O_DIRECTORY,
        )?;
        let dm = current.metadata().map_err(|e| e.to_string())?;
        if dm.dev() != self.id.device || dm.ino() != self.id.inode {
            return Err("workload cgroup directory replaced or unlinked (inode mismatch)".into());
        }

        let control = openat(current.as_raw_fd(), c"memory.low", libc::O_RDONLY)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if cm.ino() != self.id.control_inode {
            return Err("workload cgroup control file replaced (control inode mismatch)".into());
        }

        let cur_mount_id = crate::journal::cgroup2_mount_id();
        if self.id.mount_id.is_some() && cur_mount_id.is_some() && cur_mount_id != self.id.mount_id
        {
            return Err("workload cgroup mount ID changed".into());
        }

        let id = Identity {
            device: dm.dev(),
            inode: dm.ino(),
            control_inode: cm.ino(),
            mount_id: self.id.mount_id,
        };
        if id != self.id {
            return Err("workload cgroup identity changed".into());
        }
        Ok(id)
    }
}

impl Backend for WorkloadCgroup {
    fn identity(&mut self) -> Result<Identity, String> {
        self.validated_identity()
    }

    fn identity_for(&mut self, action: Action) -> Result<Identity, String> {
        let mut identity = self.validated_identity()?;
        let control = match action {
            Action::MemoryLow { .. } => c"memory.low",
            Action::MemoryHigh { .. } => c"memory.high",
            Action::MemoryMax { .. } => c"memory.max",
        };
        let file = openat(self.dir.as_raw_fd(), control, libc::O_RDONLY)?;
        let metadata = file.metadata().map_err(|error| error.to_string())?;
        if metadata.dev() != identity.device || metadata.ino() == 0 {
            return Err("control identity does not match the pinned cgroup".into());
        }
        identity.control_inode = metadata.ino();
        Ok(identity)
    }

    fn read_low(&mut self) -> Result<u64, String> {
        read_at(&self.dir, c"memory.low")?
            .trim()
            .parse()
            .map_err(|_| "invalid memory.low".into())
    }

    fn read_current_bytes(&mut self) -> Result<u64, String> {
        WorkloadCgroup::read_current_bytes(self)
    }

    fn write_low(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let control = openat(self.dir.as_raw_fd(), c"memory.low", libc::O_RDWR)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if cm.dev() != self.id.device || cm.ino() != self.id.control_inode {
            return Err("control inode mismatch before write".into());
        }
        let s = value.to_string();
        let n = control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }

    fn read_high(&mut self) -> Result<u64, String> {
        let text = read_at(&self.dir, c"memory.high")?;
        let trimmed = text.trim();
        if trimmed == "max" {
            Ok(u64::MAX)
        } else {
            trimmed.parse().map_err(|_| "invalid memory.high".into())
        }
    }

    fn write_high(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let control = openat(self.dir.as_raw_fd(), c"memory.high", libc::O_RDWR)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if cm.dev() != self.id.device {
            return Err("control device mismatch before write".into());
        }
        let s = if value == u64::MAX {
            "max".to_string()
        } else {
            value.to_string()
        };
        let n = control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }

    fn read_max(&mut self) -> Result<u64, String> {
        let text = read_at(&self.dir, c"memory.max")?;
        let trimmed = text.trim();
        if trimmed == "max" {
            Ok(u64::MAX)
        } else {
            trimmed.parse().map_err(|_| "invalid memory.max".into())
        }
    }

    fn write_max(&mut self, value: u64) -> Result<(), String> {
        use std::os::unix::fs::FileExt;
        let control = openat(self.dir.as_raw_fd(), c"memory.max", libc::O_RDWR)?;
        let cm = control.metadata().map_err(|e| e.to_string())?;
        if cm.dev() != self.id.device {
            return Err("control device mismatch before write".into());
        }
        let s = if value == u64::MAX {
            "max".to_string()
        } else {
            value.to_string()
        };
        let n = control
            .write_at(s.as_bytes(), 0)
            .map_err(|e| e.to_string())?;
        if n != s.len() {
            return Err("short control write".into());
        }
        Ok(())
    }
}

impl CgroupTelemetrySource for WorkloadCgroup {
    fn cgroup_path(&self) -> &Path {
        &self.target_path
    }

    fn cgroup_identity(&self) -> Result<CgroupIdentity, Error> {
        let identity = self.validated_identity().map_err(Error::Malformed)?;
        Ok(CgroupIdentity {
            path: self.target_path.clone(),
            device: identity.device,
            inode: identity.inode,
        })
    }

    fn read_cgroup_file(&self, file: CgroupTelemetryFile) -> Result<String, Error> {
        let name = match file {
            CgroupTelemetryFile::CpuPressure => c"cpu.pressure",
            CgroupTelemetryFile::MemoryPressure => c"memory.pressure",
            CgroupTelemetryFile::IoPressure => c"io.pressure",
            CgroupTelemetryFile::MemoryCurrent => c"memory.current",
            CgroupTelemetryFile::MemoryLow => c"memory.low",
            CgroupTelemetryFile::MemoryHigh => c"memory.high",
            CgroupTelemetryFile::MemoryMax => c"memory.max",
            CgroupTelemetryFile::MemorySwapCurrent => c"memory.swap.current",
            CgroupTelemetryFile::MemorySwapMax => c"memory.swap.max",
            CgroupTelemetryFile::MemoryStat => c"memory.stat",
            CgroupTelemetryFile::MemoryEvents => c"memory.events",
        };
        let before = self.validated_identity().map_err(Error::Malformed)?;
        let max_bytes = if matches!(
            file,
            CgroupTelemetryFile::MemoryStat | CgroupTelemetryFile::MemoryEvents
        ) {
            1_048_576
        } else {
            4096
        };
        let text = read_at_bounded(&self.dir, name, max_bytes).map_err(Error::Io)?;
        let after = self.validated_identity().map_err(Error::Malformed)?;
        if before != after {
            return Err(Error::Malformed(
                "workload cgroup identity changed during telemetry read".into(),
            ));
        }
        Ok(text)
    }
}

/// Sustained bounded cgroup control lease, distinct from `transaction::run` (which restores
/// immediately). Remains active until explicitly released and checks identity + conflict before restoring.
///
/// Can optionally bind to a durable on-disk `TransactionJournal` to guarantee crash recovery
/// across abrupt process termination (SIGKILL, crash, power loss).
#[derive(Debug)]
pub struct SustainedLease {
    identity: Identity,
    action: Action,
    original: u64,
    requested: u64,
    no_op: bool,
    released: bool,
    journal_path: Option<PathBuf>,
}

impl SustainedLease {
    /// Acquires an in-memory sustained lease without on-disk crash journaling.
    pub fn acquire<B: Backend + ?Sized>(
        backend: &mut B,
        snapshot: &SystemSnapshot,
        action: Action,
        authorized: bool,
    ) -> Result<Self, TransactionReport> {
        Self::acquire_internal(backend, snapshot, action, authorized, None)
    }

    /// Acquires a durable sustained lease that commits pre-mutation intent to disk
    /// before modifying the kernel cgroup control file.
    ///
    /// If writing the journal fails, kernel mutation is aborted fail-closed.
    pub fn acquire_durable<B: Backend + ?Sized>(
        backend: &mut B,
        snapshot: &SystemSnapshot,
        action: Action,
        authorized: bool,
        journal_path: &Path,
    ) -> Result<Self, TransactionReport> {
        Self::acquire_internal(
            backend,
            snapshot,
            action,
            authorized,
            Some(journal_path.to_path_buf()),
        )
    }

    fn acquire_internal<B: Backend + ?Sized>(
        backend: &mut B,
        snapshot: &SystemSnapshot,
        action: Action,
        authorized: bool,
        journal_path: Option<PathBuf>,
    ) -> Result<Self, TransactionReport> {
        let bytes = action.bytes();
        let mut report = TransactionReport {
            outcome: Outcome::Declined,
            original: None,
            requested: bytes,
            identity: None,
            events: Vec::new(),
        };
        if !authorized {
            report.events.push("explicit authorization required".into());
            return Err(report);
        }
        if let Some(ref path) = journal_path {
            if path.exists() {
                report.outcome = Outcome::ApplyFailed;
                report.events.push(format!(
                    "unresolved durable journal already exists at {}; refusing to replace it",
                    path.display()
                ));
                return Err(report);
            }
        }
        if let Err(e) = validate_telemetry(snapshot, Instant::now(), action) {
            report.events.push(e);
            return Err(report);
        }
        let id = match backend.identity_for(action) {
            Ok(v) => v,
            Err(e) => {
                report.events.push(e);
                return Err(report);
            }
        };
        report.identity = Some(id);
        let original = match backend.read_control(action) {
            Ok(v) => v,
            Err(e) => {
                report.events.push(e);
                return Err(report);
            }
        };
        report.original = Some(original);
        if let Err(e) = check(backend, id, action, original) {
            report.outcome = Outcome::Conflict;
            report.events.push(e);
            return Err(report);
        }
        if original == bytes {
            return Ok(Self {
                identity: id,
                action,
                original,
                requested: bytes,
                no_op: true,
                released: false,
                journal_path,
            });
        }

        // CRITICAL-01 INVARIANT:
        // Intent must be durably recorded to disk BEFORE mutating kernel state.
        // If journal persistence fails, abort immediately without touching the kernel.
        if let Some(ref j_path) = journal_path {
            let journal = crate::journal::TransactionJournal {
                schema_version: crate::journal::TransactionJournal::CURRENT_SCHEMA_VERSION,
                lease_id: format!(
                    "{}-{}-{}",
                    std::process::id(),
                    id.inode,
                    action.control_filename()
                ),
                timestamp_epoch_secs: std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0),
                boot_id: crate::journal::current_boot_id(),
                owner_uid: unsafe { libc::geteuid() },
                process_pid: std::process::id(),
                process_start_ticks: crate::journal::process_start_ticks(std::process::id()),
                authorized_root: None,
                identity: id,
                action,
                original_value: original,
                requested_value: bytes,
                status: crate::journal::LeasePhase::Prepared,
                integrity_crc: 0,
            };
            if let Err(e) = journal.persist(j_path) {
                report.outcome = Outcome::ApplyFailed;
                report
                    .events
                    .push(format!("durable journal persist failed (prepared): {e}"));
                return Err(report);
            }
        }

        if let Err(error) = backend.write_control(action, bytes) {
            report
                .events
                .push(format!("apply write reported an error: {error}"));
            match backend.read_control(action) {
                Ok(current) if current == original => {
                    report.outcome = Outcome::ApplyFailed;
                    if let Some(ref j_path) = journal_path {
                        let _ = crate::journal::TransactionJournal::cleanup(j_path);
                    }
                    return Err(report);
                }
                Ok(current) if current == bytes => {
                    // A write error can race with a successful kernel update. Continue only
                    // after the requested value is independently visible; the normal identity
                    // and value check below still runs before the lease is returned.
                }
                Ok(current) => {
                    report.outcome = Outcome::Conflict;
                    report.events.push(format!(
                        "apply readback is ambiguous ({current}); durable intent is preserved"
                    ));
                    return Err(report);
                }
                Err(read_error) => {
                    report.outcome = Outcome::Conflict;
                    report.events.push(format!(
                        "apply readback failed ({read_error}); durable intent is preserved"
                    ));
                    return Err(report);
                }
            }
        }

        if let Err(e) = check(backend, id, action, bytes) {
            report.events.push(format!("verification: {e}"));
            let is_orig = check(backend, id, action, original).is_ok();
            report.outcome = if is_orig {
                Outcome::VerificationFailed
            } else {
                Outcome::Conflict
            };
            if let Some(ref j_path) = journal_path {
                if is_orig {
                    let _ = crate::journal::TransactionJournal::cleanup(j_path);
                } else {
                    let conflict_journal = crate::journal::TransactionJournal {
                        schema_version: crate::journal::TransactionJournal::CURRENT_SCHEMA_VERSION,
                        lease_id: format!(
                            "{}-{}-{}",
                            std::process::id(),
                            id.inode,
                            action.control_filename()
                        ),
                        timestamp_epoch_secs: std::time::SystemTime::now()
                            .duration_since(std::time::UNIX_EPOCH)
                            .map(|d| d.as_secs())
                            .unwrap_or(0),
                        boot_id: crate::journal::current_boot_id(),
                        owner_uid: unsafe { libc::geteuid() },
                        process_pid: std::process::id(),
                        process_start_ticks: crate::journal::process_start_ticks(std::process::id()),
                        authorized_root: None,
                        identity: id,
                        action,
                        original_value: original,
                        requested_value: bytes,
                        status: crate::journal::LeasePhase::Conflict,
                        integrity_crc: 0,
                    };
                    let _ = conflict_journal.persist(j_path);
                }
            }
            return Err(report);
        }

        // Successfully applied and verified: transition journal state to Applied.
        if let Some(ref j_path) = journal_path {
            let applied_journal = crate::journal::TransactionJournal {
                schema_version: crate::journal::TransactionJournal::CURRENT_SCHEMA_VERSION,
                lease_id: format!(
                    "{}-{}-{}",
                    std::process::id(),
                    id.inode,
                    action.control_filename()
                ),
                timestamp_epoch_secs: std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0),
                boot_id: crate::journal::current_boot_id(),
                owner_uid: unsafe { libc::geteuid() },
                process_pid: std::process::id(),
                process_start_ticks: crate::journal::process_start_ticks(std::process::id()),
                authorized_root: None,
                identity: id,
                action,
                original_value: original,
                requested_value: bytes,
                status: crate::journal::LeasePhase::Applied,
                integrity_crc: 0,
            };
            if let Err(e) = applied_journal.persist(j_path) {
                report.outcome = Outcome::ApplyFailed;
                report
                    .events
                    .push(format!("durable journal persist failed (applied): {e}"));
                if check(backend, id, action, bytes).is_ok() {
                    if backend.write_control(action, original).is_ok()
                        && check(backend, id, action, original).is_ok()
                    {
                        report.events.push(
                            "original value restored and verified after journal failure".into(),
                        );
                        let _ = crate::journal::TransactionJournal::cleanup(j_path);
                    } else {
                        report.outcome = Outcome::RollbackFailed;
                        report.events.push(
                            "rollback after journal failure could not be verified; recovery state preserved"
                                .into(),
                        );
                    }
                } else {
                    report.outcome = Outcome::Conflict;
                    report.events.push(
                        "current control no longer matches the applied value; refusing rollback and preserving recovery state"
                            .into(),
                    );
                }
                return Err(report);
            }
        }

        Ok(Self {
            identity: id,
            action,
            original,
            requested: bytes,
            no_op: false,
            released: false,
            journal_path,
        })
    }

    pub fn identity(&self) -> Identity {
        self.identity
    }

    pub fn action(&self) -> Action {
        self.action
    }

    pub fn original(&self) -> u64 {
        self.original
    }

    pub fn requested(&self) -> u64 {
        self.requested
    }

    pub fn journal_path(&self) -> Option<&Path> {
        self.journal_path.as_deref()
    }

    pub fn release<B: Backend + ?Sized>(&mut self, backend: &mut B) -> TransactionReport {
        let mut report = TransactionReport {
            outcome: Outcome::Restored,
            original: Some(self.original),
            requested: self.requested,
            identity: Some(self.identity),
            events: Vec::new(),
        };
        if self.released {
            report.events.push("lease already released".into());
            return report;
        }
        if self.no_op {
            self.released = true;
            report.events.push("no-op lease released".into());
            if let Some(ref j_path) = self.journal_path {
                let _ = crate::journal::TransactionJournal::cleanup(j_path);
            }
            return report;
        }

        // Before restoration, record Restoring phase in journal
        if let Some(ref j_path) = self.journal_path {
            let restoring_journal = crate::journal::TransactionJournal {
                schema_version: crate::journal::TransactionJournal::CURRENT_SCHEMA_VERSION,
                lease_id: format!(
                    "{}-{}-{}",
                    std::process::id(),
                    self.identity.inode,
                    self.action.control_filename()
                ),
                timestamp_epoch_secs: std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs())
                    .unwrap_or(0),
                boot_id: crate::journal::current_boot_id(),
                owner_uid: unsafe { libc::geteuid() },
                process_pid: std::process::id(),
                process_start_ticks: crate::journal::process_start_ticks(std::process::id()),
                authorized_root: None,
                identity: self.identity,
                action: self.action,
                original_value: self.original,
                requested_value: self.requested,
                status: crate::journal::LeasePhase::Restoring,
                integrity_crc: 0,
            };
            if let Err(error) = restoring_journal.persist(j_path) {
                report.outcome = Outcome::RollbackFailed;
                report.events.push(format!(
                    "could not persist restoring state; refusing kernel rollback: {error}"
                ));
                return report;
            }
        }

        if let Err(e) = check(backend, self.identity, self.action, self.requested) {
            if check(backend, self.identity, self.action, self.original).is_ok() {
                report.events.push(
                    "baseline was already restored externally; verified without another write"
                        .into(),
                );
                self.released = true;
                if let Some(ref j_path) = self.journal_path {
                    let _ = crate::journal::TransactionJournal::cleanup(j_path);
                }
                return report;
            }
            report.outcome = Outcome::Conflict;
            report.events.push(format!("conflict before restore: {e}"));
            if let Some(ref j_path) = self.journal_path {
                let conflict_journal = crate::journal::TransactionJournal {
                    schema_version: crate::journal::TransactionJournal::CURRENT_SCHEMA_VERSION,
                    lease_id: format!(
                        "{}-{}-{}",
                        std::process::id(),
                        self.identity.inode,
                        self.action.control_filename()
                    ),
                    timestamp_epoch_secs: std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .map(|d| d.as_secs())
                        .unwrap_or(0),
                    boot_id: crate::journal::current_boot_id(),
                    owner_uid: unsafe { libc::geteuid() },
                    process_pid: std::process::id(),
                    process_start_ticks: crate::journal::process_start_ticks(std::process::id()),
                    authorized_root: None,
                    identity: self.identity,
                    action: self.action,
                    original_value: self.original,
                    requested_value: self.requested,
                    status: crate::journal::LeasePhase::Conflict,
                    integrity_crc: 0,
                };
                let _ = conflict_journal.persist(j_path);
            }
            return report;
        }

        if let Err(e) = backend.write_control(self.action, self.original) {
            report.outcome = Outcome::RollbackFailed;
            report.events.push(format!("rollback write: {e}"));
            return report;
        }
        if let Err(e) = check(backend, self.identity, self.action, self.original) {
            report.outcome = Outcome::RollbackFailed;
            report.events.push(format!("rollback verification: {e}"));
            return report;
        }

        report
            .events
            .push("sustained lease restored original control value".into());

        self.released = true;

        if let Some(ref j_path) = self.journal_path {
            let _ = crate::journal::TransactionJournal::cleanup(j_path);
        }
        report
    }
}

impl Drop for SustainedLease {
    fn drop(&mut self) {
        if !self.released && !self.no_op {
            let journal_notice = match &self.journal_path {
                Some(p) => format!("(durable crash journal persisted at: {})", p.display()),
                None => "(in-memory lease without durable crash journal: unreleased controls require manual or startup recovery)".to_string(),
            };
            eprintln!(
                "xynoos: WARNING - SustainedLease for {:?} dropped without explicit release (original: {}, requested: {}) {}",
                self.action, self.original, self.requested, journal_notice
            );
        }
    }
}
