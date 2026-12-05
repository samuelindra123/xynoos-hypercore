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
`xynoosd`, a service unit, or package lifecycle hooks. The source now exposes an
explicit experimental `continuous-adaptive` mode that requires an exact-target
grant and durable recovery state. It is not release-qualified or approved for
physical deployment. `transactional` is also not approved for physical deployment.
Stage J in the canonical runbook remains **BLOCKED / DO NOT RUN** pending hosted
production-path verification and owner-controlled physical acceptance.

Do not use commands from superseded copies of this guide. In particular, do not
create cgroups under `/sys/fs/cgroup`, write control files directly, use force
rollback, or assume a packaged daemon service exists. Follow the canonical
runbook’s staged, owner-controlled procedure and stop at every stated gate.
