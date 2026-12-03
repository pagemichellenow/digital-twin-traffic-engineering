#!/usr/bin/env python3
"""Ringkasan uji kegagalan link (results/fault/run_*) -> fault_summary.csv + grafik."""
import csv, glob, json, os, statistics
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
FD = os.path.join(BASE, "results", "fault")
runs = sorted(glob.glob(os.path.join(FD, "run_*")))
rows = []
for d in runs:
    try:
        with open(os.path.join(d, "fault.json")) as f:
            r = json.load(f)
    except (OSError, ValueError):
        continue
    r["run"] = os.path.basename(d)
    rows.append(r)
keys = [k for k in rows[0] if k != "run"] if rows else []
with open(os.path.join(FD, "fault_summary.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["run"] + keys)
    for r in rows:
        w.writerow([r["run"]] + [r.get(k) for k in keys])
    med = []
    for k in keys:
        vals = [r[k] for r in rows if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool)]
        med.append(round(statistics.median(vals), 3) if vals else "")
    w.writerow(["median"] + med)
print(f"{len(rows)} run")
for k, m in zip(keys, med if rows else []):
    print(f"  {k:36s} median = {m}")

if runs:
    d = runs[0]
    with open(os.path.join(d, "probe.csv")) as f:
        pr = list(csv.DictReader(f))
    with open(os.path.join(d, "ping.csv")) as f:
        pg = list(csv.DictReader(f))
    with open(os.path.join(d, "fault.json")) as f:
        fj = json.load(f)
    code = {"10.0.1.2": 1, "10.0.6.1": 2}
    fig, ax = plt.subplots(2, 1, figsize=(9, 4.5), sharex=True)
    ax[0].step([float(p["t"]) for p in pr], [code.get(p["nh_A1"], 0) for p in pr], where="post")
    ax[0].set_yticks([0, 1, 2], ["tidak ada / mgmt", "via B1 (A1–B1)", "via F1 (A1–F1)"])
    ax[0].set_title("Next-hop A1 menuju F1 saat link A1–F1 diputus", fontsize=10)
    lp = [float(p["t"]) for p in pr if p["microloop"] == "1"]
    if lp:
        ax[0].scatter(lp, [1] * len(lp), color="red", s=8, label="micro-loop A1↔B1")
        ax[0].legend(fontsize=7)
    ax[1].step([float(p["t"]) for p in pg], [int(p["ok"]) for p in pg], where="post", color="green")
    ax[1].set_yticks([0, 1], ["gagal", "berhasil"])
    ax[1].set_title("Ping A1 → F1", fontsize=10)
    for a in ax:
        a.axvspan(fj["fail_at_s"], fj["restore_at_s"], color="red", alpha=0.08)
    ax[1].set_xlabel("Waktu (s)")
    fig.tight_layout()
    fig.savefig(os.path.join(FD, "fig_fault.png"), dpi=150)
    print(f"Disimpan: {FD}/fault_summary.csv, fig_fault.png")
