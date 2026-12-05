# Direct Debian Installation

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

The published Preview.3 package is available from the [GitHub release list](https://github.com/samuelindra123/xynoos-hypercore/releases), with the distinct Debian tag `debian/0.1.0-preview.3-1` for package `0.1.0~preview.3-1`. Existing `v0.1.0-preview.*` standalone releases are preserved and must not be mistaken for .deb releases.

Only the immutable Preview.3 release is published; Preview.4 CI artifacts remain unsigned review material, not authenticated releases. For a direct download, use the package, SHA256SUMS, provenance and attestation assets from the same release. Verify SHA256, then use `gh attestation verify` pinned to this repository, `.github/workflows/apt-publish.yml`, `refs/heads/main` and the exact source digest recorded in provenance. A checksum alongside a binary does not independently prove origin.

Install only a verified release asset using APT's local-file mode. The exact filename and trust commands are in [the installation guide](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/distribution/INSTALLATION.md). The .buildinfo/.changes files are attested checksum subjects, not OpenPGP-signed Debian archive uploads.
