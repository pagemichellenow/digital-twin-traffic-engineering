#!/usr/bin/env python3
"""Generator beban WAN dari A1.

Aliran D : A1 -> D1 (192.168.4.1), TCP 5 Mbps tetap selama skenario.
Aliran F : A1 -> F1 (192.168.6.1), UDP dengan profil per 5 detik:
           peak  -> naik bertahap (jam sibuk)
           flash -> melonjak mendadak 1 -> 7 Mbps pada detik ke-25 (flash crowd)
Laju yang sedang dikirim ditulis ke telemetry/traffic_matrix.json (telemetri level aliran).
Hasil disimpan ke <out>/loadgen.json."""
import argparse, json, os, subprocess, threading, time

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
TEL = os.path.join(BASE, "telemetry")
A1 = "clab-live-wan-A1"
D_MBPS = 5
PROFILES = {"peak": [1, 1, 2, 2, 3, 3, 4, 4, 5, 6, 7, 7, 7, 7],
            "flash": [1, 1, 1, 1, 1, 7, 7, 7, 7, 7, 7, 7, 7, 7]}
SLOT = 5


def write_tm(f, d):
    os.makedirs(TEL, exist_ok=True)
    tmp = os.path.join(TEL, "traffic_matrix.json.tmp")
    with open(tmp, "w") as fh:
        json.dump({"F": f, "D": d, "t": time.time()}, fh)
    os.replace(tmp, os.path.join(TEL, "traffic_matrix.json"))


def iperf(args):
    r = subprocess.run(["docker", "run", "--rm", "--network", f"container:{A1}",
                        "networkstatic/iperf3", *args, "-J"], capture_output=True, text=True)
    try:
        return json.loads(r.stdout)["end"], None
    except (ValueError, KeyError):
        return None, (r.stderr or r.stdout)[-300:]


def udp(dst, mbps, secs):
    end, err = iperf(["-c", dst, "-u", "-l", "1400", "-b", f"{mbps}M", "-t", str(secs)])
    if end is None:
        return {"error": err}
    s = end.get("sum") or end.get("sum_received") or {}
    return {"lost_packets": s.get("lost_packets"), "packets": s.get("packets"),
            "lost_percent": s.get("lost_percent")}


def tcp(dst, mbps, secs):
    end, err = iperf(["-c", dst, "-b", f"{mbps}M", "-t", str(secs)])
    if end is None:
        return {"error": err}
    ss, sr = end.get("sum_sent", {}), end.get("sum_received", {})
    return {"retransmits": ss.get("retransmits"),
            "sent_mbps": round((ss.get("bits_per_second") or 0) / 1e6, 3),
            "recv_mbps": round((sr.get("bits_per_second") or 0) / 1e6, 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scenario", choices=list(PROFILES), default="peak")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    prof = PROFILES[a.scenario]
    dur = len(prof) * SLOT
    result = {"scenario": a.scenario, "d_mbps": D_MBPS, "d_proto": "tcp",
              "f_proto": "udp", "f_profile": prof, "slot_s": SLOT}
    start = time.time()
    result["start"] = start
    write_tm(prof[0], D_MBPS)
    holder = {}
    th = threading.Thread(target=lambda: holder.update(d=tcp("192.168.4.1", D_MBPS, dur)))
    th.start()
    segs = []
    for k, mbps in enumerate(prof):
        time.sleep(max(0.0, start + k * SLOT - time.time()))
        write_tm(mbps, D_MBPS)
        print(f"loadgen[{a.scenario}] t={time.time() - start:5.1f}s  F={mbps} Mbps (UDP)  "
              f"D={D_MBPS} Mbps (TCP)")
        segs.append({"k": k, "t": k * SLOT, "mbps": mbps, **udp("192.168.6.1", mbps, SLOT - 1)})
    th.join()
    write_tm(0, 0)
    result["f_segments"] = segs
    result["d"] = holder.get("d", {})
    f_lost = sum(s.get("lost_packets") or 0 for s in segs)
    f_pk = sum(s.get("packets") or 0 for s in segs)
    result["loss_F_pct"] = round(100 * f_lost / f_pk, 3) if f_pk else None
    result["d_retransmits"] = result["d"].get("retransmits")
    result["d_recv_mbps"] = result["d"].get("recv_mbps")
    with open(os.path.join(a.out, "loadgen.json"), "w") as fh:
        json.dump(result, fh, indent=2)
    print(f"loadgen selesai: loss F(UDP)={result['loss_F_pct']}%  "
          f"retransmisi D(TCP)={result['d_retransmits']}  D diterima={result['d_recv_mbps']} Mbps")


if __name__ == "__main__":
    main()
