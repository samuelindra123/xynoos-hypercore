# Laporan Teknik: Efektivitas Runtime Adaptif, Distribusi, dan Kesiapan Rilis XYNOOS HyperCore

Tanggal audit: **2026-12-05**
Bahasa: Indonesia
Status produk: **Experimental preview; belum production-ready**

## Ringkasan keputusan

HyperCore berhasil mengukur tekanan memori nyata pada workload cgroup v2 terdelegasi di GitHub Actions, tetapi pengujian itu **bukan guest 4 GiB** dan tidak menyediakan konfigurasi A/B yang terverifikasi. Lease yang benar-benar mengubah kontrol cgroup dijalankan melalui helper benchmark, bukan jalur daemon produksi. Tidak ada bukti bahwa runtime adaptif produksi meningkatkan respons foreground atau mengungguli Linux yang telah dituning dengan benar. Milestone R dan stable 1.0 **belum boleh dimulai**.

Distribusi Debian mempunyai bukti yang lebih kuat: Preview.3 tersedia melalui APT bertanda tangan, metadata publik dan hash paket lolos verifikasi, dan workflow Debian disposable berhasil menginstal paket melalui nama APT. Preview.4 belum dipublikasikan. Artefak CI Preview.4 yang diuji dapat direproduksi pada dua root bersih, tetapi artefak itu tidak ditandatangani, tidak memiliki release attestation, dan bukan paket yang boleh dipasang.

Host N5000 diperiksa hanya secara baca. Tidak ada `sudo`, instalasi, layanan, stress test, reboot, atau perubahan kernel pada laptop. Penerimaan fisik tetap menunggu owner.

## A. Baseline repository yang benar-benar ditemukan

- Checkpoint historis yang disebut pengguna adalah `798ad0a8fcd8a3a163746c7b6a64528a2548789f`.
- Saat rekonsiliasi sesi ini, repository sudah lebih maju. `main` aktual di awal pekerjaan berada pada `a8338c588b92c3cca5e6945a0093b86a5670097d` (PR #149). Tidak ada rollback ke checkpoint historis.
- Source aplikasi dan paket yang diuji berada pada `9e6385db35a7c2065a9921702be8b47526f2b78e`. Semua workflow pascamerge pada commit itu selesai tanpa kegagalan; pemeriksaan utama ada di [status checks commit 9e6385d](https://github.com/samuelindra123/xynoos-hypercore/commit/9e6385db35a7c2065a9921702be8b47526f2b78e/checks).
- PR #153 kemudian terintegrasi ke `main` pada `950d26dab3c61e23ed017a810bcb3d2730b2738a`; [seluruh required post-merge checks lulus](https://github.com/samuelindra123/xynoos-hypercore/commit/950d26dab3c61e23ed017a810bcb3d2730b2738a/checks). PR #153 hanya mengubah dokumentasi/runbook dan pemeriksaan dokumen, bukan binary aplikasi.
- Lab terbaru berjalan pada PR head `96b5992c4ec428ba15999eac028088e62fd41646`; artifact merekam GitHub merge-ref `3f653d2715fb9e88ff073e5580e8128d4c10c965` dengan parent `9e6385d` dan PR head tersebut. Hasil itu menguji kode aplikasi yang sama dengan main `9e6385d`, disertai dokumentasi PR #153.

## B. Program dan tata kelola GitHub

PR berikut dibuat dari `main`, dibuka Ready for Review, lolos pemeriksaan head saat ini, dan digabungkan melalui squash merge biasa:

| PR | Perubahan | Integrasi |
| --- | --- | --- |
| [#149](https://github.com/samuelindra123/xynoos-hypercore/pull/149) | Memperbaiki parsing PID lock pada soak daemon | Sudah terintegrasi sebelum rekonsiliasi program ini; menjadi main `a8338c5` |
| [#150](https://github.com/samuelindra123/xynoos-hypercore/pull/150) | Setup plan mempertahankan semua mode THP teramati tanpa bukti workload | Main `9d443cdb8dc230173d3ce1f23c8948878881b8fc` |
| [#151](https://github.com/samuelindra123/xynoos-hypercore/pull/151) | Menghapus klaim efektivitas dari CI Milestone N yang memakai cost-model simulation | Main `6120d56c59333b34e62f15f99ab809aff6010a87` |
| [#152](https://github.com/samuelindra123/xynoos-hypercore/pull/152) | Menghindari instalasi Chromium Snap-backed yang gagal pada HTTP 408; memakai Chrome runner nyata dan gagal tertutup bila tidak tersedia | Main `9e6385db35a7c2065a9921702be8b47526f2b78e` |
| [#153](https://github.com/samuelindra123/xynoos-hypercore/pull/153) | Rekonsiliasi laporan distribusi, evidence fisik, runbook N5000 A–O, dan audit sumber Wiki | Main `950d26dab3c61e23ed017a810bcb3d2730b2738a` |

CI real-workload sempat gagal setelah #151 karena Ubuntu mengarahkan paket `chromium` ke Snap dan Snapcraft mengembalikan HTTP 408. PR #152 menghilangkan jalur Snap tersebut. RC-1.1 empirical job pada head PR #152 kemudian lulus di [run 47448222280](https://github.com/samuelindra123/xynoos-hypercore/actions/runs/47448222280); post-merge main seluruh workflow kembali lulus.

[PR #153](https://github.com/samuelindra123/xynoos-hypercore/pull/153) membawa rekonsiliasi dokumentasi, runbook fisik, laporan ini, dan audit CI untuk memastikan Stage A–O berasal dari runbook kanonis. PR itu telah squash-merged melalui protected PR dan required checks pascamerge pada `950d26d` lulus. Branch historis lain dibiarkan utuh.

## C. Rekonsiliasi bukti Preview.4 dan hasil historis

Workflow Milestone N sebelumnya memakai `xynoos-bench milestone-n-qualification`, yang secara eksplisit memberi `benchmark_type=cost_model_simulation`, `is_simulated=true`, tanpa executable workload atau identitas sumber. Workflow itu tetap menghitung improvement A–F, memeriksa target kinerja, lalu mencetak “ALL … ACCEPTANCE TARGETS PASSED”. Nilai tersebut adalah output model, bukan pengukuran aplikasi.

PR #151 mengganti label workflow/job dan validasi menjadi pemeriksaan provenance/schema saja. CI kini memeriksa bahwa output tetap dinyatakan simulasi, commit sumber cocok dengan workflow, dan tidak ada workload/intervensi nyata yang diklaim. CI tidak lagi menerima angka simulasi sebagai bukti performance atau effectiveness. PR #151 tidak menghapus output model; ia memisahkan regresi model dari kualifikasi empiris.

Klaim historis A–F, termasuk mediasi benchmark tertentu, tidak dipakai sebagai bukti bahwa HyperCore meningkatkan desktop, menyamai baseline Linux, atau memberi N5000 gain. Laporan dan matriks kesiapan lama telah diberi rekonsiliasi status agar klaim tersebut tidak tampil sebagai verdict aktif.

## D. Matriks work package

| Work package | Status | Temuan |
| --- | --- | --- |
| 0. Rekonsiliasi repository | **PASS** | Baseline live lebih maju daripada checkpoint 798ad; tidak ada kerja pengguna yang dibuang. Main dan refs GitHub diverifikasi. |
| 1. Audit bukti Preview.4 | **INCONCLUSIVE** | Sebagian telemetry nyata tersedia pada cgroup lab, tetapi A/B tidak terverifikasi dan tidak ada production-path effectiveness. |
| 2. Lab constrained memory | **INCONCLUSIVE** | Tekanan nyata terukur pada cgroup workload 384 MiB; tidak ada guest Linux 4 GiB yang dikualifikasi. |
| 3. Intervensi runtime produksi | **BLOCKED / NOT QUALIFIED** | Lease 40 trial dijalankan oleh benchmark helper; `production_path_used=false` untuk seluruh trial. |
| 4. Closed-loop effectiveness | **NOT QUALIFIED** | Tidak ada lease adaptif daemon produksi yang ditahan, dinilai melalui workload progress, lalu dilepas karena dampak efektif/tidak efektif. |
| 5. Metodologi benchmark | **INCONCLUSIVE** | Ada lima pengulangan dan workload nyata, tetapi status A/B tidak berbeda/terverifikasi sehingga perbandingan kausal tidak sah. |
| 6. Efektivitas dan safe defaults | **NOT DEMONSTRATED** | Tidak ada bukti bahwa F mengungguli Linux konvensional yang benar-benar dituning. Tidak ada klaim gain yang dipromosikan. |
| 7. Overhead dan soak | **PASS, TERBATAS** | Soak 15 menit hosted ObserveOnly saat tekanan rendah; tidak menguji intervensi atau soak bertekanan. |
| 8. Security/recovery regression | **PASS, TERBATAS** | CI crash recovery, cgroup, authorization, package, dan hardening lulus. Pemulihan intervensi daemon produksi tidak diuji karena jalur itu belum qualified. |
| 9. Identitas artefak/reproducibility | **PASS DALAM LINGKUP** | Dua paket Preview.4 dari root/path bersih identik. Artefak tetap unsigned, unattested, unpublished. |
| 10. Signing dan APT | **PASS UNTUK PREVIEW.3; OWNER_GATED UNTUK PREVIEW.4** | InRelease dan chain paket Preview.3 valid. Tidak ada workflow signing/publikasi Preview.4 yang dijalankan. |
| 11. Upgrade/downgrade publik | **BLOCKED** | Hanya satu versi `.deb` publik; fixture test bukan dua release historis. |
| 12. Distribusi lintas distro | **PARTIAL PASS** | Bookworm/Trixie amd64 lifecycle lulus. MX, Fedora, Arch, Alpine, Void, ARM, dan platform lain belum full-qualified. |
| 13. Persiapan fisik | **PASS READ-ONLY / OWNER_GATED** | Host dibaca tanpa perubahan. Tahapan owner ada di runbook kanonis. |
| 14. CLI/setup | **PARTIAL PASS** | Binary tepat-source lulus doctor, audit, plan, status, ObserveOnly dan Advisory rootless. Perubahan pendamping laporan ini menghapus alias continuous-adaptive yang menyesatkan dan menolaknya fail-closed; grant exact-target dan runtime adaptif produksi tetap belum tersedia/qualified. |

## E. Lab constrained-memory dan tekanan Linux nyata

Bukti lab terbaru adalah [Milestone H run 47453574399 pada PR #153](https://github.com/samuelindra123/xynoos-hypercore/actions/runs/47453574399). Run tersebut memakai head PR `96b5992c4ec428ba15999eac028088e62fd41646`; `lab_preflight.json` mencatat merge-ref source `3f653d2715fb9e88ff073e5580e8128d4c10c965`, parent base `9e6385d`, kernel Linux `7.0.0-1018-aws`, empat logical CPU, Google Chrome `158.0.8127.88`, dan GCC `13.3.0`.

Laboratorium menjalankan workload di cgroup v2 terdelegasi dengan `memory.max=402,653,184` byte (384 MiB), quota empat CPU, serta worker yang mengalokasikan/menyentuh 368 MiB. **Ini bukan guest 4 GiB, bukan N5000, dan bukan representasi setara hardware laptop.**

Runner memiliki zram aktif 2 GiB, LZ4 terpilih, dan prioritas 100. `mm_stat` mencatat `mem_used_max=29,384,704` byte selama job. Profil konvensional lengkap tetap belum qualified: artifact menetapkan `conventional_tuning_profile_qualified=false` dan tidak memverifikasi keseluruhan state A/B termasuk tuning yang diperlukan. Keberadaan zram nyata memperbaiki observasi host sebelumnya, tetapi tidak menjadikan perbandingan A/B sah.

Lab menyelesaikan 120 trial: empat workload × enam kandidat × lima pengulangan. Artifact menunjukkan:

- cgroup memory PSI some nonzero pada 119/120 dan PSI full pada 119/120;
- cgroup swap peak nonzero pada 119/120;
- major page-fault delta nonzero pada 120/120;
- reclaim (`pgscan` atau `pgsteal`) pada 119/120;
- cgroup OOM kill 0/120;
- kontrol dan keanggotaan workload cgroup dibaca ulang;
- DOM Chrome tervalidasi pada 30 trial; kompilasi GCC selesai pada 60 trial; background worker menyelesaikan semua 120 trial.

Dengan demikian **tekanan memori Linux nyata memang terjadi di cgroup terdelegasi**. Swap peak dan high-water zram teramati selama job, tetapi keduanya tidak membuktikan guest penuh 4 GiB atau tekanan pada laptop N5000.

### Hasil workload deskriptif, bukan estimasi efek

Summary memberi median lima trial berikut untuk baseline label B dan kandidat lease transaksional baru. Angka dicantumkan agar evidence workload dapat ditelusuri, tetapi artifact menetapkan `configuration_comparison_valid=false`; karena itu tabel ini tidak menunjukkan dampak kausal HyperCore.

| Workload | Baseline B | Kandidat lease baru | Satuan |
| --- | ---: | ---: | --- |
| Chrome headless startup + navigation | 420.82 | 771.57 | ms |
| Chrome task interaction | 0.50 | 0.60 | ms |
| GCC compile terisolasi | 1600.30 | 1768.48 | ms |
| Mixed workload: foreground task P95 | 1.345 | 1.014 | ms |
| Mixed workload: GCC compile | 1706.12 | 1719.95 | ms |

Chrome nyata dipakai, bukan nilai simulasi; pengujian headless tidak mengukur display FPS. GCC memakai corpus kompilasi nyata dengan output terverifikasi. Kandidat lease ini menggunakan benchmark helper, bukan daemon produksi, dan state A/B belum diverifikasi. Hasil yang terlihat lebih lambat atau lebih cepat karenanya **tidak boleh dinyatakan sebagai gain atau regresi yang disebabkan HyperCore**.

## F. Jalur intervensi dan closed loop

Di 40 trial benchmark-lease, ada perubahan kontrol kernel cgroup yang terukur. Semua 40 menunjukkan readback mutasi dan pemulihan ke baseline. Artefak run 47453574399 menyatakan:

- `benchmark_lease_path_used=40/120`;
- `benchmark_lease_mutation_readback_verified=40/40`;
- `benchmark_lease_restored=40/40`;
- `production_path_used=0/120`;
- `production_runtime_path_used=false`;
- `production_adaptive_effectiveness=NOT_QUALIFIED`.

Ini **tidak** membuktikan daemon produksi menerima exact authorization, melakukan mutasi, menahan lease, membaca progress foreground/background, menilai efektivitas, menangani pencabutan, atau memulihkan setelah SIGKILL. Unit/integration CI menguji primitive transaksi dan recovery terisolasi, bukan pengganti pengujian daemon produksi.

Audit source menemukan bahwa jalur transactional daemon menjalankan `transaction::run`, yaitu transaksi singkat yang diverifikasi lalu dipulihkan segera. `ContinuousCoordinator` memang dibuat dan dievaluasi tiap siklus, tetapi jalur produksi tidak memanggil `record_and_persist_intervention`; karena itu tidak ada sustained lease aktif untuk dinilai. API `SustainedLease` dan durable-ledger helpers belum dirangkai ke mode CLI continuous-adaptive. CLI sebelumnya menerima nama `continuous-adaptive` sebagai alias transactional dan `daemon --status` mengiklankannya sebagai supported. Perubahan kode pendamping laporan ini menolak nama itu dengan diagnostik eksplisit dan menghapusnya dari `supported_modes`; perubahan ini tidak mengimplementasikan adaptive path. Daemon juga belum memiliki CLI yang membuat grant terikat ke satu target cgroup. Tekanan yang digunakan untuk memilih action dan menilai PSI berasal dari telemetry `/proc` global; PSI target cgroup belum menjadi dasar keputusan runtime. Mengubah threshold untuk memaksa aksi tidak aman dan tidak dilakukan.

## G. Overhead runtime dan soak

Manual hosted ObserveOnly soak [run 47442204290](https://github.com/samuelindra123/xynoos-hypercore/actions/runs/47442204290) meminta/sampling selama 900 detik; 61 sample dicatat pada interval 15 detik. Binary berisi fix daemon dari PR #149 dan tidak ada perubahan daemon pada #150–#152.

- RSS: 3,848–3,920 KiB; median/P95 3,920 KiB.
- PSS: 2,191–2,263 KiB; median/P95 2,263 KiB.
- CPU user+system: 0.41 detik per 900 detik, sekitar **0.0456% dari satu logical CPU**.
- File descriptor: 5 dari awal sampai akhir; tidak ada pertumbuhan.
- Diagnostik daemon: 80 cycle, 0 gagal, authorization revoked, tanpa intervention aktif.

Ini lulus target overhead idle yang diukur untuk runner tersebut. Ini bukan soak di bawah memory pressure, bukan pengukuran saat intervention aktif, dan bukan ukuran host N5000.

## H. Security, recovery, dan batas aman

Post-merge checks pada `main` `950d26dab3c61e23ed017a810bcb3d2730b2738a` lulus; daftar seluruh exact-main check runs dapat dibaca di [commit checks](https://github.com/samuelindra123/xynoos-hypercore/commit/950d26dab3c61e23ed017a810bcb3d2730b2738a/checks). Hasil mencakup strict Clippy/workspace tests, Bookworm/Trixie lifecycle, cgroup validation, crash recovery/SIGKILL hardening, authorization, production security, package reproducibility, dan signed APT fixture lifecycle. PR #151 memastikan cost-model simulation tidak lagi melewati acceptance performance.

Source mewajibkan target cgroup dan exact-target binding untuk runtime mutation; `WorkloadCgroup::open` menolak proses root serta memeriksa cgroup v2/ownership. Tidak tersedia supported CLI exact-target grant flow. Alias `continuous-adaptive` kini ditolak sampai jalur sustained yang lengkap tersedia dan qualified. Tidak ada klaim bahwa pemeriksaan inode sendiri menghapus seluruh TOCTOU/reuse risk atau bahwa mutasi beberapa file kernel bersifat atomik.

## I. Versi paket, reproducibility, dan provenance

Artifact `debian-amd64-unsigned` dari [main run 47449195045](https://github.com/samuelindra123/xynoos-hypercore/actions/runs/47449195045) menunjuk source `9e6385db35a7c2065a9921702be8b47526f2b78e`, Cargo `0.1.0-preview.4`, Debian `0.1.0~preview.4-1`, amd64, target `x86_64-unknown-linux-musl`, toolchain Rust `1.82.0`.

- Dua clean build roots dengan build paths berbeda menghasilkan `.deb` yang sama.
- SHA256 tiap `.deb`: `c626b213ca41a68009aeeb269cc1a814c7d2b4562402779fb66c788ecc1fd7b8`.
- `.deb` size: 991,296 byte; `Installed-Size`: 3,102 KiB.
- Provenance mencatat `comparison=PASS`, scope dua root bersih/snapshot/input sama, `signed=false`.
- Paket berisi `/usr/bin/xynoos` dan dokumentasi. Tidak ada `xynoosd`, unit service, maintainer script, atau file tuning global.

Ini membuktikan reproducibility dalam scope yang dinyatakan. Ini **tidak** menghasilkan release signature, GitHub release attestation, public package, atau persetujuan instalasi. Tidak ada version bump: Preview.4 belum dipublikasikan sehingga identitasnya tidak ditimpa.

## J. Status APT publik, Release, dan issue lifecycle

Public Preview.3 tetap tersedia sebagai `0.1.0~preview.3-1`. Pemeriksaan baca terbaru memverifikasi primary fingerprint `494518E0726F9C019CFE091ECC02D315D84DD76E`, current `InRelease`, `Release.gpg`, index hashes, dan hash paket tersimpan. Signature `gpgv` berasal dari subkey `99A5FE6489956835BFA53CDC63548AA7330465B0`. Hash `.deb` publik Preview.3: `a309ef6a1cbdae28adf6d6022a98279bf958e39dc77ba3c9f1f08d2c48b0b06f`.

Workflow [public APT installation 44278109854](https://github.com/samuelindra123/xynoos-hypercore/actions/runs/44278109854) berhasil di disposable Debian 13 amd64: menyiapkan keyring berdasarkan fingerprint, menjalankan APT update dengan signature check, memasang paket berdasarkan nama dari repository publik, memeriksa CLI/versi dan tidak adanya service/tuning paths, lalu purge. Ini memenuhi bukti Preview.3 public-source install; ia bukan Preview.4 install atau dua-version upgrade/downgrade.

GitHub metadata menunjukkan `apt-preview` environment dengan owner reviewer; nama secret `XYNOOS_APT_PRIVATE_KEY` dan `XYNOOS_APT_PASSPHRASE` ada, dan variable fingerprint cocok. **Nilai secret tidak dibaca.** Tidak ada workflow signing/publishing yang dijalankan selama program ini.

| Issue | Status saat audit | Tindakan yang tersisa |
| --- | --- | --- |
| [#141](https://github.com/samuelindra123/xynoos-hypercore/issues/141) | OPEN | Exact-target authorization, production daemon mutation/readback/restoration, valid baseline dan adaptive effectiveness |
| [#36](https://github.com/samuelindra123/xynoos-hypercore/issues/36) | OPEN / OWNER_GATED | Owner meninjau dan menyetujui exact Preview.4 commit/version/checksum sebelum publication; no dispatch dilakukan |
| [#41](https://github.com/samuelindra123/xynoos-hypercore/issues/41) | OPEN / BLOCKED | Perlu versi `.deb` publik kedua, lalu upgrade/downgrade APT terhadap bytes/signatures nyata |
| [#42](https://github.com/samuelindra123/xynoos-hypercore/issues/42) | OPEN / OWNER_GATED | Penerimaan fisik N5000/MX secara staged oleh owner, setelah artefak rilis yang disetujui tersedia |
| [#37](https://github.com/samuelindra123/xynoos-hypercore/issues/37) | OPEN / OWNER ACTION | Wiki Git remote masih `Repository not found`; owner perlu membuat halaman Home pertama sebelum publisher normal dapat berjalan |
| [#20](https://github.com/samuelindra123/xynoos-hypercore/issues/20) | OPEN | Perlu matriks telemetry/recovery lintas host dan permission lebih luas |
| [#43](https://github.com/samuelindra123/xynoos-hypercore/issues/43) | OPEN | Drill renewal, rotation, recovery, retention memerlukan prosedur owner dan identity lifecycle |
| [#44](https://github.com/samuelindra123/xynoos-hypercore/issues/44) | OPEN | Stable suite/arsitektur tambahan tetap terpisah dan bergate |

Issue #21 telah ditutup sebelumnya. Issue lain yang tetap terbuka—#17, #22, #23—tidak dinyatakan selesai oleh laporan ini.

## K. Distribusi dan kompatibilitas

- Debian Bookworm dan Trixie amd64 package lifecycle lulus pada container disposable; clean Trixie build/reproducibility juga lulus.
- APT Preview.3 bertanda tangan dan public install diuji; tidak ada Preview.4 publik.
- MX Linux belum diuji secara fisik; Arch, Fedora, Alpine, Void, ARM, dan arsitektur lain tidak diklaim didukung penuh.
- Standalone signed installer, pinned Ed25519 trust anchor, branding, dan release history tidak diubah.
- GitHub Wiki sources tetap di `docs/wiki`; remote Wiki belum ada sehingga halaman belum dinyatakan terbit.

## L. Pemeriksaan baca-only dan rootless host N5000

Host saat capture: Debian 13.8 Trixie, kernel `6.12.118+deb13-amd64`, systemd, N5000 4C/4T, UHD 605/i915, total RAM `3,926,458,368` byte. ZRAM 3,834,428 KiB LZ4 priority 100 dan disk swap 4,194,300 KiB priority -2; swappiness 100, page-cluster 0, THP `always`/defrag `madvise`, EarlyOOM aktif, schedutil, mq-deadline. Disk root tersedia 23 GiB. Memory PSI avg10 nol.

Paket Preview.4 dari artifact main `9e6385d` diekstrak hanya ke `/tmp`. `xynoos --version --json` mengembalikan `0.1.0-preview.4` dan source commit tepat. `doctor`, `tuning audit`, `setup --plan`, dan `runtime status` berhasil sebagai user biasa. Setup plan mempertahankan external ZRAM, swappiness, dan mode THP teramati; belum ada authorization. ObserveOnly dan Advisory masing-masing menyelesaikan satu cycle tanpa error, intervention aktif, swap-in/out, major-fault delta, atau memory PSI. Ini validasi CLI/rootless dan keadaan host saat itu, bukan stress/pressure atau acceptance fisik.

Runbook owner saat ini ada di [N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md](../distribution/N5000-PHYSICAL-QUALIFICATION-RUNBOOK.md). Stage J diblokir. Stage F tetap perlu persetujuan install yang terpisah. Tidak ada sudo, layanan, swap/ZRAM, THP, sysctl, CPU/GPU/storage mutation, atau reboot yang dijalankan agent.

## M. Keputusan Milestone R

**Milestone R belum dapat dimulai.** Prasyarat yang belum terpenuhi mencakup production-path exact-target grant, intervensi sustained yang benar-benar diuji dan dipulihkan, workload progress/closed-loop effectiveness, baseline konvensional valid, public Preview.4 release dan provenance, public two-version package lifecycle, serta penerimaan N5000 owner.

HyperCore saat ini lebih tepat diklasifikasikan sebagai:

1. **ObserveOnly/Advisory CLI dan setup audit:** sebagian tervalidasi; preservation plan THP/ZRAM dibuktikan pada host.
2. **Adaptive runtime:** eksperimental; intervensi produksi dan effectiveness belum qualified.
3. **Production adaptive optimizer:** **belum terbukti**.

Tidak ada stable 1.0 yang diterbitkan atau direkomendasikan.

## N. Jawaban eksplisit untuk 20 pertanyaan program

1. **Source aplikasi terakhir yang qualified di artifact:** `9e6385db35a7c2065a9921702be8b47526f2b78e`. `main` sebelum perubahan companion PR laporan ini adalah `950d26dab3c61e23ed017a810bcb3d2730b2738a`; PR #153 tidak mengubah binary. Kode CLI fail-closed dalam branch laporan ini belum menjadi package candidate sampai PR-nya merge dan artifact exact-source baru dibangun.
2. **Work package selesai:** WP0 rekonsiliasi; koreksi THP plan (#150); koreksi klaim simulasi (#151); koreksi instalasi browser CI (#152); verifikasi paket/CLI rootless; verifikasi signature APT Preview.3; persiapan runbook fisik dan staged owner plan. WP1–6 dan WP11–14 masih terbatas/terbuka sesuai tabel.
3. **PR terintegrasi:** #150, #151, #152, #153 pada iterasi ini; #149 sudah terintegrasi pada baseline awal iterasi. Nomor/commit tercantum di bagian B.
4. **Issue terbuka relevan:** #141, #36, #41, #42, #37, #20, #43, #44; juga #17, #22, #23 tetap open.
5. **Apakah tekanan Linux memori nyata terjadi?** Ya, PSI, swap-peak, major faults, dan reclaim teramati di cgroup v2 384 MiB pada hosted Linux. Bukan guest 4 GiB atau N5000.
6. **Apakah baseline zram konvensional yang sebanding terbentuk?** Belum. Run terbaru merekam 2 GiB zram aktif dengan LZ4 terpilih dan priority 100 serta high-water pemakaian, tetapi seluruh profil konvensional A/B tidak lolos verifikasi (`conventional_tuning_profile_qualified=false`).
7. **Apakah runtime produksi melakukan intervensi authorized?** Tidak ada bukti kualifikasi produksi. 40 intervensi helper benchmark bukan jalur daemon produksi.
8. **Apakah mutasi kernel dibaca ulang?** Ya, 40/40 benchmark lease readback diverifikasi; production daemon readback tidak diuji sebagai kualifikasi.
9. **Apakah semua intervensi sementara dipulihkan?** 40/40 benchmark lease kembali ke baseline. Tidak ada intervensi produksi/host fisik yang dijalankan.
10. **Apakah foreground responsiveness meningkat?** Belum terbukti. Pengukuran tidak punya baseline A/B valid dan candidate E bukan production runtime.
11. **Apakah background progress dipertahankan?** Seluruh worker selesai (120/120), tetapi median GCC compile kandidat lease baru (1768.48 ms terisolasi; 1719.95 ms mixed) lebih lambat daripada label B pada run ini (1600.30/1706.12 ms). Karena A/B tidak valid dan kandidat bukan runtime produksi, ini deskriptif dan tidak membuktikan efek relatif.
12. **Apakah HyperCore mengungguli Linux konvensional?** Tidak ada bukti yang valid.
13. **Overhead daemon terukur:** hosted low-pressure soak RSS 3,848–3,920 KiB (P95 3,920), PSS 2,191–2,263 KiB (P95 2,263), CPU 0.41s/900s (~0.0456% satu logical CPU), 5 FD stabil.
14. **Kebijakan yang belum efektif/eksperimental:** sustained production lease, per-target pressure policy, progress-aware closed-loop dan rollback masih belum qualified; CLI kini menolak nama `continuous-adaptive` sampai path tersebut tersedia. THP preservation sekarang konservatif; tidak ada THP tweak tanpa bukti workload.
15. **Reproducibility paket?** Ya dalam lingkup dua clean root/build path, source `9e6385d`, checksum `.deb` `c626b213…fd7b8`; tidak berarti signed/attested.
16. **Signature APT produksi valid?** Ya untuk Preview.3 saat audit; Preview.4 belum diterbitkan sehingga belum mempunyai signature publik.
17. **Public package upgrade/downgrade lengkap?** Tidak. Baru satu versi `.deb` publik; issue #41 menunggu versi kedua.
18. **Physical N5000 acceptance lengkap?** Tidak. Baru read-only discovery dan rootless CLI.
19. **Aksi yang menunggu owner:** approval exact Preview.4 publication candidate; staged install/observasi fisik; inisialisasi Wiki Home; keputusan dan maintenance drill yang memakai signing identity. Tidak ada dari aksi tersebut dijalankan.
20. **Apakah Milestone R boleh dimulai?** Tidak.

## O. Checkpoint dan tindakan berikutnya

Checkpoint verified main sebelum perubahan pendamping laporan ini: `950d26dab3c61e23ed017a810bcb3d2730b2738a`, dengan seluruh required contexts dan post-merge workflows sukses. Lab terbaru `47453574399` membuktikan tekanan cgroup dan aktivitas zram tetapi tidak qualified A/B atau jalur daemon. Perubahan CLI di companion PR menjaga nama mode yang belum tersedia agar tidak tampak supported. Tidak ada perubahan kernel fisik. Tindakan berikutnya: merge perubahan CLI melalui PR normal setelah seluruh exact-head CI lulus; bangun candidate source baru melalui Actions; lanjutkan integrasi exact-target authorization/PSI/sustained lease sebagai engineering terpisah sebelum klaim adaptive effectiveness.

Tindakan owner berikutnya, setelah PR dokumentasi terintegrasi: tinjau artefak dan checksum yang dibangun untuk exact `main` terkini, lalu putuskan apakah akan menyetujui publikasi Preview.4. Tanpa persetujuan atas source SHA, versi, checksum, signer, dan destination, workflow publikasi tidak boleh dijalankan. Jika Preview.4 disetujui dan diterbitkan, lanjutkan validasi public APT dua-versi (#41); penerimaan fisik N5000 tetap persetujuan terpisah (#42).
