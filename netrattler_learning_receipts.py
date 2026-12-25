"""Compact exact learning receipts from already-observed native result evidence.

No network/DB, no name or timestamp inference. Never changes settlement status.
"""
from datetime import datetime, timezone
import re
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
    keys=("fixture_provider","fixture_id","home_id","away_id","kickoff","quote_id","quote_observed_at",
          "match","category","market","selection","tip","line","side","team")
    return {"leg":{k:original[k] for k in keys if k in original},
            "status":outcome,"result_source":"apifootball_settlement",
            "result_fixture_id":_id(receipt["fixture_id"]),
            "result_native_receipt":{k:receipt[k] for k in ("provider","fixture_id","home_id","away_id","kickoff","status")},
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
    category=str(leg.get("category") or "").strip().lower()
    score_cats={"btts","btts_ht","over_goals","half_goals_1st","half_goals_2nd","match_goals","result","double_chance"}
    team_cats={"corners","team_corners","match_corners","team_cards","match_cards","team_shots","match_sot"}
    if category and category not in (score_cats if row["result_evidence_kind"]=="score" else team_cats):
        return False
    return bool(native_receipt_matches(leg,native)
                and _id(row.get("result_fixture_id"))==_id(native.get("fixture_id")))
