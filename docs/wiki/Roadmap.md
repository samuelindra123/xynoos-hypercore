# Roadmap

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

Current: read-only resource intelligence and signed standalone releases; signed Debian APT Preview.3 is publicly available and verified. Preview.4 is not published, and the Wiki source repository is not initialized. Use the current distribution report and installation guide for exact release status.

Next gates: owner review/publication of the exact Preview.4 candidate (#36); public two-version APT upgrade/downgrade (#41); physical Debian/MX N5000 acceptance (#42); archive renewal/retention/key-rotation drills (#43); exact-target production adaptive qualification (#141); cross-host telemetry and physical safety evidence (#17, #20); Wiki initialization (#37). Stable and additional architectures remain separate release gates (#44).

The experimental cgroup transaction backend is not a production-qualified automatic optimizer. Exact-target authorization/delegation and production-path effectiveness remain unqualified (#141); physical crash recovery is not established. The Debian package has no daemon executable or service unit. No delivery date or performance guarantee is implied.
