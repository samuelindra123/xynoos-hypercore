# Quick Start

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

For an installed verified `xynoos` binary:

```sh
xynoos --version --json
xynoos doctor --json
xynoos status --json
xynoos memory --interval-ms 1000
xynoos resources --json
xynoos diagnose --count 2 --interval-ms 100 --json
```

Commands read visible Linux telemetry and provide experimental diagnosis/advice. Missing sensors remain unavailable. Read-only observation does not prove a cause or performance benefit. The Debian build emits diagnostic evidence on stdout; redirect it to a user-owned file if needed. The standalone build uses its private evidence manager. Research commands `pressure`, `system` and `shadow` remain available.
