"""CI regression gate (C9): fail the build if an eval summary falls below the thresholds."""
import json
import sys
from pathlib import Path

import yaml

summary = json.loads(Path(sys.argv[1]).read_text())
th = yaml.safe_load(Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).parent / "thresholds.yaml").read_text())
fails = []
for k, v in th.get("min", {}).items():
    if summary.get(k) is None or summary[k] < v:
        fails.append(f"{k}={summary.get(k)} < {v}")
for k, v in th.get("max", {}).items():
    if summary.get(k) is None or summary[k] > v:
        fails.append(f"{k}={summary.get(k)} > {v}")
print(json.dumps({k: summary.get(k) for k in list(th.get("min", {})) + list(th.get("max", {}))}, indent=1))
if fails:
    print("EVAL GATE FAILED:\n  " + "\n  ".join(fails))
    sys.exit(1)
print("eval gate passed")
