#!/usr/bin/env python3
"""Agent Traffic Engineering untuk Live WAN.

Mode:
  none       : hanya mengamati (tanpa tindakan)
  ecmp       : baseline static ECMP -> rute statis dua jalur (via B1 dan via F1) untuk
               tujuan D1 dan F1, dibagi per aliran (hash L4), tanpa prediksi/agent/twin
  reactive   : baseline -> bertindak saat utilisasi A1-B1 terukur >= 95% selama 2 detik,
               langsung ke Live tanpa uji twin
  predictive : agent usulan -> forecaster memprediksi utilisasi H detik ke depan;
               jika >= 80%, usulan dikirim ke Shadow Twin, dan baru diterapkan ke Live
               bila twin menyatakan LOLOS
Tindakan: Local Preference 300 di A1 untuk rute F1 (192.168.6.1) dari neighbor 10.0.6.1,
sehingga trafik ke F1 pindah dari link A1-B1 ke link langsung A1-F1."""
import argparse, csv, json, os, re, subprocess, time
import numpy as np

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
TEL = os.path.join(BASE, "telemetry")
A1 = "clab-live-wan-A1"
CAP_BPS = 10e6

TE_ON = ["-c", "conf t",
         "-c", "ip prefix-list F1-LOOP seq 5 permit 192.168.6.1/32",
         "-c", "route-map TE-AGENT permit 10",
         "-c", "match ip address prefix-list F1-LOOP",
         "-c", "set local-preference 300",
         "-c", "exit",
         "-c", "route-map TE-AGENT permit 20",
         "-c", "exit",
         "-c", "router bgp 100",
         "-c", "address-family ipv4 unicast",
         "-c", "neighbor 10.0.6.1 route-map TE-AGENT in",
         "-c", "end",
         "-c", "clear ip bgp 10.0.6.1 soft in"]
TE_OFF = ["-c", "conf t",
          "-c", "router bgp 100",
          "-c", "address-family ipv4 unicast",
          "-c", "no neighbor 10.0.6.1 route-map TE-AGENT in",
          "-c", "end",
          "-c", "clear ip bgp 10.0.6.1 soft in"]


def dexec(*cmd):
    return subprocess.run(["docker", "exec", A1, *cmd],
                          capture_output=True, text=True, timeout=20)


def counters():
    out = dexec("cat", "/sys/class/net/eth1/statistics/tx_bytes",
                "/sys/class/net/eth2/statistics/tx_bytes").stdout.split()
    return int(out[0]), int(out[1])


def next_hop():
    m = re.search(r"via (\S+)", dexec("ip", "route", "get", "192.168.6.1").stdout)
    return m.group(1) if m else None


def te_active():
    return "neighbor 10.0.6.1 route-map TE-AGENT in" in dexec(
        "vtysh", "-c", "show running-config").stdout


def set_te(on):
    dexec("vtysh", *(TE_ON if on else TE_OFF))


ECMP_DST = ["192.168.6.1/32", "192.168.4.1/32"]


def set_ecmp(on):
    args = ["-c", "conf t"]
    for dst in ECMP_DST:
        for nh in ("10.0.1.2", "10.0.6.1"):
            args += ["-c", f"{'' if on else 'no '}ip route {dst} {nh}"]
    args += ["-c", "end"]
    dexec("vtysh", *args)
    if on:
        dexec("sysctl", "-w", "net.ipv4.fib_multipath_hash_policy=1")


def wait_next_hop(target, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if next_hop() == target:
            return round(time.time() - t0, 3)
        time.sleep(0.2)
    return None


def write_json(name, data):
    os.makedirs(TEL, exist_ok=True)
    tmp = os.path.join(TEL, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, os.path.join(TEL, name))


def read_json(name):
    try:
        with open(os.path.join(TEL, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Forecaster:
    def __init__(self):
        m = np.load(os.path.join(BASE, "model", "forecaster.npz"))
        self.w = m["w"]
        self.W, self.H, self.K = int(m["W"]), int(m["H"]), int(m["K"])

    def feats(self, win):
        k = self.K
        pad = np.concatenate([np.repeat(win[0], k // 2), win, np.repeat(win[-1], k // 2)])
        trend = np.convolve(pad, np.ones(k) / k, mode="valid")
        return np.concatenate([trend, win - trend, [1.0]])

    def predict(self, hist):
        if len(hist) < self.W:
            return None
        win = np.array(hist[-self.W:])
        return float(np.clip(self.feats(win) @ self.w, 0.0, 1.5))


def commit(events):
    events["commit_t"] = time.time()
    set_te(True)
    conv = wait_next_hop("10.0.6.1")
    events["converged_t"] = time.time()
    events["convergence_s"] = conv
    print(f"   !! COMMIT ke Live: rute ke F1 pindah ke A1-F1 (konvergensi {conv} s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["none", "reactive", "predictive", "ecmp"], required=True)
    ap.add_argument("--duration", type=float, default=82)
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=0.80)
    ap.add_argument("--reactive-threshold", type=float, default=0.95)
    ap.add_argument("--twin-timeout", type=float, default=40)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    if te_active():
        set_te(False)
        wait_next_hop("10.0.1.2")
    set_ecmp(False)
    if a.mode == "ecmp":
        set_ecmp(True)
        time.sleep(2)
        r = dexec("ip", "route", "show", "192.168.6.1").stdout.strip()
        print("ECMP aktif:", " | ".join(r.splitlines()))
    fc = Forecaster() if a.mode == "predictive" else None
    start = time.time()
    events = {"mode": a.mode, "start": start, "threshold": a.threshold, "ecmp": a.mode == "ecmp",
              "reactive_threshold": a.reactive_threshold}
    rows, hist = [], []
    acted, pending, high = False, None, 0
    prev, prev_t = counters(), time.time()
    tick = prev_t + 1
    print(f"Agent mode={a.mode} jalan {a.duration:.0f} s")

    while time.time() - start < a.duration:
        time.sleep(max(0.0, tick - time.time()))
        tick += 1
        now = time.time()
        c = counters()
        dt = max(1e-3, now - prev_t)
        u1 = (c[0] - prev[0]) * 8 / dt / CAP_BPS
        u2 = (c[1] - prev[1]) * 8 / dt / CAP_BPS
        prev, prev_t = c, now
        hist.append(u1)
        f = fc.predict(hist) if fc else None
        phase = ""

        if not acted and pending is None:
            if a.mode == "predictive" and f is not None and f >= a.threshold:
                tm = read_json("traffic_matrix.json") or {}
                d_mbps, f_now = float(tm.get("D", 0)), float(tm.get("F", 0))
                f_exp = max(f_now, f * CAP_BPS / 1e6 - d_mbps)
                pid = f"p{int(now * 1000)}"
                write_json("proposal.json", {
                    "id": pid, "action": "prefer_direct_AF", "created": now,
                    "forecast_util": round(f, 3),
                    "expected_mbps": {"F": round(f_exp, 2), "D": round(d_mbps, 2)}})
                pending = (pid, now)
                events.update(trigger_t=now, forecast_at_trigger=round(f, 3), proposal_id=pid)
                phase = "proposal"
                print(f"   >> prediksi {f:.0%} >= {a.threshold:.0%}: usulan {pid} dikirim ke twin "
                      f"(F={f_exp:.1f} Mbps, D={d_mbps:.1f} Mbps)")
            elif a.mode == "reactive":
                high = high + 1 if u1 >= a.reactive_threshold else 0
                if high >= 2:
                    events["trigger_t"] = now
                    print(f"   >> utilisasi terukur {u1:.0%} selama 2 s: reroute langsung")
                    commit(events)
                    acted, phase = True, "commit"

        if pending:
            r = read_json("result.json")
            if r and r.get("proposal_id") == pending[0]:
                events["result_t"] = time.time()
                events["twin_result"] = r
                print(f"   << twin: {'LOLOS' if r.get('passed') else 'GAGAL'} "
                      f"(validasi {r.get('validation_s')} s)")
                if r.get("passed"):
                    commit(events)
                    phase = "commit"
                else:
                    events["rejected"] = True
                    phase = "rejected"
                acted, pending = True, None
            elif now - pending[1] > a.twin_timeout:
                events["twin_timeout"] = True
                print("   !! twin tidak menjawab, usulan dibatalkan")
                acted, pending = True, None
                phase = "timeout"

        rows.append([round(now - start, 2), round(u1, 4), round(u2, 4),
                     "" if f is None else round(f, 4), phase])
        print(f"t={now - start:5.1f}s  A1-B1={u1:5.0%}  A1-F1={u2:5.0%}"
              + (f"  prediksi={f:5.0%}" if f is not None else ""))

    with open(os.path.join(a.out, "timeline.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t", "util_eth1", "util_eth2", "forecast", "phase"])
        w.writerows(rows)
    events["end"] = time.time()
    with open(os.path.join(a.out, "events.json"), "w") as fh:
        json.dump(events, fh, indent=2)
    if a.mode == "ecmp":
        set_ecmp(False)
    if te_active():
        set_te(False)
        wait_next_hop("10.0.1.2")
    print(f"Selesai. Data disimpan di {a.out}")


if __name__ == "__main__":
    main()
