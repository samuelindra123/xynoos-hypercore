# Known Limitations

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

- Signed APT Preview.3 is public; Preview.4 remains owner-gated for publication (#36).
- Actual Wiki publication awaits initialization/access (#37); docs/wiki sources are maintained in Git.
- amd64 only; stable channel and other architectures are not enabled.
- Debian 12/13 container tests are not physical MX/N5000 certification.
- Real historical-version upgrade testing needs two published Debian versions; current downgrade/upgrade fixtures share payload.
- GPU vendor coverage is partial and sensor/driver dependent; NVML/i915 PMU and writable GPU control are absent.
- No proven desktop-wide performance gain, physical N5000 improvement or production readiness.
- Replay and CRC32 are not authenticated provenance. Sequential telemetry is not atomic/host-complete.
- Adaptive effectiveness and the exact-target production runtime remain unqualified (#141); the cross-host telemetry and physical safety cases remain open (#17, #20).

See the [distribution report](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/distribution/REPORT.md) and [long-horizon qualification report](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/reports/LONG-HORIZON-ADAPTIVE-RUNTIME-AND-PRODUCTION-READINESS-REPORT.md) for current CI and publication classifications.

Follow-up acceptance: [real upgrades #41](https://github.com/samuelindra123/xynoos-hypercore/issues/41), [physical distribution #42](https://github.com/samuelindra123/xynoos-hypercore/issues/42), [archive operations #43](https://github.com/samuelindra123/xynoos-hypercore/issues/43), [future stable/architectures #44](https://github.com/samuelindra123/xynoos-hypercore/issues/44).
