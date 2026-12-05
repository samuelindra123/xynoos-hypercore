# MX Linux compatibility status

MX Linux is **not physically qualified**. The package’s Debian Bookworm and
Trixie amd64 lifecycle checks do not establish compatibility with MX releases,
SysVinit, XFCE, laptop hardware, or an owner’s existing configuration. Do not
claim MX support or performance improvement from those container checks.

The current public native APT release is the signed Debian 13 amd64 Preview.3
package, `0.1.0~preview.3-1`. The current source version Preview.4 is not
published. Unsigned CI artifacts are not installation candidates. Use the
[verified installation guide](../distribution/INSTALLATION.md) only for an
approved published version and follow the normal APT trust and package-manager
path. Do not install an artifact downloaded from an Actions run.

## Before any owner-approved MX evaluation

1. Record the exact MX release, kernel, architecture, CPU, GPU driver, libc,
   init system, available disk space, and existing package-manager state.
2. Follow the [physical acceptance runbook](../distribution/N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md)
   for artifact identity, read-only baseline capture, and rootless CLI review.
3. Preserve administrator-managed ZRAM, swap, sysctl, THP, EarlyOOM, CPU,
   graphics, and storage settings. Stop on package ownership conflicts or any
   unexpected service or global-state change.
4. Keep runtime mutation disabled. The exact-target adaptive authorization and
   production effectiveness path are not qualified.

Do not use `force-depends`, mix Debian suites, copy the executable out of APT
management, or install an unsigned CI artifact. Existing standalone installations
remain independently managed; inspect `type -a xynoos` and use an explicit path
instead of removing or overwriting a user installation.
