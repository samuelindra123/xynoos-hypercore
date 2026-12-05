# Debian packaging and reproducible builds

This is an upstream developer preview package, not an official Debian archive
package. The signed public release is Preview.3 (`0.1.0~preview.3-1`); current
main contains a Preview.4 source candidate that has not been published. CI
artifacts are unsigned and are not release files. See the current
[long-horizon qualification report](../reports/LONG-HORIZON-ADAPTIVE-RUNTIME-AND-PRODUCTION-READINESS-REPORT.md)
and the historical [packaging report](REPORT.md). Debian 12 Bookworm and Debian
13 Trixie amd64 lifecycle checks pass in disposable environments; physical
MX/N5000 acceptance remains separate. Only amd64 is declared. ARM, i386 and
other architectures are not qualified.

The current Cargo candidate is `xynoos-cli` version `0.1.0-preview.4`, with two
binary targets. Only `xynoos` is installed. Debian maps the prerelease to
`0.1.0~preview.4-1`, which sorts before `0.1.0`. This candidate is not a claim of
publication; a new signed publication still requires exact-candidate owner review
and approval under [Issue #36](https://github.com/samuelindra123/xynoos-hypercore/issues/36).
The Debian revision is packaging-specific; the upstream version is unchanged.
Future releases must update Cargo and changelog together. Do not reuse a
published version for different bytes.

The package uses source format 3.0 (quilt), debhelper-compat 13, standard
`dpkg-buildpackage`, `dh_shlibdeps`, `dh_gencontrol` and `dh_fixperms`. It installs
`/usr/bin/xynoos` (root:root 0755), documentation (0644) and a manual page.
No maintainer scripts, conffiles, triggers, daemon, desktop or shell files exist.
The amd64 package targets static musl and does not require a glibc runtime or
other shared-library package. CI rejects an ELF interpreter, shared library
dependency, or glibc symbol-version requirement. `${shlibs:Depends}` is retained
so any future dynamic dependency is resolved from the artifact.
Do not substitute guessed dependency versions. No Python, OpenSSL, Rust compiler,
Cargo, GPU library or systemd is required at runtime. The optional build feature
`debian-package` disables the embedded installer and automatic diagnostic saving.

The source uses `Option::is_none_or` (Rust 1.82). Locked dependencies declare
requirements at or below that level. Rust 1.82 tests and release builds passed in
CI and the manifests declare it. Bookworm's packaged Rust 1.63 cannot compile
this source or parse the v4 lockfile. A prior Trixie package failed on Bookworm
because Rust's prebuilt GNU standard library carried weak
`pidfd_spawnp`/`pidfd_getpid` references versioned `GLIBC_2.39`; a Bookworm link
sysroot and the older Rust 1.82.0 GNU toolchain retained those references. The
package job now builds for `x86_64-unknown-linux-musl` with the pinned upstream
Rust 1.82.0 toolchain and Trixie's `musl-tools`, producing a static binary with
no glibc ABI dependency. CI rejects dynamic dependencies and executes the
extracted and installed package on Bookworm and Trixie. This correction remains
unqualified until the current-head lifecycle passes. Do not replace the system
compiler or install rustup on the target desktop. CI also validates the 1.100.0
toolchain; the signed release workflow is untouched.

Sources: [Trixie rustc](https://packages.debian.org/trixie/rustc),
[Bookworm rustc](https://packages.debian.org/bookworm/rustc),
[Rust API](https://doc.rust-lang.org/core/option/enum.Option.html),
[Cargo lock formats](https://doc.rust-lang.org/cargo/CHANGELOG.html),
[Debian Policy 4.7.2](https://packages.debian.org/trixie/debian-policy),
[sbuild](https://manpages.debian.org/trixie/sbuild/sbuild.1.en.html),
[Cargo vendor](https://doc.rust-lang.org/cargo/commands/cargo-vendor.html).

## Source and license preparation

From a clean, committed checkout, with an exact toolchain and network available:

```sh
rustup run 1.100.0 python3 packaging/prepare.py /tmp/xynoos-source
```

Python 3.12+ and Cargo are required. The output directory must not exist and must
be outside the checkout. Preparation exports Git HEAD, runs `cargo vendor --locked
--versioned-dirs`, verifies the lock is unchanged, generates relative Cargo source
replacement configuration, dependency metadata and complete license notices, and
creates a deterministic `.orig.tar.xz`. Cargo checks registry checksums; validation
checks every vendor file again. No third-party source is committed to Git.
The source archive contains it all, including Cargo.lock and provenance.

The 15 registry crates have MIT alternatives, with Unicode-3.0 additionally
required for unicode-ident. The generator copies all LICENSE/COPYING/NOTICE/
COPYRIGHT files, records authors, versions, checksums and declared licenses, and
refuses unknown licenses or sources. It appends complete MIT license text per crate
to Debian copyright, adding Unicode terms where required. Those notices and the
Rust standard-library license notice are installed. Project code is GPL-3.0-only.
The package uses the upstream Rust toolchain distribution, so it does not emit a
Debian `Built-Using` reference to an unrelated Trixie rustc source package. This
is an upstream developer package, not a claim of Debian archive compliance.
Debian archive inclusion would need a separate source and license review and
typically packaged Rust dependencies through dh-cargo. Vendoring is an upstream
choice for exact dependency preservation. No cargo-deb or third-party build
plugin is needed.

## Isolated CI build

Heavy work runs only in `.github/workflows/debian-package.yml`. The build container
is pinned by OCI digest. Its privileged capability is confined to a disposable
GitHub runner so sbuild can create namespaces. No secrets, signing or publishing
permissions are granted. Source preparation happens before isolation; dependency
installation uses the fixed Debian and security snapshots `20261116T000000Z`,
including the updates suite. Archive signatures
remain mandatory. Historical expiry checks alone are disabled. This snapshot must
be deliberately refreshed for security updates; it is not a runtime repository.

`mmdebstrap` creates a clean Trixie build tarball with `musl-tools`. The exact
Rust 1.82.0 upstream toolchain and its `x86_64-unknown-linux-musl` standard
library are archived with normalized metadata, mounted into each sbuild root,
and identified by version output and SHA-256. sbuild unshare extracts the
Trixie root independently twice, builds with networking disabled, an empty
package-local CARGO_HOME, `--frozen`, generic x86-64 flags, remapped source paths
and no incremental cache. The target linker is `musl-gcc`; no host libc sysroot
is used. `dpkg-buildpackage` derives SOURCE_DATE_EPOCH from changelog. The Git
timestamp is recorded separately. No developer HOME, native CPU flags or host
compiler is used.

The CI container runs these commands through the checked-in script:

```sh
sbuild --chroot-mode=unshare --chroot=/srv/trixie-amd64.tar \
  --dist=trixie --arch=amd64 --no-enable-network --no-run-lintian \
  --build-dir=/out/first --build-path=/build/first /out/source/*.dsc
lintian --fail-on error,warning --show-overrides /out/first/*.deb /out/source/*.dsc
```

An operator can rebuild the downloaded `.dsc` using the same snapshot and tools.
Inside a disposable Trixie build environment with declared dependencies installed,
`dpkg-source -x PACKAGE.dsc` then `dpkg-buildpackage -b -us -uc` also works offline.
Do not use `-d` for a binary build; source preparation alone uses it because no
compiler is needed for that step. `nocheck` is supported by convention but CI does
not set it. No network fetch occurs in debian/rules.

Artifacts include `.deb`, `.buildinfo`, `.changes`, `.dsc`, original and Debian
source tarballs, full build logs, tool package list, build-root digest,
`provenance.json` and `SHA256SUMS`. A comparison failure fails CI and retains both
packages. Only the `.deb` bytes are compared; differing `.buildinfo` paths/dates
are expected. This bounded experiment does not establish reproducibility across
different compilers, snapshots or architectures. SHA256 proves consistency, not
authenticity. Retention is 30 days: archive the source and evidence before expiry.

## Troubleshooting

Missing vendor/source.json: run preparation; a raw checkout is intentionally not
a self-contained Debian source. Lock or vendor mismatch: stop and restore reviewed
inputs; never regenerate the lock during packaging. Old compiler: use the Trixie
builder; do not mix suites on the desktop. Namespace failure: use a disposable
runner supporting user namespaces, never weaken desktop kernel settings. Snapshot
failure: retry or deliberately update the pinned snapshot and repeat validation;
never silently fall back to live repositories. Inspect full logs for lintian or
build failures. The scoped overrides are `initial-upload-closes-no-bugs` (this
upstream package is not a Debian archive upload, and no Debian ITP exists) and
`shared-library-lacks-prerequisites` for `/usr/bin/xynoos`. Lintian treats this
static PIE as a shared object (see [Debian bug #1068304](https://bugs.debian.org/1068304));
the package artifact check independently requires no ELF interpreter,
`DT_NEEDED` entries, or GLIBC symbol versions. No other errors or warnings are
suppressed. Do not add overrides just to pass.
