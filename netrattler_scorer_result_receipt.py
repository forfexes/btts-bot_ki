"""Exact native scorer-result evidence for original Goal card edits; no I/O."""
from decimal import Decimal, InvalidOperation
import json
from collections.abc import Mapping

from netrattler_learning_receipts import native_apif_receipt, native_receipt_matches, _id


TRANSIENT = "_native_scorer_measurements"
RECEIPT = "native_scorer_result"
SOURCE = "apifootball_settlement"


def _decimal(value):
    if isinstance(value, bool):
        return None
    try:
        out=Decimal(str(value))
        return out if out.is_finite() else None
    except (InvalidOperation,ValueError,TypeError):
        return None


def _score_contract(tip):
    return (tip.get("market")=="scorer" and tip.get("prop_market")=="score"
            and _decimal(tip.get("prop_line"))==Decimal("0.5") and tip.get("prop_side")=="over")


def _grade(receipt):
    goals=receipt.get("goals")
    minutes=receipt.get("minutes")
    if type(goals) is not int or goals<0 or type(minutes) is not int or minutes<=0:
        return None
    return "win" if goals>=1 else "loss"


def measurements(payload, fx):
    """Only the already received strict full-squad payload, never inferred zero."""
    from netrattler_apif_history import verified_fixture_player_rows
    native=native_apif_receipt(fx)
    if not native:
        return []
    rows=verified_fixture_player_rows(payload,fx)
    output=[]
    for row in rows:
        if type(row.get("is_home")) is not bool:
            continue
        team_id=native["home_id"] if row["is_home"] else native["away_id"]
        receipt={"source":SOURCE,"fixture":native,"player_id":_id(row.get("player_id")),
                 "player_team_id":team_id,"player_name":row.get("player_name"),
                 "player_team":row.get("team"),"goals":row.get("goals"),"minutes":row.get("minutes")}
        if receipt["player_id"] and _grade(receipt):
            output.append(receipt)
    return output


def capture(tip, result, status):
    """Select one independently measured scorer receipt agreeing with legacy grade."""
    if not _score_contract(tip) or status not in ("win","loss") or not isinstance(result,Mapping):
        return None
    raw=result.get("raw")
    if not isinstance(raw,Mapping) or raw.get("source")!=SOURCE or result.get("result_source")!=SOURCE:
        return None
    native=raw.get("_native_learning_result")
    if not isinstance(native,Mapping) or _id(raw.get("event_id"))!=_id(native.get("fixture_id")):
        return None
    observations=raw.get(TRANSIENT,[])
    if not isinstance(observations,list):
        return None
    found=[m for m in observations if isinstance(m,Mapping) and m.get("fixture")==native
           and m.get("player_name")==tip.get("player_name") and m.get("player_team")==tip.get("player_team")]
    if len(found)!=1 or _grade(found[0])!=status:
        return None
    return dict(found[0])


def without_transient(result):
    if isinstance(result,Mapping) and isinstance(result.get("raw"),Mapping) and TRANSIENT in result["raw"]:
        return {**result,"raw":{k:v for k,v in result["raw"].items() if k!=TRANSIENT}}
    return result


def restore_missing_scorer_identity(state,settled):
    """Reconstruct only a proved omitted identity from the same original issued card."""
    original=state["original"]
    tip=settled.get("tip_payload") or {}
    raw=settled.get("raw") or {}
    proof=raw.get(RECEIPT)
    result=settled.get("match_result")
    if isinstance(result,str):
        try:result=json.loads(result)
        except (ValueError,TypeError):result=None
    rr=result.get("raw") if isinstance(result,Mapping) else None
    issue=state.get("telegram_issue_receipt")
    def check(condition):
        if not condition:
            raise ValueError("Unverified exact scorer result identity")
    check(state.get("family")=="goal" and not original.get("legs") and _score_contract(tip))
    check(original.get("market")=="GOAL SCORER" and original.get("selection")=="SPIELER TRIFFT")
    check(isinstance(issue,Mapping) and issue.get("source")=="telegram.sendPhoto"
          and str(issue.get("chat_id"))==str(state.get("chat_id"))==str(tip.get("telegram_chat_id"))
          and _id(issue.get("message_id"))==_id(state.get("message_id"))==_id(tip.get("telegram_msg_id"))
          and bool(_id(issue.get("message_id"))))
    check(all(tip.get(k)==original.get(k) and tip.get(k) for k in ("match","player_name","player_team")))
    check(_decimal(tip.get("odds")) is not None and _decimal(tip.get("odds"))>1
          and _decimal(tip.get("odds"))==_decimal(original.get("odds")))
    check(isinstance(proof,Mapping) and proof.get("source")==SOURCE and _grade(proof)==settled.get("status")
          and isinstance(rr,Mapping) and rr.get("source")==SOURCE and result.get("result_source")==SOURCE)
    native=rr.get("_native_learning_result")
    check(native_receipt_matches(original,native) and proof.get("fixture")==native
          and _id(rr.get("event_id"))==_id(original.get("fixture_id"))==_id(raw.get("result_fixture_id"))
          and raw.get("result_source")==SOURCE)
    check(_id(proof.get("player_id"))==_id(original.get("player_id")) and bool(_id(proof.get("player_id")))
          and _id(proof.get("player_team_id"))==_id(original.get("player_team_id"))
          and _id(proof.get("player_team_id")) in {_id(original.get("home_id")),_id(original.get("away_id"))}
          and proof.get("player_name")==original.get("player_name")
          and proof.get("player_team")==original.get("player_team"))
    check(rr.get("match_date")==tip.get("date")==str(native.get("kickoff"))[:10])
    return {**tip,"fixture_id":original["fixture_id"],"quote_id":original["quote_id"]}
