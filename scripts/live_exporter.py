#!/usr/bin/env python3
"""Live WAN telemetry exporter v2.
GET  /state.json    : state Live WAN, diperbarui tiap INTERVAL detik
GET  /proposal.json : usulan perubahan rute dari agent (ditulis te_agent.py)
POST /result        : hasil validasi dari Shadow Twin, disimpan ke result.json"""
import json, os, re, subprocess, threading, time, functools
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

NODES = ["A1", "B1", "C1", "D1", "E1", "F1"]
IFACES = ["eth1", "eth2"]
INTERVAL = 5
PORT = 8000
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "telemetry")
os.makedirs(OUT, exist_ok=True)


def dexec(node, *cmd):
    r = subprocess.run(["docker", "exec", f"clab-live-wan-{node}", *cmd],
                       capture_output=True, text=True, timeout=15)
    return r.stdout


def write_json(name, data):
    tmp = os.path.join(OUT, name + ".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, os.path.join(OUT, name))


def read_qdisc(node, iface):
    out = dexec(node, "tc", "-s", "qdisc", "show", "dev", iface)
    d = {"shaped": " tbf " in out}
    m = re.search(r"rate (\S+) burst (\S+) lat (\S+)", out)
    if m:
        d.update(rate=m.group(1), burst=m.group(2), latency=m.group(3))
    m = re.search(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+), overlimits (\d+)", out)
    if m:
        d.update(sent_bytes=int(m.group(1)), sent_pkts=int(m.group(2)),
                 dropped=int(m.group(3)), overlimits=int(m.group(4)))
    m = re.search(r"backlog \S+ (\d+)p", out)
    if m:
        d["backlog_pkts"] = int(m.group(1))
    return d


def read_bgp(node):
    try:
        j = json.loads(dexec(node, "vtysh", "-c", "show ip bgp summary json"))
        peers = j.get("ipv4Unicast", {}).get("peers", {})
        return {ip: {"state": p.get("state"), "pfx_rcd": p.get("pfxRcd")}
                for ip, p in peers.items()}
    except ValueError:
        return {}


def read_path():
    out = dexec("A1", "ip", "route", "get", "192.168.6.1")
    m = re.search(r"via (\S+) dev (\S+)", out)
    return {"dst": "192.168.6.1", "next_hop": m.group(1), "dev": m.group(2)} if m else {}


def read_rtt():
    out = dexec("A1", "ping", "-c", "3", "-q", "192.168.6.1")
    m = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", out)
    loss = re.search(r"(\d+)% packet loss", out)
    return {"rtt_avg_ms": float(m.group(2)) if m else None,
            "loss_pct": int(loss.group(1)) if loss else None}


def read_te_policy():
    out = dexec("A1", "vtysh", "-c", "show running-config")
    return "neighbor 10.0.6.1 route-map TE-AGENT in" in out


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/result":
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            data = json.loads(body)
        except ValueError:
            self.send_error(400)
            return
        data["received_at"] = time.time()
        write_json("result.json", data)
        print(f"   <- hasil twin diterima: proposal {data.get('proposal_id')} "
              f"passed={data.get('passed')}")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")


def serve():
    handler = functools.partial(Handler, directory=OUT)
    ThreadingHTTPServer(("0.0.0.0", PORT), handler).serve_forever()


def main():
    threading.Thread(target=serve, daemon=True).start()
    print(f"Exporter v2 jalan di port {PORT}. Ctrl+C untuk berhenti.")
    seq = 0
    while True:
        seq += 1
        state = {
            "seq": seq,
            "ts": time.time(),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "nodes": {n: {"bgp": read_bgp(n),
                          "qdisc": {i: read_qdisc(n, i) for i in IFACES}}
                      for n in NODES},
            "path_A1_F1": read_path(),
            "probe_A1_F1": read_rtt(),
            "te_policy_active": read_te_policy(),
        }
        write_json("state.json", state)
        print(f"[{state['timestamp']}] seq={seq} rtt={state['probe_A1_F1']['rtt_avg_ms']} ms "
              f"te_policy={state['te_policy_active']}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
