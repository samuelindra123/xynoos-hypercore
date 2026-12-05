# Releases and Updates

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

Use the [release history](https://github.com/samuelindra123/xynoos-hypercore/releases) and inspect prerelease labels, exact source SHA and workflow URL. Standalone v0.1.0-preview.1–3 are existing releases; a Debian-prefixed prerelease is a separate delivery with its actual Debian version. Never overwrite a tag or release asset.

After the signed repository is verified/configured, ordinary APT refresh and upgrade manage updates. A package does not silently rewrite user configuration or self-update through the standalone manager. Repository metadata expires after 30 days and is renewed weekly by a protected workflow; missed expiry causes refusal until signed renewal. Stable rollout and key rotation need separate review (#36 and maintenance follow-ups).
