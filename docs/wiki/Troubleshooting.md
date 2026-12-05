# Troubleshooting

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

APT key/Release 404 or 503: preserve the URL, timestamp, HTTP status and APT output; the Preview.3 archive is published, so treat a missing endpoint as a distribution failure and do not invent another source. NO_PUBKEY/BADSIG/expired metadata: stop, preserve the error and compare the independently approved fingerprint; never disable verification. Wrong architecture: only amd64 is published. Dependency failure: retain `apt-cache policy` and OS release; do not force libc changes.

Unexpected command version: run `type -a xynoos` and inspect `/usr/bin/xynoos` versus `~/.local/bin/xynoos`. The two managers use different files; PATH can select the other installation. Use explicit paths while migrating. Foreign executable links are refused by the standalone manager rather than overwritten. Debian CLI lifecycle commands deliberately direct you to APT.

Missing GPU/sysfs/PSI fields mean unavailable evidence, not zero usage. See [compatibility](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/COMPATIBILITY.md), [permission fixes](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/INSTALL.md) and [[Reporting Issues|Reporting-Issues]].
