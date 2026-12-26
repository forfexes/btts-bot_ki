"""Preserve an already-observed Pinnacle correlated single-market source.

Diagnostic provenance only: native related matchup and outcome IDs do not
constitute a bookmaker-issued quote ID, a public-price receipt, or permission
to send a card. No provider/database/Telegram calls occur here.
"""
from datetime import datetime, timezone
import math

OBSERVATION = "_correlated_market_observation"
FIXED_LABELS = frozenset({
    "both teams to score & over 2.5 goals", "both teams to score and over 2.5 goals",
    "both teams to score & over 2.5", "both teams to score and over 2.5",
    "btts & over 2.5", "btts and over 2.5",
})
VARIABLE_LABELS = frozenset({"both teams to score and total goals",
                             "both teams to score & total goals",
                             "btts and total goals", "btts & total goals"})


def _id(x):
    # Observed native numeric IDs, not generated hashes or labels.
    if type(x) is int and x > 0:
        return x
    if (isinstance(x, str) and x.isascii() and x.isdecimal()
            and 0 < len(x) <= 18 and int(x) > 0 and str(int(x)) == x):
        return int(x)
    return None


def _label(x):
    return " ".join(str(x or "").strip().lower().replace(",", ".").split()).rstrip("?")


def _utc(x):
    if not isinstance(x, str):
        return None
    try:
        stamp = datetime.fromisoformat(x.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return None
        return stamp.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _finite_price(x):
    try:
        num = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if not isinstance(x, bool) and math.isfinite(num) and 1 < num < 100 else None


def observed_related_market(parent_id, sub, market, price, decimal, received_at):
    """Return only explicit correlated FT occurrence/outcome identity, else None.

    This is called after the existing related-market response arrives. The
    caller supplies its actual local UTC receipt/capture time (not a claimed
    bookmaker-issued quote timestamp). A native quote_id is NOT fabricated.
    """
    if not all(isinstance(x, dict) for x in (sub, market, price)):
        return None
    parent, matchup, outcome = _id(parent_id), _id(sub.get("id")), _id(price.get("participantId"))
    if None in (parent, matchup, outcome) or parent == matchup:
        return None
    for k in ("parentId", "parentMatchupId"):
        if k in sub and _id(sub[k]) != parent:
            return None
    if type(market.get("period")) is not int or market["period"] != 0:
        return None
    special = sub.get("special") if isinstance(sub.get("special"), dict) else {}
    direct_label, special_label = _label(sub.get("description")), _label(special.get("description"))
    if direct_label and special_label and direct_label != special_label:
        return None
    desc = special_label or direct_label
    if desc not in FIXED_LABELS and desc not in VARIABLE_LABELS:
        return None
    parts = sub.get("participants")
    if not isinstance(parts, list):
        return None
    matches = [p for p in parts if isinstance(p, dict) and _id(p.get("id")) == outcome]
    if len(matches) != 1:
        return None
    name = _label(matches[0].get("name"))
    allowed = {"yes & over 2.5", "yes and over 2.5"}
    if desc in FIXED_LABELS:
        allowed.add("yes")
    if name not in allowed:
        return None
    designation = _label(price.get("designation"))
    if designation and designation != name and designation != "yes":
        return None
    # A conflicting numeric line in either level cannot be ignored.
    for scope in (market, price):
        for key in ("points", "line"):
            if key in scope and scope[key] is not None:
                try:
                    if isinstance(scope[key], bool) or float(scope[key]) != 2.5:
                        return None
                except (TypeError, ValueError, OverflowError):
                    return None
    value = _finite_price(decimal)
    raw = price.get("price")
    if value is None or type(raw) not in (int, float) or not math.isfinite(raw):
        return None
    capture = _utc(received_at)
    if capture is None or not isinstance(received_at, str) or not received_at.endswith(("+00:00", "Z")):
        return None
    return {
        "source": "pinnacle:related",
        "native_parent_matchup_id": parent,
        "native_market_matchup_id": matchup,
        "native_outcome_participant_id": outcome,
        "market_description": desc,
        "outcome_name": name,
        "period": 0,
        "line": 2.5,
        "market": "btts_over_2_5",
        "selection": "yes",
        "raw_provider_price": raw,
        "decimal_price": value,
        "received_at_utc": capture.isoformat(),
        "status": "observed_source_evidence_only_not_public_quote_receipt",
    }


def attach_candidate_observation(tip, odds, fixture):
    """Copy diagnostic source evidence to the existing exact native candidate.

    No publication or model gate changes. Never attach when the legacy
    fuzzy-match lookup selected a different parent, a fallback supplied the
    scalar, candidate price/fixture changed, or kickoff is not verified.
    """
    if not all(isinstance(x, dict) for x in (tip, odds, fixture)):
        return tip
    proof = odds.get(OBSERVATION)
    if not isinstance(proof, dict) or proof.get("status") != "observed_source_evidence_only_not_public_quote_receipt":
        return tip
    if tip.get("market") != "combo" or _label(tip.get("tip")) != "btts + over 2.5":
        return tip
    parent = _id(fixture.get("match_id"))
    if parent is None or parent != _id(odds.get("match_id")) or parent != proof.get("native_parent_matchup_id"):
        return tip
    if fixture.get("_pinnacle_id") is not None and _id(fixture["_pinnacle_id"]) != parent:
        return tip
    if odds.get("_combo_source") not in (None, "", "pinnacle:related"):
        return tip
    if tip.get("_source") != "pinnacle:related":
        return tip
    home, away = fixture.get("home"), fixture.get("away")
    if (not all(isinstance(x, str) and x.strip() == x and x for x in (home, away))
            or home == away or tip.get("match") != f"{home} vs {away}"):
        return tip
    fixture_start = _utc(fixture.get("starts"))
    kickoff = _utc(tip.get("_kickoff"))
    capture = _utc(proof.get("received_at_utc"))
    if fixture_start is None or kickoff != fixture_start or capture is None or capture >= kickoff:
        return tip
    val = _finite_price(proof.get("decimal_price"))
    if val is None or any(_finite_price(x) != val for x in (odds.get("btts_over25_yes"),
                                                             tip.get("oddsYes"), tip.get("odds"))):
        return tip
    result = dict(tip)
    result[OBSERVATION] = {**proof, "ordered_home": home, "ordered_away": away,
                           "kickoff_utc": kickoff.isoformat()}
    return result


def validate_correlated_combo_receipt(tip, *, now=None, historical=False):
    """Validate the dedicated card's independently verified correlated receipt.

    The diagnostic observation above deliberately cannot satisfy this gate.
    The caller must supply the existing independently proven sportsbook offer,
    exact fixture, market/line/outcome and observation time; none is inferred.
    """
    if not isinstance(tip, dict) or tip.get("market") != "combo":
        raise ValueError("wrong correlated market")
    if _label(tip.get("tip")) != "btts + over 2.5":
        raise ValueError("wrong correlated selection")
    if tip.get("selection") not in (None, "") and _label(tip["selection"]) not in (
            "yes", "btts + over 2.5"):
        raise ValueError("conflicting correlated selection")
    features = tip.get("features") if isinstance(tip.get("features"), dict) else {}
    for scope in (tip, features):
        if (any(scope.get(k) for k in ("_no_real_odds", "_synthetic", "synthetic",
                "estimated_odds", "estimated", "odds_calculated", "model_odds",
                "price_calculated", "combined_quote_calculated",
                "builder_odds_estimated_from_legs"))
                or scope.get("combined_odds_observed") is False
                or scope.get("odds_observed") is False
                or str(scope.get("price_type") or "").strip().lower() in {
                    "synthetic", "estimated", "model", "model_odds",
                    "derived_builder", "calculated_from_leg_odds"}):
            raise ValueError("estimated or contradictory correlated receipt")
    if tip.get("combined_odds_observed") is not True or tip.get("odds_observed") is not True:
        raise ValueError("verified correlated quote receipt missing")
    qid = tip.get("combined_quote_id")
    if (not isinstance(qid, str) or not qid.strip() or qid.strip() != qid
            or tip.get("quote_id") != qid or len(qid) > 200):
        raise ValueError("native correlated quote ID missing")
    if features.get("combined_quote_id") is not None and features["combined_quote_id"] != qid:
        raise ValueError("conflicting correlated quote ID")
    fixture, home, away = (_id(tip.get(k)) for k in ("fixture_id", "home_id", "away_id"))
    if (None in (fixture, home, away) or home == away
            or _id(tip.get("quote_fixture_id")) != fixture
            or not isinstance(tip.get("fixture_provider"), str)
            or not tip["fixture_provider"].strip()):
        raise ValueError("correlated native fixture identity missing")
    if (tip.get("quote_market") != "btts_over_2_5"
            or tip.get("quote_selection") != "yes"
            or type(tip.get("quote_period")) is not int or tip["quote_period"] != 0
            or isinstance(tip.get("quote_line"), bool) or tip.get("quote_line") != 2.5):
        raise ValueError("wrong correlated quoted market or line")
    bookmaker = tip.get("bookmaker")
    if (not isinstance(bookmaker, str) or not bookmaker.strip() or len(bookmaker) > 100
            or bookmaker.strip().lower() in {"model", "espn", "fotmob", "apifootball",
                "api-football", "statsbomb", "forebet", "synthetic", "estimated"}):
        raise ValueError("verified named bookmaker missing")
    value = _finite_price(tip.get("combined_odds"))
    if value is None or any(_finite_price(tip[k]) != value
            for k in ("odds", "oddsYes", "total_odds") if k in tip and tip[k] is not None):
        raise ValueError("conflicting single correlated price")
    raw = tip.get("quote_observed_at")
    observed = _utc(raw)
    if observed is None or not isinstance(raw, str) or not raw.endswith(("+00:00", "Z")):
        raise ValueError("verified UTC quote observation missing")
    stamps = [_utc(tip[k]) for k in ("commence_time", "kickoff_utc", "_kickoff", "kickoff", "starts", "time_utc")
              if k in tip and tip[k] not in (None, "")]
    if not stamps or None in stamps or len(set(stamps)) != 1:
        raise ValueError("correlated kickoff identity missing or conflicting")
    kickoff = stamps[0]
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("invalid current time")
    if observed > now or observed >= kickoff:
        raise ValueError("correlated quote observed after kickoff/current time")
    if historical:
        if kickoff > now:
            raise ValueError("historical result cannot precede kickoff")
    elif kickoff <= now or (now - observed).total_seconds() > 12 * 3600:
        raise ValueError("correlated quote no longer pre-match/current")
    return value, bookmaker.strip()


def trusted_correlated_receipt(tip):
    """Production trust boundary, intentionally closed until a verified adapter.

    The existing correlated sources currently supply scalar prices, and the
    retained source observation does not contain an independently authorised
    native bookmaker receipt. A caller's arbitrary quote fields, source label
    or environment variable cannot establish that authority. No live route
    can open from diagnostic evidence. Synthetic transport QA mocks this
    boundary; a later reviewed source adapter must implement real verification.
    """
    return False
