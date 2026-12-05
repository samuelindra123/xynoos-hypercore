# Installation

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

Two Debian channels are available: the signed native APT repository and immutable GitHub prereleases for direct .deb downloads. APT still downloads .deb files internally; manual .deb handling is unnecessary once the repository is configured.

Preview.3 is the currently published Debian package. Follow the exact fingerprint and package-name commands in the [verified installation guide](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/distribution/INSTALLATION.md). Preview.4 is not published. The independent signed standalone channel remains available in [INSTALL.md](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/INSTALL.md).

Follow [[Native APT Installation|Native-APT-Installation]] or [[Direct Debian Installation|Direct-Debian-Installation]]. Avoid running the standalone installer with sudo. See [[Upgrade and Uninstall|Upgrade-and-Uninstall]] for manager-specific commands.
