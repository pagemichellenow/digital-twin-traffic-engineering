#!/usr/bin/env python3
"""Analisis hasil eksperimen di results/exp -> summary.csv dan grafik PNG."""
import csv, glob, json, os, statistics
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
EXP = os.path.join(BASE, "results", "exp")
import argparse as _ap
_p = _ap.ArgumentParser()
_p.add_argument("--exp", default=None)
_a = _p.parse_args()
if _a.exp:
    EXP = _a.exp if os.path.isabs(_a.exp) else os.path.join(BASE, _a.exp)
MODES = ["none", "ecmp", "reactive", "predictive"]
LABEL = {"none": "Tanpa agent", "ecmp": "Static ECMP", "reactive": "Reaktif (baseline)",
         "predictive": "Prediktif + twin"}
H = 5
COLOR = {"none": "#9ca3af", "ecmp": "#6366f1", "reactive": "#f59e0b", "predictive": "#10b981"}


def load_run(d):
    with open(os.path.join(d, "timeline.csv")) as f:
        rows = list(csv.DictReader(f))
    with open(os.path.join(d, "events.json")) as f:
        ev = json.load(f)
    with open(os.path.join(d, "loadgen.json")) as f:
        lg = json.load(f)
    return rows, ev, lg


def metrics(rows, ev, lg):
    u1 = [float(r["util_eth1"]) for r in rows]
    u2 = [float(r["util_eth2"]) for r in rows]
    t = [float(r["t"]) for r in rows]
    off = lg["start"] - ev["start"]
    m = {"max_util_A1B1": max(u1), "max_util_A1F1": max(u2),
         "max_link_util": max(max(u1), max(u2)),
         "sec_over_80": sum(1 for x in u1 if x >= 0.8),
         "sec_any_link_over_80": sum(1 for x, y in zip(u1, u2) if max(x, y) >= 0.8),
         "loss_F_pct": lg.get("loss_F_pct"), "loss_D_pct": lg.get("loss_D_pct"),
         "loss_total_pct": lg.get("loss_total_pct", lg.get("loss_F_pct")),
         "d_retransmits": lg.get("d_retransmits"), "d_recv_mbps": lg.get("d_recv_mbps")}
    if "commit_t" in ev:
        m["commit_at_s"] = round(ev["commit_t"] - lg["start"], 2)
        m["decision_latency_s"] = round(ev["commit_t"] - ev["trigger_t"], 2)
        m["convergence_s"] = ev.get("convergence_s")
    tr = ev.get("twin_result")
    if tr:
        m["twin_validation_s"] = tr.get("validation_s")
        m["twin_convergence_s"] = tr.get("convergence_s")
    if ev["mode"] == "predictive":
        stop = len(rows)
        if "commit_t" in ev:
            stop = next((i for i, x in enumerate(t) if x >= ev["commit_t"] - ev["start"]), len(rows))
        errs = [abs(float(rows[i]["forecast"]) - u1[i + H - 1 + 1])
                for i in range(len(rows)) if rows[i]["forecast"] != ""
                and i + H < stop and t[i] >= off]
        if errs:
            m["forecast_mae"] = round(statistics.mean(errs), 4)
    return m, t, u1, u2, off


def main():
    runs = {mode: sorted(glob.glob(os.path.join(EXP, f"{mode}_*"))) for mode in MODES}
    per_run, summary, example = [], {}, {}
    for mode, dirs in runs.items():
        ms = []
        for d in dirs:
            try:
                rows, ev, lg = load_run(d)
            except (OSError, ValueError):
                continue
            m, t, u1, u2, off = metrics(rows, ev, lg)
            m["mode"], m["run"] = mode, os.path.basename(d)
            ms.append(m)
            per_run.append(m)
            example.setdefault(mode, (t, u1, u2, off, ev, lg))
        keys = sorted({k for m in ms for k in m if isinstance(m[k], (int, float))})
        summary[mode] = {k: round(statistics.median([m[k] for m in ms if m.get(k) is not None]), 4)
                         for k in keys if any(m.get(k) is not None for m in ms)}
        summary[mode]["runs"] = len(ms)

    cols = sorted({k for m in per_run for k in m} - {"mode", "run"})
    with open(os.path.join(EXP, "per_run.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["mode", "run"] + cols)
        for m in per_run:
            w.writerow([m["mode"], m["run"]] + [m.get(c, "") for c in cols])
    scols = sorted({k for s in summary.values() for k in s})
    with open(os.path.join(EXP, "summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["mode"] + scols)
        for mode in MODES:
            if mode in summary:
                w.writerow([mode] + [summary[mode].get(c, "") for c in scols])

    fig, axes = plt.subplots(len(example), 1, figsize=(9, 2.6 * len(example)), sharex=True)
    axes = axes if hasattr(axes, "__len__") else [axes]
    for ax, mode in zip(axes, [m for m in MODES if m in example]):
        t, u1, u2, off, ev, lg = example[mode]
        tt = [x - off for x in t]
        ax.plot(tt, [100 * x for x in u1], label="Link A1–B1")
        ax.plot(tt, [100 * x for x in u2], label="Link A1–F1")
        ax.axhline(80, ls="--", lw=1, color="gray")
        if "trigger_t" in ev:
            ax.axvline(ev["trigger_t"] - lg["start"], color="orange", lw=1, label="Trigger")
        if "commit_t" in ev:
            ax.axvline(ev["commit_t"] - lg["start"], color="green", lw=1.5, label="Commit ke Live")
        ax.set_title(LABEL[mode], fontsize=10)
        ax.set_ylabel("Utilisasi (%)")
        ax.set_ylim(0, 110)
        ax.legend(fontsize=7, loc="upper left")
    axes[-1].set_xlabel("Waktu sejak beban dimulai (s)")
    fig.tight_layout()
    fig.savefig(os.path.join(EXP, "fig_utilization.png"), dpi=150)

    fig, axes = plt.subplots(1, 2, figsize=(10, 3.2))
    present = [m for m in MODES if m in summary]
    axes[0].bar([LABEL[m] for m in present], [summary[m].get("loss_total_pct", 0) for m in present],
                color=[COLOR[m] for m in present])
    axes[0].set_title("Packet loss aliran UDP (median)", fontsize=10)
    axes[0].set_ylabel("%")
    axes[1].bar([LABEL[m] for m in present], [summary[m].get("sec_any_link_over_80", 0) for m in present],
                color=[COLOR[m] for m in present])
    axes[1].set_title("Durasi link mana pun ≥ 80% (median)", fontsize=10)
    axes[1].set_ylabel("detik")
    for ax in axes:
        ax.tick_params(axis="x", labelsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(EXP, "fig_comparison.png"), dpi=150)
    present = [m for m in MODES if any(r["mode"] == m for r in per_run)]
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.6))
    for ax, key, title, scale in [(axes[0], "max_link_util", "Utilisasi puncak link mana pun (%)", 100),
                                  (axes[1], "sec_any_link_over_80", "Durasi link mana pun ≥ 80% (s)", 1),
                                  (axes[2], "loss_total_pct", "Packet loss UDP (%)", 1)]:
        data = [[scale * r[key] for r in per_run if r["mode"] == m and r.get(key) is not None]
                for m in present]
        ax.boxplot(data, showmeans=True)
        ax.set_xticks(range(1, len(present) + 1), [LABEL[m] for m in present], fontsize=7)
        ax.set_title(title, fontsize=9)
    ns = ", ".join(f"{LABEL[m]} {summary[m]['runs']}" for m in present)
    fig.suptitle(f"Distribusi antar-run (n: {ns})", fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(EXP, "fig_distribution.png"), dpi=150)
    print(json.dumps(summary, indent=2))
    print(f"Disimpan: {EXP}/summary.csv, per_run.csv, fig_utilization.png, fig_comparison.png, "
          f"fig_distribution.png")


if __name__ == "__main__":
    main()
