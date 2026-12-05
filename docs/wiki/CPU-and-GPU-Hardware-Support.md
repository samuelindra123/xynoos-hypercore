# CPU and GPU Hardware Support

**Experimental preview.** Physical N5000 performance gains, complete GPU support and production readiness are **not verified**. Signed native APT Preview.3 (`0.1.0~preview.3-1`) is available for Debian 13 amd64; its public signature/hash chain and disposable package-name install were verified. Preview.4 publication remains owner-gated under [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36). The GitHub Wiki is not initialized; maintained `docs/wiki/` pages are source files, not published pages ([#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37)).

Distribution architecture is **amd64 only**. Baseline x86-64 code generation avoids native CPU flags. This does not certify every x86 CPU, kernel or driver.

PressureIQ can inspect CPU topology/cpufreq/governor identities, selected throttle counters, DRM/PCI identity, Intel frequency paths, AMD busy/VRAM paths, thermal/hwmon and power sensors when exposed. Intel GPU utilization is not invented from unsupported counters. NVIDIA NVML/i915 PMU collectors are not implemented; other vendors and shared-memory ownership are not universally supported.

**CI tested:** fixtures and missing/error cases. **Physical N5000/UHD 605:** pending independent acceptance. **All GPU vendors:** not supported as a claim. No clocks, fans or governors are written. See [hardware protocol](https://github.com/samuelindra123/xynoos-hypercore/blob/main/docs/debian/HARDWARE.md).
