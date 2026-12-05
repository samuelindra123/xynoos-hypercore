# Performance Validation

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

No physical N5000 gain, general desktop speedup or production readiness is proven. Synthetic models, Codespaces tests and operator-supplied observations are distinct evidence classes. Read every result with its source SHA, environment, workload, control, sample count and measurement limits.

Owned compression experiments showed memory/CPU/time tradeoffs. The historical laptop study did not establish a repeatable acceptable benefit. Observer-overhead measurements measure collection cost, not application improvement. Replay is unauthenticated and cannot authorize physical operations.

Use the [physical acceptance runbook](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/distribution/N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md), [current qualification report](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/reports/LONG-HORIZON-ADAPTIVE-RUNTIME-AND-PRODUCTION-READINESS-REPORT.md), and [cross-host telemetry issue #20](https://github.com/samuelindra123/xynoos-hypercore/issues/20) for representative replication. Preserve raw counters, resets/errors, baseline/observe comparisons and regressions. Do not deliberately OOM the physical laptop.
