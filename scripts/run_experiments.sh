#!/usr/bin/env bash
# Eksperimen: mode none, reactive, predictive, masing-masing N kali, untuk satu skenario beban.
# Pemakaian (dari folder proyek): sudo ./scripts/run_experiments.sh <N> <peak|flash> ["mode1 mode2 ..."]
N=${1:-3}
SCEN=${2:-peak}
MODES=${3:-"none reactive predictive"}
cd "$(dirname "$0")/.." || exit 1
for i in $(seq 1 "$N"); do
  for mode in $MODES; do
    OUT="results/exp_${SCEN}/${mode}_${i}"
    rm -rf "$OUT"; mkdir -p "$OUT"
    echo "================ [${SCEN}] ${mode} run ${i}/${N}  ($(date +%H:%M:%S)) ================"
    python3 scripts/te_agent.py --mode "$mode" --duration 82 --out "$OUT" > "$OUT/agent.log" 2>&1 &
    AG=$!
    sleep 3
    python3 scripts/loadgen.py --scenario "$SCEN" --out "$OUT"
    wait $AG
    grep -E ">>|<<|!!" "$OUT/agent.log"
    echo "jeda 40 s (reset rute + sinkronisasi twin) ..."
    sleep 40
  done
done
echo "Selesai. Jalankan: sudo python3 scripts/analyze.py --exp results/exp_${SCEN}"
