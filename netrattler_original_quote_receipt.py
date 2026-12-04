"""Pinnacle native prematch provenance, no provider-name or score-based remapping."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

EXACT_SOURCE = "pinnacle:exact_fixture"
SCHEMA = "netrattler-original-opening-v1"


def _timestamp(x):
    if not isinstance(x, str):
        raise ValueError("explicit timezone required")
    t = datetime.fromisoformat(x.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("explicit timezone required")
    return t.astimezone(timezone.utc)


def _price(x):
    if isinstance(x, bool):
        raise ValueError("invalid price")
    d = Decimal(str(x))
    if not d.is_finite() or not Decimal("1.01") <= d <= Decimal(50):
        raise ValueError("invalid price")
    return d


def _side(market, selection):
    tag = str(selection or "").strip().upper()
    if market == "over25" and tag in {"YES", "OVER", "OVER 2.5"}:
        return "totals_2_5", "over_2_5", "2.5"
    if market == "1x2" and tag in {"1", "X", "2"}:
        return "1x2", {"1":"home", "X":"draw", "2":"away"}[tag], None
    return None


def native_prices(markets, match_id, observed_at):
    """Snapshot the exact provider response, preserving contradictory quotes as absent."""
    fixture = str(match_id or "")
    if not fixture.isdecimal():
        return {}
    found = {}
    for row in markets:
        if not isinstance(row, dict) or str(row.get("matchupId") or "") != fixture or type(row.get("period")) is not int or row["period"] != 0:
            continue
        market = row.get("type")
        for q in row.get("prices") or ():
            if not isinstance(q, dict):
                continue
            side = q.get("designation")
            points = q.get("points")
            if market == "moneyline" and side in {"home","draw","away"} and points is None:
                key = ("1x2", side, None)
            elif market == "total" and side == "over" and str(points) == "2.5":
                key = ("totals_2_5", "over_2_5", "2.5")
            else:
                continue
            try:
                found.setdefault(key, set()).add(_price(q.get("price")))
            except (InvalidOperation, ValueError):
                continue
    observed = _timestamp(observed_at).isoformat()
    return {"fixture_id": fixture, "observed_at": observed,
            "prices": {"|".join(str(v or "") for v in key): str(next(iter(xs)))
                       for key, xs in found.items() if len(xs) == 1}}


def opening_receipt(pm, response, market, selection, decision_at):
    if not isinstance(pm, dict) or not isinstance(response, dict):
        return None
    if pm.get("source") == "oddspapi_recovery" or pm.get("_pinnacle_id") or pm.get("_oddspapi_fixture_id"):
        return None
    selected = _side(market, selection)
    native = response.get("_native_prematch_quotes")
    if not selected or not isinstance(native, dict):
        return None
    fixture = str(pm.get("match_id") or "")
    if not fixture.isdecimal() or fixture != str(response.get("match_id") or "") or fixture != native.get("fixture_id"):
        return None
    try:
        kickoff = _timestamp(pm.get("starts"))
        observed = _timestamp(native.get("observed_at"))
        decision = _timestamp(decision_at)
        if not observed <= decision < kickoff:
            return None
        key = "|".join(str(v or "") for v in selected)
        odds = _price((native.get("prices") or {}).get(key))
    except (InvalidOperation, ValueError, TypeError, AttributeError):
        return None
    return dict(schema=SCHEMA, quote_verified=True, provider="pinnacle", fixture_id=fixture,
                bookmaker="pinnacle", market=selected[0], selection=selected[1], line=selected[2],
                odds=str(odds), observed_at=observed.isoformat(), kickoff_at=kickoff.isoformat(),
                decision_at=decision.isoformat())


def eligible_offer(tip, market, selection):
    """Return the exact observed price for arbitration; never relabel another quote."""
    q = tip.get("_original_pinnacle_quote")
    if not isinstance(q, dict) or q.get("schema") != SCHEMA or q.get("quote_verified") is not True:
        return None
    if q.get("provider") != "pinnacle" or q.get("bookmaker") != "pinnacle" or not str(q.get("fixture_id") or "").isdecimal():
        return None
    if _side(market, selection) != (q.get("market"), q.get("selection"), q.get("line")):
        return None
    if any(tip.get(k) for k in ("estimated", "estimated_odds", "synthetic", "_synthetic", "price_calculated")):
        return None
    try:
        observed, decision, ko = (_timestamp(q.get(k)) for k in ("observed_at","decision_at","kickoff_at"))
        if not observed <= decision < ko or _timestamp(tip.get("_kickoff")) != ko:
            return None
        return _price(q.get("odds"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def attach_persisted_receipt(tip_data, selected_tip, selected_at):
    """Persist only the exact offer that survived final bookmaker/price arbitration."""
    if selected_tip.get("_source") != EXACT_SOURCE or selected_tip.get("_no_real_odds"):
        return False
    for field in ("bookmaker","book","bookie","odds_source"):
        v = selected_tip.get(field)
        if v and str(v).strip().casefold() not in {"pinnacle", EXACT_SOURCE}:
            return False
    if tip_data.get("bookie") and str(tip_data["bookie"]).strip().casefold() != "pinnacle":
        return False
    sel = tip_data.get("tip")
    market = tip_data.get("market")
    offered = eligible_offer(selected_tip, market, sel)
    if offered is None:
        return False
    try:
        q = selected_tip["_original_pinnacle_quote"]
        if any(_price(v) != offered for v in (tip_data.get("odds"), selected_tip.get("oddsYes"))):
            return False
        for field in ("bookmaker_odds", "odds", "odd", "price"):
            if selected_tip.get(field) is not None and _price(selected_tip[field]) != offered:
                return False
        if selected_tip.get("selection") and _side(market, selected_tip["selection"]) != _side(market, sel):
            return False
        at = _timestamp(selected_at)
        if not _timestamp(q["decision_at"]) <= at < _timestamp(q["kickoff_at"]):
            return False
    except (InvalidOperation, ValueError, TypeError, KeyError):
        return False
    prior = tip_data.get("learning_features")
    if prior is not None and not isinstance(prior, dict):
        return False
    allowed = ("schema","quote_verified","provider","fixture_id","bookmaker","market","selection",
               "line","odds","observed_at","kickoff_at","decision_at")
    saved = {k:q[k] for k in allowed}
    saved["selected_at"] = at.isoformat()
    tip_data["learning_features"] = {**(prior or {}), "original_opening_quote": saved}
    tip_data["bookie"] = "Pinnacle"
    return True
