#!/usr/bin/env python3
"""Uji kegagalan link mendadak (unannounced) saat kebijakan agent aktif.

Per run:
  - agent mode predictive + loadgen skenario peak dijalankan
    (agent memindahkan trafik F ke link A1-F1 sekitar detik ke-30)
  - detik ke-45 beban: link A1-F1 diputus (ip link set eth2 down di A1)
  - detik ke-55 beban: link dipulihkan
  - probe 10x per detik: next-hop A1 dan B1 menuju F1 (192.168.6.1)
    micro-loop = A1 meneruskan ke B1 SEMENTARA B1 meneruskan balik ke A1
  - ping A1 -> F1 tiap 0,2 detik untuk mengukur durasi putus
Output: <out>/probe.csv, <out>/ping.csv, <out>/fault.json"""
import argparse, csv, json, os, re, subprocess, threading, time

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCRIPTS = os.path.dirname(os.path.abspath(__file__))
A1, B1 = "clab-live-wan-A1", "clab-live-wan-B1"
NH_B1, NH_F1, NH_A1 = "10.0.1.2", "10.0.6.1", "10.0.1.1"


def dexec(c, *cmd, timeout=10):
    try:
        return subprocess.run(["docker", "exec", c, *cmd], capture_output=True,
                              text=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        return ""


def nh(c):
    m = re.search(r"via (\S+)", dexec(c, "ip", "route", "get", "192.168.6.1"))
    return m.group(1) if m else "none"


def bgp_state():
    try:
        j = json.loads(dexec(A1, "vtysh", "-c", "show ip bgp summary json"))
        return j["ipv4Unicast"]["peers"]["10.0.6.1"]["state"]
    except (ValueError, KeyError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--fail-at", type=float, default=45)
    ap.add_argument("--restore-at", type=float, default=55)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    agent = subprocess.Popen(["python3", os.path.join(SCRIPTS, "te_agent.py"), "--mode",
                              "predictive", "--duration", "82", "--out", a.out],
                             stdout=open(os.path.join(a.out, "agent.log"), "w"),
                             stderr=subprocess.STDOUT)
    time.sleep(3)
    load = subprocess.Popen(["python3", os.path.join(SCRIPTS, "loadgen.py"), "--scenario",
                             "peak", "--out", a.out])
    t0 = time.time()
    stop = threading.Event()
    probe, pings = [], []

    def route_probe():
        while not stop.is_set():
            t = time.time()
            r = {}
            ths = [threading.Thread(target=lambda c=c: r.__setitem__(c, nh(c))) for c in (A1, B1)]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
            loop = r[A1] == NH_B1 and r[B1] == NH_A1
            probe.append([round(t - t0, 2), r[A1], r[B1], int(loop)])
            time.sleep(max(0.0, 0.1 - (time.time() - t)))

    def ping_probe():
        while not stop.is_set():
            t = time.time()
            out = dexec(A1, "ping", "-c", "1", "-W", "1", "192.168.6.1", timeout=3)
            pings.append([round(t - t0, 2), int(" 0% packet loss" in out)])
            time.sleep(max(0.0, 0.2 - (time.time() - t)))

    workers = [threading.Thread(target=route_probe), threading.Thread(target=ping_probe)]
    for w in workers:
        w.start()

    time.sleep(max(0.0, t0 + a.fail_at - time.time()))
    fail_t = time.time()
    dexec(A1, "ip", "link", "set", "eth2", "down")
    print(f"!! detik {fail_t - t0:.1f}: link A1-F1 DIPUTUS")
    time.sleep(max(0.0, t0 + a.restore_at - time.time()))
    restore_t = time.time()
    dexec(A1, "ip", "link", "set", "eth2", "up")
    print(f"!! detik {restore_t - t0:.1f}: link A1-F1 DIPULIHKAN")

    load.wait()
    agent.wait()
    stop.set()
    for w in workers:
        w.join()

    with open(os.path.join(a.out, "probe.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "nh_A1", "nh_B1", "microloop"])
        w.writerows(probe)
    with open(os.path.join(a.out, "ping.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "ok"])
        w.writerows(pings)

    fr, rr = fail_t - t0, restore_t - t0
    after = [p for p in probe if p[0] >= fr]
    failover = next((p[0] - fr for p in after if p[1] == NH_B1), None)
    ping_after = [p for p in pings if p[0] >= fr]
    first_ok = next((p[0] for p in ping_after if p[1] == 1), None)
    in_fault = [p for p in probe if fr <= p[0] <= rr]
    loops = [p for p in probe if p[3] == 1]
    blackhole = [p for p in in_fault if p[1] not in (NH_B1, NH_F1)]
    ping_fault = [p for p in pings if fr <= p[0] <= rr + 5]

    with open(os.path.join(a.out, "events.json")) as f:
        ev = json.load(f)
    with open(os.path.join(a.out, "loadgen.json")) as f:
        lg = json.load(f)
    off = lg["start"] - t0
    seg_fault = [s for s in lg["f_segments"]
                 if fr <= s["t"] + off + 5 and s["t"] + off <= rr + 5]
    sf_lost = sum(s.get("lost_packets") or 0 for s in seg_fault)
    sf_pk = sum(s.get("packets") or 0 for s in seg_fault)

    t_wait = time.time()
    bgp_up = None
    while time.time() - t_wait < 180:
        if bgp_state() == "Established":
            bgp_up = round(time.time() - restore_t, 2)
            break
        time.sleep(1)

    res = {"fail_at_s": round(fr, 2), "restore_at_s": round(rr, 2),
           "te_committed_before_fail": "commit_t" in ev and ev["commit_t"] < fail_t,
           "failover_to_B1_s": round(failover, 3) if failover is not None else None,
           "ping_outage_s": round(first_ok - fr, 3) if first_ok is not None else None,
           "ping_loss_fault_window_pct": round(100 * (1 - sum(p[1] for p in ping_fault)
                                                      / len(ping_fault)), 2) if ping_fault else None,
           "microloop_samples": len(loops),
           "microloop_duration_s_approx": round(0.1 * len(loops), 2),
           "blackhole_samples_during_fault": len(blackhole),
           "loss_F_fault_window_pct": round(100 * sf_lost / sf_pk, 3) if sf_pk else None,
           "loss_F_total_pct": lg.get("loss_F_pct"),
           "d_retransmits": lg.get("d_retransmits"),
           "bgp_reestablish_after_restore_s": bgp_up,
           "probe_samples": len(probe)}
    with open(os.path.join(a.out, "fault.json"), "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
