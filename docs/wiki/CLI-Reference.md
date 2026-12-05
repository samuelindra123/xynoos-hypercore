# CLI Reference

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

The `xynoos` product binary exposes `help`, `doctor`, `status`, `capabilities`, `diagnose` and `benchmark`. Use `--json`, `--no-color`, NO_COLOR or TERM=dumb where needed. `diagnose` accepts count 1–60 and interval 100–10000 ms with a bounded total duration. `benchmark` measures observer overhead, not application speedups.

`memory` collects two observations (interval 100–60000 ms), optionally replays bounded JSON with `--replay FILE`, and supports `--human`. Replay is not authenticated and cannot authorize control. `resources --json` reports hardware capabilities with an advisory AURA plan. `pressure`, `system` and `shadow` retain their research interfaces in [source/reference](https://github.com/samuelindra123/xynoos-hypercore/blob/main/crates/xynoos-cli/src/main.rs).

Debian builds refuse `update`, `rollback` and `uninstall` and direct the user to APT. The rootless standalone build routes those operations to its signed release manager. The historical `mvp` workspace from PR14 is not merged and is not an installed CLI promise. See the [manual page](https://github.com/samuelindra123/xynoos-hypercore/blob/main/debian/xynoos.1).
