"""Quality gate for stored ML models.

A model is only used at runtime when it demonstrably beats the base rate:
- Brier score on its evaluation set must be below the constant-prediction Brier p*(1-p)
  by at least MIN_SKILL (relative), otherwise it adds noise to the edge calculation;
- ROC-AUC must lie in [MIN_AUC, MAX_AUC]; a very high AUC on match/prop data is a leakage signal;
- the model must not be older than MAX_AGE_DAYS;
- models marked no_skill by the trainer are rejected;
- rows without any meta are legacy and stay allowed (no evidence either way).
Rejected models fall back to the existing Elo/Poisson or empirical estimates.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

MIN_SKILL = float(os.getenv("NETRATTLER_MODEL_MIN_SKILL", "0.005"))
MIN_AUC = float(os.getenv("NETRATTLER_MODEL_MIN_AUC", "0.55"))
MAX_AUC = float(os.getenv("NETRATTLER_MODEL_MAX_AUC", "0.92"))
MAX_AGE_DAYS = int(os.getenv("NETRATTLER_MODEL_MAX_AGE_DAYS", "60"))


def _decode_meta(meta: Any) -> Optional[Dict[str, Any]]:
    for _ in range(3):
        if isinstance(meta, str):
            if not meta.strip():
                return {}
            try:
                meta = json.loads(meta)
            except (TypeError, ValueError):
                return None
        else:
            break
    if meta is None:
        return {}
    return meta if isinstance(meta, dict) else None


def parse_meta(meta: Any) -> Dict[str, Any]:
    return _decode_meta(meta) or {}


def _finite_metric(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def base_brier(pos_rate: float) -> float:
    p = min(max(float(pos_rate), 0.0), 1.0)
    return p * (1.0 - p)


def model_has_skill(meta: Any, now: Optional[datetime] = None) -> Tuple[bool, str]:
    m = _decode_meta(meta)
    if m is None:
        return False, "invalid model meta"
    if not m:
        # Legacy rows without metrics: unknown quality -> keep previous behaviour (allowed).
        return True, "no meta (legacy)"
    if m.get("no_skill") is True:
        return False, "trainer marked no_skill"
    brier = _finite_metric(m.get("brier_score"))
    pos = _finite_metric(m.get("positive_rate"))
    if brier is None or pos is None or not 0.0 <= brier <= 1.0:
        return False, "invalid brier/positive_rate"
    if not (0.0 < pos < 1.0):
        return False, f"degenerate positive_rate {pos}"
    supplied_base = m.get("base_brier")
    if supplied_base in (None, "", 0) and not isinstance(supplied_base, bool):
        base = base_brier(pos)
    else:
        base = _finite_metric(supplied_base)
    if base is None or not 0.0 < base <= 0.25:
        return False, "invalid base_brier"
    if brier >= base * (1.0 - MIN_SKILL):
        return False, f"brier {brier:.4f} not better than base {base:.4f}"
    auc = _finite_metric(m.get("roc_auc"))
    if auc is None or not 0.0 <= auc <= 1.0:
        return False, "invalid roc_auc"
    if auc < MIN_AUC:
        return False, f"auc {auc:.3f} < {MIN_AUC}"
    if auc > MAX_AUC:
        return False, f"auc {auc:.3f} > {MAX_AUC} (leakage suspected)"
    ts = str(m.get("trained_at") or "")
    if ts:
        try:
            t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            age = ((now or datetime.now(timezone.utc)) - t).days
            if age > MAX_AGE_DAYS:
                return False, f"stale ({age} days)"
        except ValueError:
            pass
    return True, "ok"
