# Package Distribution

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

The binary package remains `xynoos-hypercore`, architecture `amd64`. Current Debian version is `0.1.0~preview.3-1`, derived from Cargo `0.1.0-preview.3`. The tilde sorts before the final version. Debian revisions identify packaging changes; published bytes for a version must never be replaced.

The preview archive uses apt-ftparchive, dists/preview/main/binary-amd64 and pool/main/x/xynoos-hypercore. InRelease and Release.gpg sign Release; its SHA256 hashes bind Packages, Packages.gz and a version ledger; package records bind package bytes. By-hash indexes and old pool files are retained. New publication must advance the preview version. Stable and other architectures are not enabled.

Clean offline sbuild roots, reproducibility, lifecycle, provenance, scoped Cargo SBOM and artifact attestations gate each new publication. Preview.3 is signed and public; Preview.4 remains unpublished pending exact-candidate owner approval under #36. GitHub Releases remain immutable direct downloads; GitHub Packages is not used for Debian/APT. See [archive maintenance](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/distribution/MAINTENANCE.md).
