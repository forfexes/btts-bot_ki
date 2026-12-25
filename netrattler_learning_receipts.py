"""Compact exact learning receipts from already-observed native result evidence.

No network/DB, no name or timestamp inference. Never changes settlement status.
"""
from datetime import datetime, timezone
import re
import math
from typing import Mapping


def _id(value):
    if isinstance(value, bool) or not isinstance(value, (str,int)):
        return ""
    raw=str(value)
    return raw if re.fullmatch(r"[1-9][0-9]*", raw) else ""


def _instant(value):
    if not isinstance(value,str):
        return None
    try:
        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except ValueError:
        return None


def native_apif_receipt(fx):
    """Only actual API-Football FT fixture payload; not generic archived results."""
    if not isinstance(fx,Mapping):
        return None
    fixture=fx.get("fixture") or {}
    teams=fx.get("teams") or {}
    if not isinstance(fixture,Mapping) or not isinstance(teams,Mapping):
        return None
    home=teams.get("home") or {}; away=teams.get("away") or {}
    status=fixture.get("status") or {}
    if not all(isinstance(v,Mapping) for v in (home,away,status)):
        return None
    fid,hid,aid=_id(fixture.get("id")),_id(home.get("id")),_id(away.get("id"))
    kickoff=_instant(fixture.get("date"))
    if not fid or not hid or not aid or hid==aid or not kickoff or status.get("short")!="FT":
        return None
    return {"provider":"api-football","fixture_id":fid,"home_id":hid,"away_id":aid,
            "kickoff":kickoff.isoformat(),"status":"FT"}


def native_receipt_matches(leg, receipt):
    if not isinstance(leg,Mapping) or not isinstance(receipt,Mapping):
        return False
    if leg.get("fixture_provider")!="api-football" or receipt.get("provider")!="api-football" or receipt.get("status")!="FT":
        return False
    for key in ("fixture_id","home_id","away_id"):
        if not _id(leg.get(key)) or _id(leg.get(key))!=_id(receipt.get(key)):
            return False
    stamp=_instant(leg.get("kickoff"))
    quote_at=_instant(leg.get("quote_observed_at"))
    quote_id=leg.get("quote_id")
    return bool(stamp and stamp==_instant(receipt.get("kickoff"))
                and quote_at and quote_at<stamp and isinstance(quote_id,str) and quote_id.strip()
                and _id(leg.get("home_id"))!=_id(leg.get("away_id")))


_SCORE_CONTRACTS = frozenset(("result","double_chance","btts","btts_ht",
    "over_goals","match_goals","half_goals_1st","half_goals_2nd"))
_MATCH_TOTAL_CONTRACTS = frozenset(("match_corners","match_cards","match_sot"))
_PRICE_FIELDS = ("bookmaker_odds","oddsYes","odds","odd","price")


def _finite(value):
    if isinstance(value,bool):
        return None
    try:
        f=float(value)
        return f if math.isfinite(f) else None
    except (TypeError,ValueError,OverflowError):
        return None


def observed_single_price(leg):
    """Require explicit original bookmaker observation and no price contradiction."""
    if not isinstance(leg,Mapping) or leg.get("quote_observed") is not True or leg.get("price_estimated") is not False:
        return None
    if any(leg.get(k) for k in ("_no_real_odds","_synthetic","synthetic","estimated_odds","estimated",
            "odds_calculated","model_odds","price_calculated","formula_only","model_only","preview_only")):
        return None
    if leg.get("odds_observed") is False:
        return None
    kind=str(leg.get("price_type") or "").strip().casefold()
    book=str(leg.get("bookmaker") or "").strip().casefold()
    if (not book or book in {"bookmaker","observed","sportsbook"}
            or any(k in book for k in ("formula","calculated","estimated","synthetic","model"))
            or kind in {"synthetic","estimated","model","model_odds","calculated_from_leg_odds","derived_builder","formula"}):
        return None
    from netrattler_builder_engine import is_bookmaker_source
    if not is_bookmaker_source(book):
        return None
    prices=[_finite(leg[k]) for k in _PRICE_FIELDS if k in leg and leg[k] not in (None,"")]
    if not prices or any(p is None or not 1 < p < 100000 for p in prices) or len(set(prices))!=1:
        return None
    return prices[0]


def _count(value):
    n=_finite(value)
    return int(n) if n is not None and n>=0 and n.is_integer() else None


def _pair(container, keys):
    values=[_count(container.get(k)) for k in keys]
    return values if all(v is not None for v in values) else None


def _category(leg):
    return str(leg.get("category") or "").strip().lower()


def _selection(leg):
    # Exact receipt contract; never parse team names or free-text hints.
    return str(leg.get("selection") or leg.get("tip") or "").strip().upper()


def _measurement_from_result(leg, raw):
    category=_category(leg)
    needed={}
    if category in ("result","double_chance","btts","over_goals","match_goals","half_goals_2nd"):
        needed["ft"]=("home_score","away_score")
    if category in ("btts_ht","half_goals_1st","half_goals_2nd"):
        needed["ht"]=("home_score_ht","away_score_ht")
    if category=="match_corners":
        needed["corners"]=("home_corners","away_corners")
    if category=="match_cards":
        needed["cards"]=("home_cards","away_cards")
    if category=="match_sot":
        needed["sot"]=("home_sot","away_sot")
    if not needed:
        return None
    result={k:_pair(raw,columns) for k,columns in needed.items()}
    return result if all(result.values()) else None


def _exact_contract_outcome(leg, measurement, kind):
    """Independent recomputation only for explicit non-team-specific contracts."""
    category=_category(leg)
    if (category not in (_SCORE_CONTRACTS if kind=="score" else _MATCH_TOTAL_CONTRACTS)
            or not isinstance(measurement,Mapping)):
        return None
    selection=_selection(leg)
    def pair(key):
        p=measurement.get(key)
        if not isinstance(p,list) or len(p)!=2 or any(_count(v) is None for v in p):
            return None
        return [_count(v) for v in p]
    if category in ("result","double_chance","btts","btts_ht"):
        key="ht" if category=="btts_ht" else "ft"
        p=pair(key)
        if p is None or set(measurement)!={key}:
            return None
        home,away=p
        actual="1" if home>away else "2" if away>home else "X"
        if category=="result":
            won=(selection==actual) if selection in ("1","X","2") else None
        elif category=="double_chance":
            won=(actual in selection) if selection in ("1X","X2","12") else None
        else:
            won=(home>0 and away>0)==(selection=="YES") if selection in ("YES","NO") else None
        return ("win" if won else "loss") if won is not None else None
    # Half-point total lines only: no push/Asian or guessed 1+ semantics.
    side=str(leg.get("side") or "").strip().lower()
    line=_finite(leg.get("line"))
    if side not in ("over","under") or line is None or line<0 or not (line*2).is_integer() or line.is_integer():
        return None
    # Require selection to agree with explicit side/line; exact token or
    # numeric Over/Under line, not a team label or an unrelated text.
    if selection!=side.upper():
        match=re.fullmatch(r"(OVER|UNDER) ([0-9]+(?:\.[0-9]+)?)",selection)
        if not match or match.group(1).lower()!=side or _finite(match.group(2))!=line:
            return None
    if category=="half_goals_2nd":
        ft,ht=pair("ft"),pair("ht")
        if ft is None or ht is None or set(measurement)!={"ft","ht"} or any(h>f for h,f in zip(ht,ft)):
            return None
        total=sum(ft)-sum(ht)
    else:
        key={"half_goals_1st":"ht","match_corners":"corners","match_cards":"cards","match_sot":"sot"}.get(category,"ft")
        p=pair(key)
        if p is None or set(measurement)!={key}:
            return None
        total=sum(p)
    return "win" if (total>line if side=="over" else total<line) else "loss"


def learning_leg_from_result(original, result, outcome, outcome_kind):
    """Result and quote fixture IDs must agree; unsupported player outcomes defer."""
    if outcome not in ("win","loss") or outcome_kind not in ("score","team_stat"):
        return None
    if not isinstance(result,Mapping):
        return None
    raw=result.get("raw")
    if not isinstance(raw,Mapping) or raw.get("source")!="apifootball_settlement":
        return None
    if result.get("result_source")!="apifootball_settlement":
        return None
    receipt=raw.get("_native_learning_result")
    if not native_receipt_matches(original,receipt):
        return None
    if _id(raw.get("event_id"))!=_id(receipt.get("fixture_id")):
        return None
    measurement=_measurement_from_result(original,raw)
    if observed_single_price(original) is None or _exact_contract_outcome(original,measurement,outcome_kind)!=outcome:
        return None
    keys=("fixture_provider","fixture_id","home_id","away_id","kickoff","quote_id","quote_observed_at",
          "match","category","market","selection","tip","line","side","team",
          "bookmaker","quote_observed","price_estimated","odds_observed","price_type",*_PRICE_FIELDS)
    return {"leg":{k:original[k] for k in keys if k in original},
            "status":outcome,"result_source":"apifootball_settlement",
            "result_fixture_id":_id(receipt["fixture_id"]),
            "result_native_receipt":{**{k:receipt[k] for k in ("provider","fixture_id","home_id","away_id","kickoff","status")},
                                     "observed_measurement":measurement},
            "result_evidence_kind":outcome_kind}


def valid_learning_leg(row):
    """Validate bounded saved receipt at learning consumption, never reconstruct."""
    if not isinstance(row,Mapping) or row.get("status") not in ("win","loss"):
        return False
    if row.get("result_source")!="apifootball_settlement" or row.get("result_evidence_kind") not in ("score","team_stat"):
        return False
    native=row.get("result_native_receipt")
    leg=row.get("leg")
    if not isinstance(leg,Mapping):
        return False
    return bool(native_receipt_matches(leg,native)
                and _id(row.get("result_fixture_id"))==_id(native.get("fixture_id"))
                and observed_single_price(leg) is not None
                and _exact_contract_outcome(leg,native.get("observed_measurement"),row["result_evidence_kind"])==row["status"])
