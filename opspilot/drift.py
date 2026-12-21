"""Distribution-shift tests (C10, lecture 10 slide 14).

PSI (Population Stability Index) on categorical features (incident kind / triage symptom / tools used)
  PSI = sum_i (cur_i - ref_i) * ln(cur_i / ref_i);  > 0.1 = shift worth acting on (lecture threshold)
KS two-sample test on continuous features (alert length, session duration): p < 0.05 = different
distributions.
"""
from __future__ import annotations

import math
from collections import Counter

from scipy.stats import ks_2samp


def psi(ref: list, cur: list, eps: float = 1e-4) -> float:
    cats = set(ref) | set(cur)
    rc, cc = Counter(ref), Counter(cur)
    total = 0.0
    for c in cats:
        r = max(rc[c] / max(len(ref), 1), eps)
        q = max(cc[c] / max(len(cur), 1), eps)
        total += (q - r) * math.log(q / r)
    return round(total, 4)


def ks(ref: list[float], cur: list[float]) -> dict:
    if len(ref) < 5 or len(cur) < 5:
        return {"statistic": None, "pvalue": None}
    r = ks_2samp(ref, cur)
    return {"statistic": round(float(r.statistic), 4), "pvalue": float(r.pvalue)}


def drift_report(ref_rows: list[dict], cur_rows: list[dict]) -> dict:
    kind = lambda r: r.get("kind") or r.get("scenario", "?")
    return {
        "n_ref": len(ref_rows), "n_cur": len(cur_rows),
        "psi_incident_kind": psi([kind(r) for r in ref_rows], [kind(r) for r in cur_rows]),
        "ks_alert_length": ks([r["alert_len"] for r in ref_rows], [r["alert_len"] for r in cur_rows]),
        "ks_session_seconds": ks([r["secs"] for r in ref_rows], [r["secs"] for r in cur_rows]),
    }
