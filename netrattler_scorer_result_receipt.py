"""Exact native scorer-result evidence for original Goal card edits; no I/O."""
from decimal import Decimal, InvalidOperation
import json
import unicodedata
from collections.abc import Mapping

from netrattler_learning_receipts import native_apif_receipt, native_receipt_matches, _id, _instant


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
        league=fx.get("league")
        if isinstance(league,Mapping):
            receipt["_competition"]={k:league[k] for k in ("name","country") if isinstance(league.get(k),str) and league[k].strip()}
        if receipt["player_id"] and _grade(receipt):
            output.append(receipt)
    return output


def _official_short_name(full, measured):
    """Exact provider first-initial format, never an identity lookup."""
    if not isinstance(full, str) or not isinstance(measured, str):
        return False
    original=unicodedata.normalize("NFC",full).split(" ")
    observed=unicodedata.normalize("NFC",measured).split(" ")
    if (len(original)<2 or any(not name for name in original)
            or len(original[0])<2 or not original[0].isalpha()
            or not original[0][0].isupper()):
        return False
    return observed==[original[0][0]+".",*original[1:]]


def _native_closed_short_match(tip,native,observations):
    """Opt-in recovery from one exact APIF native player ID in a verified FT squad."""
    keys=("fixture_id","home_id","away_id","player_id","player_team_id")
    if (tip.get("fixture_provider")!="api-football" or native.get("provider")!="api-football"
            or native.get("status")!="FT" or not all(_id(tip.get(k)) for k in keys)
            or not _instant(tip.get("kickoff"))
            or _instant(tip["kickoff"])!=_instant(native.get("kickoff"))
            or _id(tip["home_id"])==_id(tip["away_id"])
            or _id(tip["player_team_id"]) not in {_id(tip["home_id"]),_id(tip["away_id"])}
            or any(_id(tip[k])!=_id(native.get(k)) for k in keys[:3])):
        return None
    player_id=_id(tip["player_id"])
    candidates=[m for m in observations if isinstance(m,Mapping) and
                _id(m.get("player_id"))==player_id]
    if len(candidates)!=1:
        return None
    measured=candidates[0]
    if (measured.get("fixture")!=native or measured.get("source")!=SOURCE or _id(measured.get("player_team_id"))!=_id(tip["player_team_id"])
            or measured.get("player_team")!=tip.get("player_team")
            or not _official_short_name(tip.get("player_name"),measured.get("player_name"))
            or any(isinstance(m,Mapping) and m.get("fixture")==native and
                   m.get("player_name")==tip.get("player_name") for m in observations)):
        return None
    return measured


def capture(tip, result, status, *, allow_closed_short_name=False):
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
    short_name=False
    if not found and allow_closed_short_name:
        measured=_native_closed_short_match(tip,native,observations)
        if measured is not None:
            found=[measured]
            short_name=True
    if len(found)!=1 or _grade(found[0])!=status:
        return None
    proof=dict(found[0])
    if short_name:
        proof["original_player_name"]=tip["player_name"]
    if not _tip_native_agrees(tip,native,proof):
        return None
    proof.pop("_competition",None)
    return proof



def _score_pair(result):
    values=tuple(_decimal(result.get(k)) for k in ("home_score","away_score"))
    if any(v is None or v<0 or v!=v.to_integral_value() for v in values):
        return None
    return tuple(int(v) for v in values)


def _complete_ht(container, ft):
    values=[container.get(k) for k in ("home_score_ht","away_score_ht")]
    if any(v in (None,"") for v in values):
        return False,None
    values=[_decimal(v) for v in values]
    if any(v is None or v<0 or v!=v.to_integral_value() or v>score
           for v,score in zip(values,ft)):
        return True,None
    return True,tuple(int(v) for v in values)


def _consistent_complete_ht(containers, ft):
    observed=[]
    for container in containers:
        present,pair=_complete_ht(container,ft)
        if present:
            if pair is None:
                return False
            observed.append(pair)
    return len(set(observed))<=1


def _tip_native_agrees(tip,native,proof):
    explicit={key:native.get(key) for key in ("fixture_id","home_id","away_id")}
    explicit.update(player_id=proof.get("player_id"),player_team_id=proof.get("player_team_id"))
    return (not any(tip.get(key) not in (None,"") and (not _id(tip[key]) or _id(tip[key])!=_id(value))
                    for key,value in explicit.items())
            and tip.get("fixture_provider") in (None,"","api-football")
            and (tip.get("kickoff") in (None,"") or
                 bool(_instant(tip["kickoff"]) and _instant(tip["kickoff"])==_instant(native.get("kickoff")))))


def _canonical_apif_agrees(raw, native):
    """A different non-APIF event ID is harmless; APIF identity must agree."""
    nested=raw.get("_native_learning_result")
    namespaces={"api-football","api_football","apifootball",SOURCE}
    tagged=any(str(raw.get(k) or "").strip().casefold() in namespaces for k in
               ("source","_result_table","fixture_provider","provider"))
    tagged=tagged or isinstance(nested,Mapping) and nested.get("provider")=="api-football"
    explicit=raw.get("native_fixture_id")
    if explicit not in (None,"") and _id(explicit)!=_id(native.get("fixture_id")):
        return False
    if not tagged:
        return True
    for key in ("event_id","fixture_id"):
        if raw.get(key) not in (None,"") and _id(raw[key])!=_id(native.get("fixture_id")):
            return False
    if isinstance(nested,Mapping) and nested.get("provider")=="api-football":
        for key in ("fixture_id","home_id","away_id"):
            if _id(nested.get(key))!=_id(native.get(key)):
                return False
        if not _instant(nested.get("kickoff")) or _instant(nested.get("kickoff"))!=_instant(native.get("kickoff")):
            return False
    return True


def _competition_agrees(tip, canonical, candidate, competition, home, away, day):
    # Use the exact settlement category and exceptional competition exclusion.
    from netrattler_settlement_v16_final import (_category_flags, _wrong_competition_for_confirmed_melbourne_men,
                                                unpack, norm)
    if not isinstance(competition,Mapping):
        return False
    name=competition.get("name")
    country=competition.get("country")
    permitted={norm(name),norm(str(country or "")+" - "+str(name or ""))} if name else set()
    rows=(unpack(tip),unpack(canonical),unpack(candidate))
    known=[row.get("league") for row in rows if row.get("league")]
    if known and (not permitted or any(norm(v) not in permitted for v in known)):
        return False
    if _category_flags(rows[0].get("league") or name,home,away)!=_category_flags(name,home,away):
        return False
    if any(_wrong_competition_for_confirmed_melbourne_men(tip,row,home,away,day) for row in rows[1:]):
        return False
    return True


def capture_independent(tip, result, results, status, *, allow_closed_short_name=False):
    """Recover exact native scorer evidence without replacing canonical FT/HT."""
    if not _score_contract(tip) or status not in ("win","loss") or not isinstance(result,Mapping):
        return None
    day=tip.get("date")
    home,away=result.get("home"),result.get("away")
    chosen_raw=result.get("raw")
    if (not all(isinstance(v,str) and v for v in (day,home,away))
            or tip.get("match")!=home+" vs "+away
            or not isinstance(chosen_raw,Mapping) or chosen_raw.get("match_date")!=day
            or chosen_raw.get("home_team")!=home or chosen_raw.get("away_team")!=away):
        return None
    scores=_score_pair(result)
    if scores is None or _score_pair(chosen_raw)!=scores:
        return None
    candidates=[]
    comparable=[result,chosen_raw]
    for raw in results:
        if not isinstance(raw,Mapping) or tuple(raw.get(k) for k in ("match_date","home_team","away_team"))!=(day,home,away):
            continue
        if _score_pair(raw)!=scores:
            return None
        comparable.append(raw)
        if raw.get("source")==SOURCE or raw.get("_result_table")==SOURCE:
            if raw.get("source")!=SOURCE or raw.get("_result_table")!=SOURCE:
                return None
            candidates.append(raw)
    if len(candidates)!=1 or not _consistent_complete_ht(comparable,scores):
        return None
    raw=candidates[0]
    native=raw.get("_native_learning_result")
    if (not isinstance(native,Mapping) or native.get("provider")!="api-football" or native.get("status")!="FT"
            or not all(_id(native.get(k)) for k in ("fixture_id","home_id","away_id"))
            or _id(native.get("home_id"))==_id(native.get("away_id"))
            or str(native.get("kickoff") or "")[:10]!=day):
        return None
    for duplicate in results:
        if duplicate is raw or not isinstance(duplicate,Mapping):
            continue
        if duplicate.get("source")==SOURCE or duplicate.get("_result_table")==SOURCE:
            duplicate_native=duplicate.get("_native_learning_result")
            duplicate_native=duplicate_native if isinstance(duplicate_native,Mapping) else {}
            if _id(duplicate.get("event_id"))==_id(native["fixture_id"]) or _id(duplicate_native.get("fixture_id"))==_id(native["fixture_id"]):
                return None
    proof=capture(tip,{**result,"raw":raw,"result_source":SOURCE},status,
                  allow_closed_short_name=allow_closed_short_name)
    if not proof:
        return None
    if "original_player_name" in proof:
        side="home" if _id(proof["player_team_id"])==_id(native["home_id"]) else "away"
        if proof["player_team"]!=(home if side=="home" else away) or proof["goals"]>scores[0 if side=="home" else 1]:
            return None
    if not _canonical_apif_agrees(chosen_raw,native):
        return None
    observations=raw.get(TRANSIENT,[])
    matching=[m for m in observations if isinstance(m,Mapping) and m.get("fixture")==native
              and m.get("player_id")==proof.get("player_id")
              and m.get("player_name")==proof.get("player_name") and m.get("player_team")==proof.get("player_team")]
    competition=matching[0].get("_competition",{}) if len(matching)==1 else None
    if not _competition_agrees(tip,chosen_raw,raw,competition,home,away,day):
        return None
    independent={"source":SOURCE,"event_id":str(raw["event_id"]),
                 "match_date":day,"home_team":home,"away_team":away,
                 "home_score":scores[0],"away_score":scores[1],"competition":competition}
    _,ht=_complete_ht(raw,scores)
    if ht is not None:
        independent.update(home_score_ht=ht[0],away_score_ht=ht[1])
    return {**proof,"independent_result":independent}


def exact_scorer_candidate(tip, result, results):
    """Only a complete original scorer identity and unaggregated evidence.

    The caller must supply the separate, raw-before-merge conflict view.  It
    is deliberately not reconstructed from legacy aggregate rows (zero may
    already have been overwritten there). No new I/O or negative DNP claim.
    """
    if not all(_id(tip.get(k)) for k in
            ("fixture_id", "home_id", "away_id", "player_id", "player_team_id")):
        return None
    found = []
    for status in ("win", "loss"):
        proof = capture_independent(tip, result, results, status)
        if not proof or not native_receipt_matches(tip, proof["fixture"]):
            continue
        native = proof["fixture"]
        team_id = _id(proof["player_team_id"])
        side = next((k for k in ("home", "away") if team_id == _id(native[k+"_id"])), None)
        independent = proof["independent_result"]
        if (not side or tip.get("player_team") != independent[side+"_team"]
                or proof["goals"] > independent[side+"_score"]):
            continue
        found.append((status, proof))
    return found[0] if len(found) == 1 else None


def exact_pending_grade(tip, result, results, observations):
    if observations is None:
        return None
    candidate = exact_scorer_candidate(tip, result, results)
    from netrattler_settlement_v16_final import scorer_observation_conflicts
    return candidate if candidate and not scorer_observation_conflicts(tip, candidate[1], observations) else None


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
    for key in ("fixture_id","home_id","away_id","player_id","player_team_id"):
        if tip.get(key) not in (None,""):
            check(bool(_id(tip[key])) and _id(tip[key])==_id(original.get(key)))
    for key in ("fixture_provider","quote_id"):
        if tip.get(key) not in (None,""):
            check(tip[key]==original.get(key))
    check(_decimal(tip.get("odds")) is not None and _decimal(tip.get("odds"))>1
          and _decimal(tip.get("odds"))==_decimal(original.get("odds")))
    check(isinstance(proof,Mapping) and proof.get("source")==SOURCE and _grade(proof)==settled.get("status")
          and isinstance(rr,Mapping))
    independent=proof.get("independent_result")
    if independent is not None:
        # Canonical score/source remains untouched. Only the exact additive
        # provider receipt may bind this original Goal card.
        native=proof.get("fixture")
        check(isinstance(independent,Mapping) and independent.get("source")==SOURCE
              and _id(independent.get("event_id"))==_id(original.get("fixture_id"))
              and independent.get("match_date")==tip.get("date")
              and (independent.get("home_team"),independent.get("away_team"))==(result.get("home"),result.get("away"))
              and (rr.get("home_team"),rr.get("away_team"))==(result.get("home"),result.get("away"))
              and rr.get("match_date")==independent.get("match_date")
              and tip.get("match")==str(result.get("home"))+" vs "+str(result.get("away"))
              and _score_pair(independent) is not None
              and _score_pair(independent)==_score_pair(result)==_score_pair(rr)
              and _consistent_complete_ht((independent,result,rr),_score_pair(result)))
        proof_day=independent.get("match_date")
        check(native_receipt_matches(original,native)
              and _canonical_apif_agrees(rr,native)
              and _competition_agrees(tip,rr,independent,independent.get("competition"),
                                      result.get("home"),result.get("away"),proof_day))
    else:
        native=rr.get("_native_learning_result")
        check(rr.get("source")==SOURCE and result.get("result_source")==SOURCE
              and native_receipt_matches(original,native) and proof.get("fixture")==native
              and _id(rr.get("event_id"))==_id(original.get("fixture_id"))==_id(raw.get("result_fixture_id"))
              and raw.get("result_source")==SOURCE)
        proof_day=rr.get("match_date")
    name_agrees=proof.get("player_name")==original.get("player_name") and "original_player_name" not in proof
    if independent is not None and proof.get("original_player_name")==original.get("player_name"):
        side="home" if _id(proof.get("player_team_id"))==_id(native.get("home_id")) else "away"
        score=_score_pair(independent)
        name_agrees=(_official_short_name(original.get("player_name"),proof.get("player_name"))
                     and proof.get("player_team")==independent.get(side+"_team")
                     and score is not None and proof["goals"]<=score[0 if side=="home" else 1])
    check(_id(proof.get("player_id"))==_id(original.get("player_id")) and bool(_id(proof.get("player_id")))
          and _id(proof.get("player_team_id"))==_id(original.get("player_team_id"))
          and _id(proof.get("player_team_id")) in {_id(original.get("home_id")),_id(original.get("away_id"))}
          and name_agrees
          and proof.get("player_team")==original.get("player_team"))
    check(proof_day==tip.get("date")==str(native.get("kickoff"))[:10]
          and _tip_native_agrees(tip,native,proof))
    return {**tip,"fixture_id":original["fixture_id"],"quote_id":original["quote_id"]}



def recover_closed_for_edit(row, results, state):
    """Transiently bind an unedited closed scorer to a same-run exact receipt."""
    from netrattler_settlement_v16_final import _category_flags, unpack

    if (state.get("family") != "goal" or row.get("market_group") != "scorer"
            or row.get("status") not in ("win", "loss")
            or row.get("legs_payload") or row.get("leg_count", 1) != 1):
        return None
    raw = row.get("raw")
    tip = row.get("tip_payload")
    if (not isinstance(raw, Mapping) or raw.get("strict_match") is not True
            or RECEIPT in raw or raw.get("telegram_edit_ok") or not isinstance(tip, dict)):
        return None
    canonical = row.get("match_result")
    if isinstance(canonical, str):
        try:
            canonical = json.loads(canonical)
        except ValueError:
            return None
    if not isinstance(canonical, dict):
        return None
    rr = canonical.get("raw")
    if (not isinstance(rr, dict) or not raw.get("result_fixture_id")
            or str(rr.get("fixture_id") or rr.get("event_id") or "") != str(raw["result_fixture_id"])
            or not raw.get("result_source") or canonical.get("result_source") != raw["result_source"]):
        return None
    raw_row = unpack(rr)
    if str(raw_row.get("_result_table") or raw_row.get("source") or "") != raw["result_source"]:
        return None
    if any(row.get(key) not in (None, "") and row[key] != tip.get("date")
           for key in ("tip_date", "match_date")) or _score_pair(canonical) is None:
        return None
    for keys, canonical_keys in ((("result_home", "result_away"), ("home_score", "away_score")),
                                (("ht_home", "ht_away"), ("home_score_ht", "away_score_ht"))):
        provided = [row.get(key) not in (None, "") for key in keys]
        if any(provided) and not all(provided):
            return None
        if all(provided) and any(_decimal(row[key]) is None
                or _decimal(row[key]) != _decimal(canonical.get(canonical_key))
                for key, canonical_key in zip(keys, canonical_keys)):
            return None
    original = state.get("original")
    if not isinstance(original, Mapping) or original.get("legs"):
        return None
    # Missing IDs may bind to the existing immutable original only. Never replace
    # any supplied tip-native identity or persist this temporary selection.
    bound = dict(tip)
    for key in ("fixture_provider", "fixture_id", "home_id", "away_id",
                "player_id", "player_team_id", "kickoff"):
        if bound.get(key) in (None, ""):
            bound[key] = original.get(key)
    proof = capture_independent(bound, canonical, results, row["status"], allow_closed_short_name=True)
    if not proof:
        return None
    league = proof["independent_result"]["competition"].get("name")
    home, away = canonical.get("home"), canonical.get("away")
    for known in (raw_row.get("league"), bound.get("league")):
        if known and _category_flags(known, home, away) != _category_flags(league, home, away):
            return None
    candidate = {**row, "raw": {**raw, RECEIPT: proof}}
    try:
        restore_missing_scorer_identity(state, candidate)
    except (ValueError, TypeError, KeyError):
        return None
    return candidate
