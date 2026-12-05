# Physical hardware qualification

This historical Debian-facing pointer is retained because Debian package documentation
links to it. The controlling N5000 deployment and acceptance plan is
[N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md](../distribution/N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md).

## Current status — 2026-12-05

Physical acceptance on the Intel Pentium Silver N5000 / UHD Graphics 605 has **NOT
RUN**. The owner’s current host was inspected read-only. No package was installed,
no persistent service was activated, and no kernel, swap, ZRAM, THP, CPU, GPU, or
storage setting was changed. The current Preview.4 build is an unsigned,
unattested CI artifact and must not be installed as a release candidate. The public
signed APT package remains Preview.3; Preview.4 has not been published.

The package contains `/usr/bin/xynoos` and documentation. It does not contain
`xynoosd`, a service unit, or package lifecycle hooks. The CLI rejects
`continuous-adaptive` because the sustained production intervention path is not
integrated or qualified. `transactional` remains a CLI mode but is not approved
for physical deployment: a supported exact-target authorization flow and
production-path effectiveness evidence are still missing. Stage J in the canonical
runbook is **BLOCKED / DO NOT RUN**.

Do not use commands from superseded copies of this guide. In particular, do not
create cgroups under `/sys/fs/cgroup`, write control files directly, use force
rollback, or assume a packaged daemon service exists. Follow the canonical
runbook’s staged, owner-controlled procedure and stop at every stated gate.
