#!/usr/bin/env python3
"""Melatih forecaster beban link ringan (DLinear-lite) pada trace sintetis.

Input  : jendela W sampel utilisasi terakhir (1 sampel/detik)
Output : prediksi utilisasi H detik ke depan
Model  : dekomposisi DLinear -> komponen trend (moving average K) dan
         komponen sisa, masing-masing diberi bobot linear (least squares + ridge).
Hasil disimpan ke model/forecaster.npz; MAE dibandingkan dengan baseline persistence."""
import json, os
import numpy as np

W, H, K = 10, 5, 5
N_TRACES, T = 400, 600
BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
rng = np.random.default_rng(42)


def synth_trace():
    """Trace utilisasi sintetis: datar, naik bertahap, lonjakan mendadak, turun."""
    y = np.empty(T)
    level, pos = rng.uniform(0.1, 0.5), 0
    while pos < T:
        end = min(T, pos + int(rng.integers(20, 80)))
        n = end - pos
        kind = rng.choice(["flat", "ramp", "flash", "drop"], p=[0.3, 0.4, 0.15, 0.15])
        if kind == "flat":
            seg = np.full(n, level)
        elif kind == "ramp":
            seg = level + np.linspace(0, rng.uniform(0.2, 0.7), n)
        elif kind == "flash":
            seg = np.full(n, level + rng.uniform(0.2, 0.5))
        else:
            seg = level - np.linspace(0, rng.uniform(0.1, 0.4), n)
        seg = np.clip(seg, 0.0, 1.0)
        y[pos:end] = seg
        level = seg[-1]
        pos = end
    return np.clip(y + rng.normal(0, 0.02, T), 0.0, 1.0)


def feats(win):
    """Fitur DLinear: trend (moving average) + sisa (win - trend) + bias."""
    pad = np.concatenate([np.repeat(win[0], K // 2), win, np.repeat(win[-1], K // 2)])
    trend = np.convolve(pad, np.ones(K) / K, mode="valid")
    return np.concatenate([trend, win - trend, [1.0]])


def dataset(traces):
    X, Y, P = [], [], []
    for y in traces:
        for i in range(W, len(y) - H + 1):
            win = y[i - W:i]
            X.append(feats(win))
            Y.append(y[i - 1 + H])
            P.append(win[-1])
    return np.array(X), np.array(Y), np.array(P)


def main():
    traces = [synth_trace() for _ in range(N_TRACES)]
    split = int(0.8 * N_TRACES)
    Xtr, Ytr, _ = dataset(traces[:split])
    Xte, Yte, Pte = dataset(traces[split:])
    lam = 1e-3
    w = np.linalg.solve(Xtr.T @ Xtr + lam * np.eye(Xtr.shape[1]), Xtr.T @ Ytr)
    mae_model = float(np.mean(np.abs(np.clip(Xte @ w, 0, 1.5) - Yte)))
    mae_persist = float(np.mean(np.abs(Pte - Yte)))
    rising = (Yte - Pte) > 0.05
    mae_model_rise = float(np.mean(np.abs(np.clip(Xte @ w, 0, 1.5)[rising] - Yte[rising])))
    mae_persist_rise = float(np.mean(np.abs(Pte[rising] - Yte[rising])))
    os.makedirs(os.path.join(BASE, "model"), exist_ok=True)
    np.savez(os.path.join(BASE, "model", "forecaster.npz"), w=w, W=W, H=H, K=K)
    report = {"model": "DLinear-lite (trend + remainder, ridge least squares)",
              "window_s": W, "horizon_s": H, "train_samples": int(len(Ytr)),
              "test_samples": int(len(Yte)), "mae_dlinear": round(mae_model, 4),
              "mae_persistence": round(mae_persist, 4),
              "mae_dlinear_rising": round(mae_model_rise, 4),
              "mae_persistence_rising": round(mae_persist_rise, 4)}
    with open(os.path.join(BASE, "model", "forecaster_report.json"), "w") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
