"""Plausibility guard for legacy football singles with misplaced decimal odds."""
import re


def impossible_legacy_single_quote(market, odds):
    """Treat >=100 as unpriced for the known 1X2/Over families, not builders."""
    code = re.sub(r"[^a-z0-9]", "", str(market or "").casefold())
    if code not in {"1x2", "over25", "over15ht"}:
        return False
    try:
        return float(str(odds).replace(",", ".")) >= 100.0
    except (TypeError, ValueError):
        return False
