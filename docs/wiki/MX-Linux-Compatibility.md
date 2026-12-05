# MX Linux Compatibility

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

**NOT TESTED physically** for the new Debian/APT channel. Debian compatibility does not automatically certify an MX release, desktop, custom kernel or repositories.

Use [MX guidance](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/debian/MX-LINUX.md) and [hardware acceptance](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/debian/HARDWARE.md). Record `/etc/os-release`, architecture, kernel, libc and dependency resolution. Never force incompatible dependencies or disable repository signatures. Debian 12 and 13 disposable package lifecycle evidence is cloud CI, not MX certification. Init-system independence follows from the on-demand package having no daemon/service activation; it is not universal MX support.
