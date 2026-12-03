#!/usr/bin/env python3
"""Shadow Twin sync + what-if validator (v2).

Tiap detik:
  1. Ambil state Live WAN; samakan shaping (tc) dan kebijakan TE di A2-F2.
  2. Ambil proposal.json dari Live. Jika ada usulan baru:
     terapkan di twin -> ukur konvergensi -> uji beban 3 detik (iperf3 UDP)
     -> kirim hasil (lolos/gagal) ke Live lewat POST /result.
Semua kejadian dicatat ke twin_sync_log.jsonl."""
import json, os, re, subprocess, time, urllib.request

LIVE = "http://100.80.241.46:8000"
CAP_MBPS = 10.0          # kapasitas tiap link (sama dengan TBF di Live)
UTIL_LIMIT = 0.8         # batas utilisasi 80%
PROBE_SECS = 3
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "twin_sync_log.jsonl")
A2 = "clab-shadow-twin-A2"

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

applied_qdisc = {}
handled = set()
grace_until = 0.0


def log(rec):
    rec["time"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")


def twin(node):
    return f"clab-shadow-twin-{node[0]}2"


def dexec(container, *cmd, timeout=20):
    return subprocess.run(["docker", "exec", container, *cmd],
                          capture_output=True, text=True, timeout=timeout)


def http_get(path):
    try:
        with urllib.request.urlopen(LIVE + path, timeout=10) as r:
            return json.load(r)
    except Exception:
        return None


def http_post(path, data):
    req = urllib.request.Request(LIVE + path, data=json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status


def te_active():
    out = dexec(A2, "vtysh", "-c", "show running-config").stdout
    return "neighbor 10.0.6.1 route-map TE-AGENT in" in out


def set_te(on):
    dexec(A2, "vtysh", *(TE_ON if on else TE_OFF))


def next_hop():
    m = re.search(r"via (\S+)", dexec(A2, "ip", "route", "get", "192.168.6.1").stdout)
    return m.group(1) if m else None


def wait_next_hop(target, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if next_hop() == target:
            return round(time.time() - t0, 3)
        time.sleep(0.2)
    return None


def sync_qdisc(node, iface, q):
    sig = (q.get("rate"), q.get("burst"), q.get("latency")) if q.get("shaped") else None
    if applied_qdisc.get((node, iface), "init") == sig:
        return None
    c = twin(node)
    dexec(c, "tc", "qdisc", "del", "dev", iface, "root")
    if sig:
        r = dexec(c, "tc", "qdisc", "add", "dev", iface, "root", "tbf",
                  "rate", sig[0], "burst", sig[1], "latency", sig[2])
        if r.returncode != 0:
            return f"GAGAL {c} {iface}: {r.stderr.strip()}"
    applied_qdisc[(node, iface)] = sig
    return f"{c} {iface}: " + (f"TBF {sig[0]}" if sig else "tanpa shaping")


def start_probe(dst, mbps):
    return subprocess.Popen(["docker", "run", "--rm", "--network", f"container:{A2}",
                             "networkstatic/iperf3", "-c", dst, "-u", "-l", "1400", "-b", f"{mbps}M",
                             "-t", str(PROBE_SECS), "-J"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def probe_loss(p):
    out, _ = p.communicate(timeout=PROBE_SECS + 30)
    try:
        end = json.loads(out)["end"]
        s = end.get("sum") or end.get("sum_received") or {}
        return float(s.get("lost_percent"))
    except (ValueError, KeyError, TypeError):
        return None


def validate(prop):
    global grace_until
    t0 = time.time()
    print(f"   >> menguji proposal {prop['id']} di twin ...")
    set_te(True)
    conv = wait_next_hop("10.0.6.1")
    ping = dexec(A2, "ping", "-c", "3", "-q", "192.168.6.1").stdout
    m = re.search(r"(\d+)% packet loss", ping)
    ping_ok = bool(m) and int(m.group(1)) == 0
    exp = prop.get("expected_mbps", {})
    f_mbps, d_mbps = float(exp.get("F", 0)), float(exp.get("D", 0))
    pf = start_probe("192.168.6.1", f_mbps) if f_mbps > 0 else None
    pd = start_probe("192.168.4.1", d_mbps) if d_mbps > 0 else None
    loss_f = probe_loss(pf) if pf else 0.0
    loss_d = probe_loss(pd) if pd else 0.0
    util_eth2, util_eth1 = f_mbps / CAP_MBPS, d_mbps / CAP_MBPS
    checks = {
        "route_moved": conv is not None,
        "loop_free_ping": ping_ok,
        "loss_F_below_1pct": loss_f is not None and loss_f < 1.0,
        "loss_D_below_1pct": loss_d is not None and loss_d < 1.0,
        "util_below_80pct": max(util_eth1, util_eth2) <= UTIL_LIMIT,
    }
    passed = all(checks.values())
    if passed:
        grace_until = time.time() + 30
    else:
        set_te(False)
        wait_next_hop("10.0.1.2")
    res = {"proposal_id": prop["id"], "passed": passed, "checks": checks,
           "convergence_s": conv, "loss_F_pct": loss_f, "loss_D_pct": loss_d,
           "util_eth1_pred": round(util_eth1, 3), "util_eth2_pred": round(util_eth2, 3),
           "validation_s": round(time.time() - t0, 3)}
    try:
        http_post("/result", res)
    except Exception as e:
        res["post_error"] = str(e)
    log({"event": "validation", **res})
    print(f"   >> proposal {prop['id']}: {'LOLOS' if passed else 'GAGAL'} "
          f"(konvergensi {conv} s, loss F {loss_f}%, loss D {loss_d}%, "
          f"validasi {res['validation_s']} s)")


def main():
    print(f"Twin sync v2 jalan. Sumber: {LIVE}. Ctrl+C untuk berhenti.")
    last_seq = None
    while True:
        prop = http_get("/proposal.json")
        if prop and prop.get("id") not in handled:
            handled.add(prop.get("id"))
            if prop.get("action") == "prefer_direct_AF":
                validate(prop)

        live = http_get("/state.json")
        if live is None:
            print("Live WAN tidak terjangkau, coba lagi ...")
            time.sleep(2)
            continue
        if live["seq"] != last_seq:
            last_seq = live["seq"]
            changes = []
            for node, nd in live["nodes"].items():
                for iface, q in nd["qdisc"].items():
                    msg = sync_qdisc(node, iface, q)
                    if msg:
                        changes.append(msg)
            live_te = bool(live.get("te_policy_active"))
            if time.time() > grace_until and te_active() != live_te:
                set_te(live_te)
                changes.append(f"{A2}: kebijakan TE " + ("dipasang" if live_te else "dicabut"))
            nh_live = live.get("path_A1_F1", {}).get("next_hop")
            nh_twin = next_hop()
            status = "SINKRON" if nh_live == nh_twin else "BEDA JALUR"
            print(f"[{time.strftime('%H:%M:%S')}] live_seq={last_seq} {status} "
                  f"(next-hop live={nh_live}, twin={nh_twin}, te_live={live_te})")
            for c in changes:
                print("   ->", c)
            log({"event": "sync", "live_seq": last_seq, "status": status,
                 "next_hop_live": nh_live, "next_hop_twin": nh_twin, "changes": changes})
        time.sleep(1)


if __name__ == "__main__":
    main()
