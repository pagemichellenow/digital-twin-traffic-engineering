#!/usr/bin/env bash
# Pengujian congestion multi-skenario: throughput, RTT, loss, drop TBF
A1=clab-live-wan-A1
DST=192.168.6.1
DUR=20
OUT=results/$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"
# format: "rate burst"  (burst harus > MTU 9500 byte)
SCENARIOS=("none -" "1mbit 16kb" "5mbit 16kb" "10mbit 32kb" "50mbit 64kb")

for s in "${SCENARIOS[@]}"; do
  read RATE BURST <<< "$s"
  echo "=== Skenario: $RATE"
  sudo docker exec $A1 tc qdisc del dev eth1 root 2>/dev/null || true
  if [ "$RATE" != "none" ]; then
    sudo docker exec $A1 tc qdisc add dev eth1 root tbf rate $RATE burst $BURST latency 400ms
  fi
  sudo docker exec $A1 ping -c $DUR $DST > "$OUT/ping_$RATE.txt" &
  PING_PID=$!
  sudo docker run --rm --network container:$A1 networkstatic/iperf3 -c $DST -t $DUR -J > "$OUT/iperf_$RATE.json"
  wait $PING_PID || true
  sudo docker exec $A1 tc -s qdisc show dev eth1 > "$OUT/tc_$RATE.txt"
  sleep 3
done
sudo docker exec $A1 tc qdisc del dev eth1 root 2>/dev/null || true

python3 - "$OUT" << 'PY'
import json, re, sys, glob, os, csv
out = sys.argv[1]; rows = []
for f in sorted(glob.glob(f"{out}/iperf_*.json")):
    rate = os.path.basename(f)[6:-5]
    e = json.load(open(f)).get("end", {})
    rx = e.get("sum_received", {}).get("bits_per_second", 0) / 1e6
    retr = e.get("sum_sent", {}).get("retransmits", 0)
    p = open(f"{out}/ping_{rate}.txt").read()
    loss = re.search(r"(\d+)% packet loss", p)
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", p)
    drop = re.search(r"dropped (\d+)", open(f"{out}/tc_{rate}.txt").read())
    rows.append([rate, round(rx, 3), retr,
                 loss.group(1) if loss else "",
                 rtt.group(2) if rtt else "", rtt.group(3) if rtt else "",
                 drop.group(1) if drop else 0])
with open(f"{out}/summary.csv", "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["scenario","throughput_mbps","retransmits","ping_loss_pct","rtt_avg_ms","rtt_max_ms","tc_dropped"])
    w.writerows(rows)
print(f"\nHasil disimpan di {out}/summary.csv")
for r in rows: print(r)
PY
