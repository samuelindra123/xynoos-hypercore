# System Safety Model

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

The distributed package runs on demand, installs no daemon/maintainer service scripts, and does not alter kernel configuration, swap, ZRAM, CPU governors, GPU clocks or fans. Debian uses dpkg/APT authority; the standalone manager uses its own protected user directories.

Setup control preparation refuses absent implementations. The separate cgroup transaction backend is experimental and requires an exact, unrevoked target authorization; a supported CLI grant/delegation path and production effectiveness are not qualified (#141). PR #15 was closed without merging, so its proposed controller gates are not part of current main. Library traits are not sandboxes against hostile consumer code. The Debian package includes no service unit; do not treat historical service-launcher proposals as current installation behavior.

Do not infer physical crash recovery from simulation journals or unit tests. Read [package security](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/debian/SECURITY.md) and [historical audit](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/maintenance/HISTORICAL-PR-RESOLUTION.md).
