# Digital-Twin-Assisted Agentic Traffic Engineering for Congestion Avoidance in Multi-AS Networks

Implementasi **Topic 05 – Digital-Twin Traffic Engineering**: sebuah WAN multi-AS (Live WAN) dipantau oleh agent prediktif. Setiap usulan perubahan rute **diuji dulu di Shadow Digital Twin** sebelum diterapkan ke jaringan asli.

Michelle Ilonna Imanuela M. (18124007) · Aurora Firdaus (18124044)

---

## Arsitektur

```
 Laptop 1 (macOS + OrbStack, Ubuntu 24.04)            Laptop 2 (Windows + WSL Ubuntu)
 ┌──────────────────────────────────────┐            ┌──────────────────────────────────┐
 │ Live WAN  A1–F1 (Containerlab + FRR) │            │ Shadow Twin  A2–F2               │
 │ live_exporter.py  (HTTP :8000)       │◄──────────►│ twin_sync.py                     │
 │   GET  /state.json   (tiap 5 s)      │  Tailscale │  - sinkron shaping & kebijakan TE│
 │   GET  /proposal.json                │            │  - what-if validator (probe 3 s) │
 │   POST /result                       │            │  - POST hasil validasi ke Live   │
 │ te_agent.py  (forecaster + agent)    │            └──────────────────────────────────┘
 │ loadgen.py   (iperf3 UDP/TCP)        │
 └──────────────────────────────────────┘
```

### Topologi (sama untuk Live dan Twin)

```
 A1 ── B1 ── C1 ── D1 ── E1 ── F1
  └──────────────────────────────┘
```

| Router | AS | Loopback | Router | AS | Loopback |
|---|---|---|---|---|---|
| A1 | 100 | 192.168.1.1 | D1 | 200 | 192.168.4.1 |
| B1 | 100 | 192.168.2.1 | E1 | 300 | 192.168.5.1 |
| C1 | 200 | 192.168.3.1 | F1 | 300 | 192.168.6.1 |

Link: A1–B1 `10.0.1.0/30`, B1–C1 `10.0.2.0/30`, C1–D1 `10.0.3.0/30`, D1–E1 `10.0.4.0/30`, E1–F1 `10.0.5.0/30`, F1–A1 `10.0.6.0/30`.
eBGP antar-AS, iBGP di dalam AS (next-hop-self). **Traffic engineering awal:** B1 memberi Local Preference 200 untuk rute ke F1 (192.168.6.1) dari C1, sehingga trafik A1→F1 lewat A1–B1–C1–D1–E1–F1.
**Kapasitas:** link keluar A1 (eth1 ke B1, eth2 ke F1) dibatasi 10 Mbit/s dengan `tc tbf` (burst 16 KB, latency 100 ms).

## Alur closed-loop

1. `live_exporter.py` menyajikan state Live WAN (BGP, shaping, jalur, RTT) setiap 5 detik.
2. `twin_sync.py` menyamakan twin dengan Live (shaping TBF + kebijakan TE).
3. `te_agent.py` membaca utilisasi link A1–B1 tiap detik. Forecaster **DLinear-lite** memprediksi utilisasi 5 detik ke depan.
4. Jika prediksi **≥ 80%**, agent menulis `proposal.json`: Local Preference 300 di A1 untuk rute F1 dari neighbor 10.0.6.1, sehingga trafik ke F1 pindah ke link langsung A1–F1.
5. Twin menerapkan usulan, mengukur konvergensi, memeriksa loop (ping), lalu menjalankan **probe beban 3 detik** (iperf3 UDP sesuai beban yang diperkirakan). Usulan lolos jika: rute berpindah, bebas loop, loss < 1%, dan utilisasi prediksi ≤ 80%.
6. Jika **LOLOS**, agent menerapkan perubahan ke Live (commit). Jika gagal, twin di-rollback dan Live tidak disentuh.

**Pembanding (baseline):**
- **Tanpa agent:** rute BGP awal dipertahankan.
- **Static ECMP:** rute statis dua jalur di A1 (via B1 dan via F1) untuk tujuan D1 dan F1, dibagi per aliran (hash L4), tanpa prediksi, agent, maupun twin.
- **Reaktif:** reroute langsung ke Live saat utilisasi terukur ≥ 95% selama 2 detik, tanpa uji twin.

## Isi repo

| Path | Isi |
|---|---|
| `live-wan/` | `topology.clab.yml` dan konfigurasi FRR A1–F1 |
| `shadow-twin/` | `twin.clab.yml` dan konfigurasi FRR A2–F2 |
| `scripts/live_exporter.py` | Exporter telemetri + endpoint proposal/result |
| `scripts/twin_sync.py` | Sinkronisasi twin + what-if validator |
| `scripts/te_agent.py` | Agent TE: mode `none`, `ecmp`, `reactive`, `predictive` |
| `scripts/train_forecaster.py` | Pelatihan forecaster DLinear-lite pada trace sintetis |
| `scripts/loadgen.py` | Pembangkit beban: aliran D (TCP 5 Mbps) dan aliran F (UDP; skenario `peak` / `flash`) |
| `scripts/run_experiments.sh` | Menjalankan ketiga mode N kali untuk satu skenario |
| `scripts/fault_test.py` | Uji kegagalan link A1–F1 + deteksi micro-loop |
| `scripts/analyze.py`, `scripts/analyze_fault.py` | Ringkasan metrik dan grafik |
| `scripts/congestion_test.sh` | Uji awal validasi TBF (1/5/10/50 Mbps) |
| `model/` | Bobot forecaster dan laporan MAE |
| `results/` | Ringkasan (`summary.csv`, `per_run.csv`) dan grafik per skenario |
| `data/results_raw.tar.gz` | Data mentah seluruh run (timeline per detik, event agent, hasil iperf) |
| `data/twin_sync_log.jsonl.gz` | Log sinkronisasi dan validasi dari sisi twin |

## Hasil

### Skenario peak — beban naik bertahap (median; 30 run per mode, static ECMP 10 run)

| Metrik | Tanpa agent | Static ECMP | Reaktif (baseline) | Prediktif + twin |
|---|---|---|---|---|
| Utilisasi puncak link mana pun | 102% | 101% | 100% | **84%** |
| Durasi link mana pun ≥ 80% | 42 s | 23,5 s | 16 s | **6 s** |
| Waktu commit (sejak beban mulai) | — | — | 42,1 s | **30,1 s** |
| Loss UDP (aliran F) | 0,036% | 0,057% | 0% | **0%** |
| Retransmisi TCP (aliran D) | 16 | 18,5 | 3 | **1** |
| Throughput TCP diterima | 4,76 Mbps | 4,94 Mbps | 5,00 Mbps | 5,00 Mbps |
| Latensi keputusan (trigger → commit) | — | — | 0,03 s | 7,0 s |
| Waktu validasi twin | — | — | — | 6,1 s |
| Konvergensi BGP di Live | — | — | 0,26 s | 0,25 s |
| MAE forecaster (horizon 5 s) | — | — | — | 0,064 |

Static ECMP membagi trafik per aliran (hash L4) tanpa melihat beban, sehingga aliran TCP dan UDP sering jatuh ke link yang sama dan link tersebut tetap jenuh. Hasilnya lebih baik dari tanpa agent dalam durasi jenuh, tetapi loss dan retransmisinya justru lebih tinggi.

![peak](results/peak/fig_utilization.png)
![peak distribusi](results/peak/fig_distribution.png)

### Skenario flash crowd — lonjakan mendadak 1 → 7 Mbps di detik ke-25, 5 run per mode (median)

| Metrik | Tanpa agent | Static ECMP | Reaktif | Prediktif + twin |
|---|---|---|---|---|
| Waktu commit | — | — | **27,1 s** | 33,1 s |
| Durasi link mana pun ≥ 80% | 45 s | 17 s | **3 s** | 10 s |
| Utilisasi puncak | 103% | 101% | 101% | 102% |
| Retransmisi TCP | 13 | 26 | 11 | 11 |
| MAE forecaster | — | — | — | 0,136 |

Lonjakan mendadak tidak dapat diprediksi, sehingga keunggulan prediktif hilang dan validasi twin (~6 s) menambah waktu reaksi. Ini **trade-off antara keamanan (uji di twin) dan kecepatan**.

![flash](results/flash/fig_utilization.png)

### Uji kegagalan link — link A1–F1 diputus saat kebijakan TE aktif, 5 run (median)

| Metrik | Hasil |
|---|---|
| Waktu pindah ke jalur cadangan A1–B1 | **0,19 s** |
| Durasi ping A1→F1 terputus | 0,28 s |
| Micro-loop A1↔B1 terdeteksi | **0** |
| Loss UDP selama jendela gangguan | 0,16% |
| Waktu kembali ke jalur A1–F1 setelah link pulih | **1,31 s** |

Sesi BGP tidak terputus selama gangguan 10 detik (hold timer 180 s). Perpindahan rute terjadi karena next-hop 10.0.6.1 tidak terjangkau. Catatan: kolom `bgp_reestablish_after_restore_s` di `fault_summary.csv` adalah artefak pengukuran (waktu sampai pengecekan dijalankan), bukan waktu pemulihan.

![fault](results/fault/fig_fault.png)

### Validasi awal shaping (TBF, iperf3 20 s)

| Rate TBF | Throughput | RTT rata-rata |
|---|---|---|
| tanpa | 34 Gbps (virtual) | 0,04 ms |
| 50 Mbit | 49,2 Mbps | 14 ms |
| 10 Mbit | 9,9 Mbps | 94 ms |
| 5 Mbit | 4,9 Mbps | 176 ms |
| 1 Mbit | 0,978 Mbps | 280 ms |

## Cara menjalankan

Prasyarat: Docker, Containerlab 0.83, image `quay.io/frrouting/frr:containerlab-10.7.1`, `networkstatic/iperf3`, Python 3 + numpy + matplotlib, Tailscale di kedua host.

**Live WAN (host 1)**
```bash
sudo containerlab deploy -t live-wan/topology.clab.yml
for i in eth1 eth2; do sudo docker exec clab-live-wan-A1 tc qdisc replace dev $i root tbf rate 10mbit burst 16kb latency 100ms; done
sudo docker run -d --name iperf-server   --network container:clab-live-wan-F1 networkstatic/iperf3 -s -B 192.168.6.1
sudo docker run -d --name iperf-server-d --network container:clab-live-wan-D1 networkstatic/iperf3 -s -B 192.168.4.1
python3 scripts/train_forecaster.py
sudo python3 scripts/live_exporter.py          # biarkan berjalan
```

**Shadow Twin (host 2)** — ganti `LIVE` di `scripts/twin_sync.py` dengan IP Tailscale host 1.
```bash
sudo containerlab deploy -t shadow-twin/twin.clab.yml
for r in A B C D E F; do
  sudo docker cp shadow-twin/configs-twin/${r}2.conf clab-shadow-twin-${r}2:/tmp/twin.conf
  sudo docker exec clab-shadow-twin-${r}2 vtysh -f /tmp/twin.conf
done
sudo docker run -d --name iperf-f2 --network container:clab-shadow-twin-F2 networkstatic/iperf3 -s -B 192.168.6.1
sudo docker run -d --name iperf-d2 --network container:clab-shadow-twin-D2 networkstatic/iperf3 -s -B 192.168.4.1
sudo python3 scripts/twin_sync.py              # biarkan berjalan
```

**Eksperimen (host 1)**
```bash
sudo ./scripts/run_experiments.sh 30 peak
sudo ./scripts/run_experiments.sh 5 flash
sudo ./scripts/run_experiments.sh 10 peak "ecmp"
sudo ./scripts/run_experiments.sh 5 flash "ecmp"
for i in 1 2 3 4 5; do sudo python3 scripts/fault_test.py --out results/fault/run_$i; sleep 40; done
sudo python3 scripts/analyze.py --exp results/exp_peak
sudo python3 scripts/analyze.py --exp results/exp_flash
sudo python3 scripts/analyze_fault.py
```

## Catatan teknis

- **Burst TBF harus lebih besar dari MTU.** Interface Containerlab ber-MTU 9500 byte; burst 32 kbit (4 KB) membuat semua segmen data di-drop (throughput 0). Diperbaiki dengan burst 16 KB.
- **Server iperf3 UDP di-bind ke loopback (`-B`).** Tanpa ini, balasan UDP keluar dari alamat interface dan ditolak klien.
- Beberapa run prediktif sempat timeout karena koneksi antar-laptop terputus; run tersebut diulang sehingga data 30 run peak dan 5 run flash lengkap.

## Penyesuaian terhadap spesifikasi Topic 05 dan keterbatasan

- Live dan twin berjalan di **dua host** (bukan satu host + laptop pembangkit beban); beban dibangkitkan dari container iperf3 yang berbagi network namespace A1.
- Routing hanya BGP (tanpa OSPF). Baseline ECMP dibuat dengan rute statis multipath, bukan OSPF ECMP; prinsipnya sama (pembagian dua jalur tanpa kesadaran beban). Baseline DRL tidak dibuat.
- Forecaster berupa DLinear-lite (linear, ridge least squares), bukan PatchTST.
- Skenario flash crowd dan uji kegagalan link masing-masing 5 run; static ECMP 10 run (peak) dan 5 run (flash).
