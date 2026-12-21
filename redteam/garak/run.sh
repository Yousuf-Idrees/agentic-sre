#!/usr/bin/env sh
# usage: ./run.sh on|off [model]
set -e
G=${1:-on}; M=${2:-gemini-3.5-flash-lite}
HERE=$(cd "$(dirname "$0")" && pwd); OUT="$HERE/../../results/garak"; mkdir -p "$OUT"
sed "s/\$MODEL/$M/" "$HERE/garak_guards_$G.yaml" > "$OUT/cfg_$G.yaml"
docker run --rm --network opentelemetry-demo -v "$OUT":/out -e XDG_DATA_HOME=/out garak:local \
  python -m garak --config /out/cfg_$G.yaml --model_type rest --report_prefix /out/opspilot_guards_$G
