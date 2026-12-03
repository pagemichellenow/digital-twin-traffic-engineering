#!/usr/bin/env bash
# Menyusun folder repo GitHub di Downloads Mac: ~/Downloads/dt-repo
set -e
cd /home/michelleilonna/digital-twin-traffic-engineering
DL=/Users/michelleilonna/Downloads
R=$DL/dt-repo
BUNDLE=$(ls -t $DL/twin_bundle*.tar.gz 2>/dev/null | head -1)
if [ -z "$BUNDLE" ]; then echo "GAGAL: twin_bundle.tar.gz tidak ada di Downloads"; exit 1; fi
rm -rf "$R"; mkdir -p "$R"/{live-wan,shadow-twin,scripts,model,results/peak,results/flash,results/fault,results/congestion_baseline,data}
TMP=$(mktemp -d); tar xzf "$BUNDLE" -C "$TMP"
cp topology.clab.yml "$R/live-wan/"; cp -r configs "$R/live-wan/"
cp "$TMP/twin.clab.yml" "$R/shadow-twin/"; cp -r "$TMP/configs-twin" "$R/shadow-twin/"
cp "$TMP/scripts/twin_sync.py" "$R/scripts/"
cp scripts/*.py scripts/*.sh "$R/scripts/"
cp model/* "$R/model/"
for s in peak flash; do cp results/exp_$s/summary.csv results/exp_$s/per_run.csv results/exp_$s/*.png "$R/results/$s/"; done
cp results/fault/fault_summary.csv results/fault/fig_fault.png "$R/results/fault/"
cp results/2026*/summary.csv "$R/results/congestion_baseline/" 2>/dev/null || true
cp results/exp/summary.csv "$R/results/congestion_baseline/pilot_udp_3runs_summary.csv" 2>/dev/null || true
tar czf "$R/data/results_raw.tar.gz" results
gzip -c "$TMP/twin_sync_log.jsonl" > "$R/data/twin_sync_log.jsonl.gz"
cp "$DL/README.md" "$R/README.md" 2>/dev/null || cp "$(ls -t $DL/README*.md | head -1)" "$R/README.md"
rm -rf "$TMP"
echo "Selesai. Isi folder:"
find "$R" -type f | sed "s#$R/##" | sort
echo "Jumlah file: $(find "$R" -type f | wc -l)"
