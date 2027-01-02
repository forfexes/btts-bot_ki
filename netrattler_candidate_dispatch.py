"""Durable candidate card receipts in the existing NETRATTLER match-card table.

No schema migration, image blobs or extra tables. Reserve atomically by the
existing card_id primary key; an ambiguous Telegram response never resends.
"""
import hashlib
import math
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import json
import requests
from netrattler_candidate_production import send,VERSION,require_release
from netrattler_clean_card_renderer import _stamp
from netrattler_premium_live_bridge import _split_match,_raw_asset,_book_price
from netrattler_crest_identity import same_club

def _card_id(state):
    key=json.dumps([state["family"],state["chat_id"],state["ticket_id"]],ensure_ascii=False)
    return "candidate-v1-"+hashlib.sha256(key.encode()).hexdigest()

def _reserve_diagnostic(response, items, reserved, parsed, card_id):
    """Fixed-label observation only; never infer an existing card's state."""
    try:
        status = getattr(response, "status_code", None)
        if type(status) is not int:
            label = "transport_or_response_unknown"
        elif 400 <= status < 500:
            # HTTP rejection does not prove that no database write occurred.
            label = "http_rejected"
        elif 500 <= status < 600:
            label = "transport_or_response_unknown"
        elif status in (200, 201) and parsed and type(items) is list and not items:
            # Empty representation with ignore-duplicates; not evidence of the
            # previously stored reservation status or a Telegram delivery.
            label = "existing_card_id"
        elif (status in (200, 201) and parsed and reserved is True
              and type(items) is list and len(items) == 1 and type(items[0]) is dict
              and type(items[0].get("card_id")) is str and items[0]["card_id"] == card_id
              and type(items[0].get("message_id")) is int and items[0]["message_id"] == 0):
            label = "reservation_acknowledged"
        else:
            label = "response_unconfirmed"
        print("CANDIDATE_RESERVE_DIAGNOSTIC=" + label)
    except Exception:
        pass  # Diagnostics must never affect reservation or trigger retries.


class Ledger:
    def __init__(self,cards):
        self.url,self.headers=cards._sb()
        if not self.url or not self.headers:
            raise ValueError("Existing card-history database is unavailable")
    def reserve(self,state):
        card_id=_card_id(state)
        original=state["original"]
        rows=original.get("legs") or [original]
        first=rows[0]
        # Keep these records distinct from the legacy name-matched editor.
        day=_stamp(first["kickoff"]).astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()
        payload={"card_id":card_id,"chat_id":state["chat_id"],"message_id":0,
                 "match":str(first["home"])+" vs "+str(first["away"]),
                 "match_key":card_id,"card_date":day,
                 "entries":[["candidate_v1",{"state":state}]]}
        response=items=None
        parsed=False
        try:
            response=requests.post(self.url,headers={**self.headers,
                 "Prefer":"resolution=ignore-duplicates,return=representation"},
                 params={"on_conflict":"card_id"},json=payload,timeout=15)
            if response.ok:
                items=response.json()
                parsed=True
            else:
                items=[]
            reserved = (isinstance(items,list) and len(items)==1
                        and items[0].get("card_id")==card_id
                        and items[0].get("message_id")==0)
        except (requests.RequestException,ValueError,TypeError,AttributeError):
            reserved = False
        try:
            _reserve_diagnostic(response, items, reserved, parsed, card_id)
        except Exception:
            pass
        return reserved
    def confirm(self,state):
        if type(state.get("message_id")) is not int or state["message_id"]<=0:
            return False
        card_id=_card_id(state)
        try:
            response=requests.patch(self.url,headers={**self.headers,"Prefer":"return=representation"},
                params={"card_id":"eq."+card_id,"message_id":"eq.0"},
                json={"message_id":state["message_id"],
                      "entries":[["candidate_v1",{"state":state}]]},timeout=15)
            items=response.json() if response.ok else []
            return (isinstance(items,list) and len(items)==1
                    and items[0].get("card_id")==card_id
                    and items[0].get("message_id")==state["message_id"])
        except (requests.RequestException,ValueError,TypeError,AttributeError):
            return False

class ExactTransport:
    """Do not retry a POST whose Telegram result is ambiguous."""
    def __init__(self,cards):
        self.cards=cards
        self.issue_receipt=None
    def _send_photo(self,token,chat,caption,payload,log):
        # Only this exact upload may supply the issue time; no stale receipt
        # survives another attempt, even when a response is ambiguous.
        self.issue_receipt=None
        from netrattler_telegram_safe_zone import append_safe_margin,assert_safe_margin
        png=append_safe_margin(payload)
        assert_safe_margin(payload,png)
        try:
            reply=requests.post("https://api.telegram.org/bot"+token+"/sendPhoto",
                 data={"chat_id":chat,"caption":self.cards._telegram_card_caption(caption)},
                 files={"photo":("netrattler.png",png,"image/png")},timeout=25)
            data=reply.json() if reply.ok else {}
            result=data.get("result") if data.get("ok") is True else None
            if (not isinstance(result,dict) or type(result.get("message_id")) is not int
                or result["message_id"]<=0
                or str((result.get("chat") or {}).get("id"))!=str(chat)):
                return None
            # Telegram Message.date is its original Unix timestamp, not our
            # render/insert clock. Missing or malformed dates never become a
            # learning timestamp and do not change the transport outcome.
            stamp=result.get("date")
            if type(stamp) is int and stamp>0:
                try:
                    issued=datetime.fromtimestamp(stamp,timezone.utc)
                    if issued<=datetime.now(timezone.utc):
                        self.issue_receipt={"issued_at":issued.isoformat(),
                                            "source":"telegram.sendPhoto",
                                            "chat_id":str(chat),
                                            "message_id":result["message_id"]}
                except (OverflowError,OSError,ValueError):
                    pass
            return result["message_id"]
        except (requests.RequestException,ValueError,TypeError,AttributeError):
            log("CANDIDATE_SEND_UNCONFIRMED: no retry of ambiguous upload")
            return None

def dispatch(cards,token,chat,family,record,log=print,*,now=None):
    ledger=Ledger(cards)
    transport=ExactTransport(cards)

    def confirm(state):
        issue=transport.issue_receipt
        # Bind response metadata to the *same* original atomic reservation.
        # A successful photo without a trusted date remains a confirmed photo,
        # but produces no learning timestamp.
        if (issue is not None and issue["chat_id"]==state.get("chat_id")
                and issue["message_id"]==state.get("message_id")):
            try:
                rendered=_stamp(state.get("rendered_at")).replace(microsecond=0)
                if _stamp(issue["issued_at"])>=rendered:
                    state=dict(state,telegram_issue_receipt=dict(issue))
            except (ValueError,TypeError,AttributeError):
                pass
        return ledger.confirm(state)

    return send(transport,token,chat,family,record,
                reserve=ledger.reserve,confirm=confirm,log=log,now=now)

def _de(v,d=1):
    return f"{float(v):.{d}f}".replace(".",",")

def corner_stats(row,observed):
    """Drei Kartenwerte nur aus gemessener Eckenhistorie und Modell; fehlt etwas, keine Karte."""
    def num(k):
        try:
            v=float(row.get(k))
            return v if math.isfinite(v) else None
        except (TypeError,ValueError):
            return None
    hf,af=num("home_avg_corners"),num("away_avg_corners")
    ha,aa=num("home_avg_corners_against"),num("away_avg_corners_against")
    exp,prob=num("expected_corners"),num("probability")
    hn,an=int(num("corner_history_home_games") or 0),int(num("corner_history_away_games") or 0)
    line=str(row.get("selection") or row.get("tip") or "").replace(" Ecken","").replace(".",",")
    if None in (hf,af,ha,aa,exp,prob) or min(hn,an)<5 or not line:
        raise ValueError("corner_stats_missing")
    base={"source":"netrattler_corner_history","event_id":str(row["fixture_id"]),"observed_at":observed}
    return {
        "stat_1":dict(base,value=f"H {_de(hf)} · A {_de(af)} (L{min(hn,15)}/L{min(an,15)})"),
        "stat_2":dict(base,value=f"Erwartet {_de(exp)} · geg. {_de(ha)}/{_de(aa)}"),
        "stat_3":dict(base,value=f"{line} · {_de(prob,0)} %"),
    }

def _asset_name(value):
    """Single bounded public sports label; never emit raw URLs or metadata."""
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if not value or len(value) > 120:
        return None
    if not all(ch.isalnum() or ch in " .,'’()-–&" for ch in value):
        return None
    return value


def _asset_native_id(value):
    # Native numeric sports IDs only; no arbitrary identifiers, URLs or tokens.
    if type(value) is int:
        value = str(value)
    if (isinstance(value, str) and 0 < len(value) <= 20
            and value.isascii() and value.isdecimal() and int(value) > 0):
        return value
    return None


def log_multi_asset_failure(family, row, label, exc, log):
    """Exact current leg's identity only; diagnostic cannot alter delivery."""
    if family not in ("builder", "cross_mix", "combo") or label not in ("home", "away", "player"):
        return
    try:
        reason = "asset_loader_error"
        # Fixed messages generated by _raw_asset, never emit arbitrary exception data.
        if isinstance(exc, ValueError):
            for prefix, code in (
                ("Missing authentic image bytes: ", "missing_or_size_bytes"),
                ("Missing verified photo provenance", "missing_photo_provenance"),
                ("Provider asset must have real transparency", "unsupported_transparency_format"),
                ("Undecodable authentic image: ", "undecodable"),
                ("Provider supplied opaque or tiny asset: ", "opaque_or_tiny"),
                ("Empty transparent provider asset: ", "empty_transparent"),
                ("Opaque rectangular sticker masquerading as cutout: ", "opaque_rectangle"),
            ):
                if str(exc).startswith(prefix):
                    reason = code
                    break
        if reason == "missing_photo_provenance" and (
                family not in ("builder", "cross_mix") or label != "player" or
                not all(_asset_native_id(row.get(key)) for key in
                        ("fixture_id", "player_id", "player_team_id"))):
            return
        data = dict(family=family, asset=label, failure_class=reason,
                    home=_asset_name(row.get("home")), away=_asset_name(row.get("away")),
                    fixture_id=_asset_native_id(row.get("fixture_id")))
        if label in ("home", "away"):
            data.update(club=_asset_name(row.get(label)),
                        club_id=_asset_native_id(row.get(label + "_id")))
        else:
            data.update(player_name=_asset_name(row.get("player_name")),
                        player_team=_asset_name(row.get("player_team") or row.get("team")),
                        player_id=_asset_native_id(row.get("player_id")),
                        player_team_id=_asset_native_id(row.get("player_team_id")))
        log("CANDIDATE_ASSET_IDENTITY_DEFERRED " +
            json.dumps({k: v for k, v in data.items() if v is not None},
                       ensure_ascii=True, separators=(",", ":")))
    except Exception:
        pass


def _checked_asset(loader, label, minimum, family, row, log, *, id_origin=None):
    try:
        if label in ("home", "away"):
            from netrattler_crest_identity import official_press_crest_identity, official_press_crest_bytes
            if official_press_crest_identity(row.get(label)):
                # Exact source team/fixture namespace, not a fuzzy club name.
                payload = official_press_crest_bytes(row[label], native_id=row.get(label + "_id") or "",
                                                     fixture_provider=row.get("fixture_provider") or "")
                return _raw_asset(payload, label, minimum)
        return _raw_asset(loader(), label, minimum)
    except (ValueError, RuntimeError, OSError, TypeError, KeyError) as exc:
        if family == "combo" and log is not None:
            log_multi_asset_failure(family, row, label, exc, log)
        if family in ("goal", "corner") and log is not None:
            # Diagnostic only: failure here must not change the asset gate.
            try:
                data = dict(family=family, asset=label,
                            home=_asset_name(row.get("home")),
                            away=_asset_name(row.get("away")),
                            fixture_id=_asset_native_id(row.get("fixture_id")))
                if label in ("home", "away"):
                    data.update(club=_asset_name(row.get(label)),
                                club_id=_asset_native_id(row.get(label + "_id")))
                if family == "goal":
                    player_id = _asset_native_id(row.get("player_id"))
                    data.update(player_name=_asset_name(row.get("player_name")),
                                player_team=_asset_name(row.get("player_team") or row.get("team")),
                                player_id=player_id,
                                player_team_id=_asset_native_id(row.get("player_team_id")),
                                player_id_origin=(id_origin or "source_candidate") if player_id else None)
                log("CANDIDATE_ASSET_IDENTITY_DEFERRED " +
                    json.dumps({k: v for k, v in data.items() if v is not None},
                               ensure_ascii=True, separators=(",", ":")))
            except Exception:
                pass
        raise


def _goal_corner_omit(label, family, row):
    if family not in ("goal","corner","combo"):
        return False
    from netrattler_premium_live_bridge import names_only_identity
    if not names_only_identity(row, player=(label == "player")):
        return False
    field = "player_photo" if label == "player" else label+"_crest"
    row["names_only_"+field] = True
    return True


def _goal_corner_asset(loader, label, minimum, family, row, log, *, id_origin=None):
    """Permit exact-receipt Goal/Corner/Combo cards without missing artwork."""
    # Only emit existing deferred diagnostic if the candidate is actually
    # blocked. A names-only fallback is not itself a delivery failure.
    if family not in ("goal","corner","combo"):
        return _checked_asset(loader,label,minimum,family,row,log,id_origin=id_origin)
    from netrattler_premium_live_bridge import names_only_media_error
    messages=[]
    loaded=False
    def tracked_loader():
        nonlocal loaded
        payload=loader()
        loaded=True
        return payload
    try:
        image = _checked_asset(tracked_loader,label,minimum,family,row,messages.append if log else None,id_origin=id_origin)
        if loaded:
            from netrattler_clean_card_renderer import _logo
            _logo(image,96,96)  # same visible-art contract as the production signature
        return image
    except (ValueError,RuntimeError,OSError,TypeError,KeyError) as exc:
        if loaded and names_only_media_error(exc) and _goal_corner_omit(label,family,row):
            if log is not None:
                try:
                    log("CANDIDATE_ASSET_NAMES_ONLY "+family+" "+label)
                except Exception:
                    pass
            return None
        if log is not None:
            for msg in messages:
                try:
                    log(msg)
                except Exception:
                    pass
        raise


def single_record(cards,tip,family,target_date,*,now=None,asset_failure_log=None):
    """Use the original source receipt; never invent a missing provider ID."""
    if family not in ("goal","corner","player_props","fouls_cards","late_goals","live_halftime","combo"):
        raise ValueError("Not a single selection")
    require_release(family)
    row=dict(tip)
    # Only this actual media-load path may issue omission flags.
    if family in ("goal","corner","combo"):
        for field in ("home_crest","away_crest","player_photo"):
            row.pop("names_only_"+field,None)
    home,away=_split_match(row.get("match") or (str(row.get("home") or "")+" vs "+str(row.get("away") or "")))
    row.update(home=home,away=away)
    if not any(row.get(k) for k in ("bookmaker","book","bookie","odds_source")):
        row["bookmaker"]=row.get("_source") or row.get("source")
    price,book=_book_price(row)
    row.update(bookmaker=book,bookmaker_odds=price)
    if row.get("quote_observed") is not True or row.get("price_estimated") is not False:
        raise ValueError("Original source quote proof is missing")
    for key in ("fixture_id","home_id","away_id","quote_id","quote_observed_at"):
        if not str(row.get(key) or "").strip():
            raise ValueError("Original source evidence missing: "+key)
    start=_stamp(row.get("kickoff") or row.get("commence_time") or row.get("_kickoff"))
    clock=_stamp(now or datetime.now(timezone.utc))
    if start.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()!=str(target_date)[:10]:
        raise ValueError("Wrong Swiss fixture day")
    row["kickoff"]=start
    if family=="goal" or (family=="combo" and str(row.get("market"))=="scorer"):
        from netrattler_strict_delivery import scorer_eligible
        ok,reason=scorer_eligible(tip)
        if not ok:
            raise ValueError("Scorer not qualified: "+reason)
        row["market"]="GOAL SCORER"
        row["selection"]="SPIELER TRIFFT"
        row["player_name"]=row.get("player_name") or row.get("player")
    else:
        row["selection"]=row.get("selection") or row.get("tip")
    if family in ("player_props","fouls_cards"):
        row["player_name"]=row.get("player_name") or row.get("player")
    if not row.get("selection"):
        raise ValueError("Actual selection is missing")
    # Stable selection identity is local deduplication, not a bookmaker receipt.
    stable=[family,str(row["fixture_id"]),str(row.get("player_id") or ""),str(row["selection"])]
    row["ticket_id"]=str(row.get("ticket_id") or hashlib.sha256(json.dumps(stable).encode()).hexdigest())
    if family=="corner":
        row["stats"]=corner_stats(row,clock)
        row["_production_stats_required"]=True
    row["home_crest"]=_goal_corner_asset(lambda: cards._badge_bytes(home),"home",40,family,row,asset_failure_log)
    row["away_crest"]=_goal_corner_asset(lambda: cards._badge_bytes(away),"away",40,family,row,asset_failure_log)
    if row.get("player_name"):
        team=row.get("player_team") or row.get("team")
        if sum(same_club(team,name) for name in (home,away))!=1:
            raise ValueError("Unverified player club")
        row["player_team"]=team
        id_origin="source_candidate" if row.get("player_id") else None
        if family=="goal":
            if not row.get("player_id"):
                from netrattler_scorer_squad import squad_identity
                row.update(squad_identity(row["player_name"],team,row))
                if row.get("player_id"):
                    id_origin="squad_identity"
        row["player_photo"]=_goal_corner_asset(lambda: cards._player_photo(row["player_name"],team),
                                           "player",80,family,row,asset_failure_log,id_origin=id_origin)
        if family=="goal" and row["player_photo"] is not None and not row.get("player_photo_source"):
            # Erst nach dem Laden bekannt: Adresse, von der die Bytes stammen.
            source=getattr(cards,"player_photo_source",None)
            if source:
                row["player_photo_source"]=source(row["player_name"],team)
        if family=="goal" and row["player_photo"] is not None and not row.get("player_photo_source"):
            if _goal_corner_omit("player",family,row):
                row["player_photo"]=None
    # Only JSON-compatible metadata or real decoded assets may enter the snapshot.
    return row

def send_single(cards,token,chat,family,tip,target_date,log=print):
    try:
        record=single_record(cards,tip,family,target_date,asset_failure_log=log)
        return dispatch(cards,token,chat,family,record,log)
    except (ValueError,RuntimeError,OSError,TypeError,KeyError) as exc:
        log("CANDIDATE_CARD_DEFERRED "+family+": "+str(exc)[:150])
        return None


def candidate_state(cards,chat,message_id):
    """Find only the exact original ledger receipt. None means no candidate card.
    DB failure or ambiguity must not trigger a caption/legacy image fallback.
    """
    if not str(chat or "") or not str(message_id or "").isdigit() or int(message_id)<=0:
        return None
    ledger=Ledger(cards)
    response=requests.get(ledger.url,headers=ledger.headers,params={
        "card_id":"like.candidate-v1-*","chat_id":"eq."+str(chat),
        "message_id":"eq."+str(message_id),"select":"card_id,chat_id,message_id,entries,result",
        "limit":"2"},timeout=15)
    if not response.ok:
        raise RuntimeError("Candidate receipt lookup failed")
    rows=response.json()
    if not isinstance(rows,list) or len(rows)>1:
        raise ValueError("Ambiguous candidate receipt")
    if not rows:
        return None
    row=rows[0]
    entries=row.get("entries")
    if not isinstance(entries,list) or len(entries)!=1 or entries[0][0]!="candidate_v1":
        raise ValueError("Invalid original candidate receipt")
    state=entries[0][1]["state"]
    if (state.get("version")!=VERSION or row["card_id"]!=_card_id(state)
            or str(state.get("chat_id"))!=str(chat) or state.get("message_id")!=int(message_id)):
        raise ValueError("Contradictory candidate receipt")
    return row

def restore_record(cards,state):
    """Recover original metadata; never substitute different image pixels."""
    import copy
    from netrattler_candidate_production import _asset_signature
    from netrattler_premium_live_bridge import is_names_only
    record=copy.deepcopy(state["original"])
    for row in record.get("legs") or [record]:
        assets={"home_crest":lambda:cards._badge_bytes(row["home"]),
                "away_crest":lambda:cards._badge_bytes(row["away"])}
        if "player_photo" in row:
            assets["player_photo"]=lambda:cards._player_photo(row["player_name"],row["player_team"])
        for field,provider in assets.items():
            if row.get("names_only_"+field) is True:
                if not is_names_only(row, field):
                    raise ValueError("Original names-only evidence is contradictory")
                continue
            old=row.get(field)
            image=None
            if field in ("home_crest", "away_crest") and isinstance(old,dict):
                # Name-only recovery is allowed only if the immutable original
                # saved pixel hash proves this exact local press art. This is
                # never a new candidate or alternate crest authorization.
                from netrattler_crest_identity import official_press_crest_bytes
                local=official_press_crest_bytes(row[field.split("_",1)[0]])
                if local:
                    candidate=_raw_asset(local,field,40)
                    if old.get("asset_digest")==_asset_signature(candidate):
                        image=candidate
            if image is None:
                image=_raw_asset(provider(),field,80 if field=="player_photo" else 40)
            if not isinstance(old,dict) or old.get("asset_digest")!=_asset_signature(image):
                raise ValueError("Original asset cannot be recovered unchanged")
            row[field]=image
    return record

def settlement_evidence(state,settled):
    """Only exact original provider fixture/quote IDs and independently sourced final grades."""
    from netrattler_candidate_settlement import grades
    from collections.abc import Mapping
    original=state["original"]
    if state.get("family")=="goal" and not original.get("legs") and settled.get("status")=="void":
        # The legacy reason string is not an affirmative native DNP receipt.
        raise ValueError("No exact native scorer non-appearance receipt")
    expected=original.get("legs") or [original]
    data=settled.get("tip_payload") or {}
    raw=settled.get("raw") or {}
    # Die tips-Zeile eines Einzeltipps speichert keine fixture_id/quote_id. Die Identitaet
    # kommt dann aus dem Original derselben Telegram-Nachricht, aber nur bei exakt gleicher
    # Auswahl (Spiel, Markt, Tipp). Das Ergebnis muss weiterhin dieselbe fixture_id tragen.
    scorer_restored=False
    native_scorer_proof=raw.get("native_scorer_result")
    independent_scorer_proof=(isinstance(native_scorer_proof,Mapping)
                              and native_scorer_proof.get("independent_result") is not None)
    if state.get("family")=="goal" and not original.get("legs") and (
            not data.get("fixture_id") or independent_scorer_proof):
        from netrattler_scorer_result_receipt import restore_missing_scorer_identity, SOURCE
        data=restore_missing_scorer_identity(state,settled)
        scorer_restored=True
    elif not original.get("legs") and not data.get("fixture_id") and all(
            str(data.get(k) or "").strip() and str(data.get(k)).strip()==str(original.get(k) or "").strip()
            for k in ("match","market","tip")):
        data={**data,"fixture_id":original.get("fixture_id"),"quote_id":original.get("quote_id")}
    if raw.get("strict_match") is not True:
        raise ValueError("No strict settlement evidence")
    items=settled.get("legs_payload") if original.get("legs") else [
        {"leg":data,"status":settled.get("status"),
         "result_source":SOURCE if scorer_restored else raw.get("result_source"),
         "result_fixture_id":data["fixture_id"] if scorer_restored else raw.get("result_fixture_id")}]
    if not isinstance(items,list) or len(items)!=len(expected):
        raise ValueError("Incomplete original selection grades")
    result=[]
    status_map={"win":"won","loss":"lost","void":"void","push":"push"}
    for item in items:
        leg=item.get("leg") or {}
        fixture=str(leg.get("fixture_id") or "")
        quote=str(leg.get("quote_id") or "")
        # An independent result must match the exact original fixture, not
        # merely a date/team fuzzy match or another match in the ticket.
        if not fixture or str(item.get("result_fixture_id") or "")!=fixture:
            raise ValueError("Result does not carry exact original fixture identity")
        source=str(item.get("result_source") or "").strip()
        status=status_map.get(item.get("status"))
        if not quote or not source or not status:
            raise ValueError("Final grade/quote/source is incomplete")
        if status=="void" and not str(item.get("reason") or settled.get("reason") or "").startswith("void: Spieler ohne Einsatz"):
            raise ValueError("Unverified sporting void")
        result.append(dict(fixture_id=fixture,quote_id=quote,source=source,status=status))
    evidence={"verified":True,"legs":result}
    grades(original,evidence)
    return evidence

class _EvidenceDeferred:
    """Explicitly known no-transport outcome, never truthy."""
    def __bool__(self):
        return False


EVIDENCE_DEFERRED = _EvidenceDeferred()


def try_edit_settlement(cards,token,chat,message_id,settled,log=print,*,scorer_results=None,
                        distinguish_evidence_deferral=False):
    """True/False for a known candidate; None only for a confirmed absent receipt.

    Opt in to a typed deferral only when the exact result evidence check
    fails, before any edit or receipt write has been attempted.
    """
    from netrattler_candidate_production import edit
    try:
        row=candidate_state(cards,chat,message_id)
        if row is None:
            return None
        state=row["entries"][0][1]["state"]
        try:
            evidence=settlement_evidence(state,settled)
        except ValueError:
            try:
                if scorer_results is None:
                    raise
                from netrattler_scorer_result_receipt import recover_closed_for_edit
                candidate=recover_closed_for_edit(settled,scorer_results,state)
                if candidate is None:
                    raise
                evidence=settlement_evidence(state,candidate)
            except ValueError as exc:
                log("CANDIDATE_EDIT_DEFERRED: "+str(exc)[:150])
                return EVIDENCE_DEFERRED if distinguish_evidence_deferral else False
            log("CANDIDATE_SCORER_RECOVERY_PROOF_VERIFIED: current-run exact native result")
        if (row.get("result") or {}).get("candidate_grades")==evidence:
            return True
        record=restore_record(cards,state)
        if not edit(cards,token,state,record,evidence,log=log):
            return False
        ledger=Ledger(cards)
        response=requests.patch(ledger.url,headers={**ledger.headers,"Prefer":"return=representation"},
            params={"card_id":"eq."+row["card_id"],"message_id":"eq."+str(message_id)},
            json={"result":{"candidate_grades":evidence}},timeout=15)
        if not response.ok:
            log("CANDIDATE_EDIT_RECEIPT_FAILED: original image updated")
        return True
    except (ValueError,RuntimeError,KeyError,TypeError,AttributeError,OSError,requests.RequestException) as exc:
        log("CANDIDATE_EDIT_DEFERRED: "+str(exc)[:150])
        return False


# The caller must pass one actual source observation, not a mixture of the
# best price from one bookmaker and identity/timestamp fields from another.
RECEIPT_FIELDS=("fixture_id","home_id","away_id","player_id","player_team_id",
    "quote_id","quote_observed_at","quote_observed","odds_observed","price_estimated",
    "confirmed_starter","player_photo_source","fixture_provider","kickoff","commence_time",
    "_kickoff","bookmaker","odds_source","_no_real_odds","synthetic","estimated_odds",
    "player_side","provider_bookmaker_id","provider_market_id","provider_market_name",
    "provider_player_name","quote_snapshot_source")

def receipt_fields(row):
    return {k:row[k] for k in RECEIPT_FIELDS if k in row and row[k] is not None}

def combo_leg_has_source_proof(tip, *, now=None, target_date=None):
    """Cheap necessary proof before ranking: no images, release or network I/O."""
    from netrattler_builder_engine import is_bookmaker_source
    from netrattler_five_owner_dynamic_qa import _observed
    try:
        row = dict(tip)
        if not all(str(row.get(key) or "").strip()
                   for key in ("fixture_id", "home_id", "away_id", "quote_id", "quote_observed_at")):
            return False
        if str(row["home_id"]) == str(row["away_id"]):
            return False
        if not any(row.get(k) for k in ("bookmaker", "book", "bookie", "odds_source")):
            row["bookmaker"] = row.get("_source") or row.get("source")
        _, book = _book_price(row)
        if not is_bookmaker_source(book):
            return False
        row["bookmaker"] = book
        row["kickoff"] = row.get("kickoff") or row.get("commence_time") or row.get("_kickoff")
        if target_date is not None and _stamp(row["kickoff"]).astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() != str(target_date)[:10]:
            return False
        _observed(row, _stamp(now or datetime.now(timezone.utc)))
        return True
    except (TypeError, ValueError, KeyError, OverflowError):
        return False


def combo_record(cards,combo,ticket_id,target_date,*,now=None,asset_failure_log=None):
    if not isinstance(combo,dict) or not str(ticket_id or "").strip():
        raise ValueError("Original combination identity required")
    legs=combo.get("tips")
    if not isinstance(legs,list) or not 2<=len(legs)<=10:
        raise ValueError("Unsupported original combination leg count")
    rows=[]
    for tip in legs:
        row=single_record(cards,tip,"combo",target_date,now=now,asset_failure_log=asset_failure_log)
        # Keep the original direction, not the default display label.
        market=str(row.get("market") or "").strip().lower()
        direction=str(row.get("selection") or "").strip().upper()
        expected={"btts":"BTTS YES","over25":"OVER 2.5",
                  "btts_ht":"BTTS YES HT","over15_ht":"OVER 1.5 HT"}
        if market in expected:
            if direction not in ("YES","JA",expected[market]):
                raise ValueError("Contradictory combination selection")
            row["selection"]=expected[market]
        elif market=="1x2":
            if direction not in ("1","X","2","1X","X2","12","HOME","AWAY","DRAW"):
                raise ValueError("Unsupported 1X2 selection")
        elif market not in ("corners","goal scorer"):
            raise ValueError("Unsupported combination market")
        rows.append(row)
    return {"ticket_id":str(ticket_id),"formula_only":True,
            "combined_odds_observed":False,"legs":rows}

def send_combo(cards,token,chat,combo,ticket_id,target_date,log=print):
    try:
        record=combo_record(cards,combo,ticket_id,target_date,asset_failure_log=log)
        return dispatch(cards,token,chat,"combo",record,log)
    except (ValueError,RuntimeError,OSError,TypeError,KeyError) as exc:
        log("COMBO_CARD_DEFERRED: "+str(exc)[:150])
        return None

def send_prop(cards,token,chat,tip,target_date,log=print):
    category=str(tip.get("category") or "").lower()
    contact={"fouls","fouls_won","tackles","tackles_committed","tackles_received",
             "yellow_cards","booked","cards"}
    family="fouls_cards" if category in contact else "player_props"
    return send_single(cards,token,chat,family,tip,target_date,log)

def send_live(cards,token,chat,match,tip,family,log=print):
    """The old live model contains fair odds only, not an offered price.
    Require a separate exact, fresh live quote observation from the feed.
    """
    quote=match.get("live_quote")
    if not isinstance(quote,dict):
        log("LIVE_CARD_DEFERRED: no observed in-play bookmaker receipt")
        return None
    fixture=str(match.get("fixture_id") or match.get("match_id") or "")
    if (not fixture or str(quote.get("fixture_id"))!=fixture
        or quote.get("match_minute")!=match.get("minute")
        or str(quote.get("current_score"))!=str(tip.get("score"))
        or quote.get("market_scope")!=("remaining_first_half" if family=="live_halftime" else "remaining_match")
        or quote.get("selection")!=("OVER 0.5 HT" if family=="live_halftime" else "OVER 0.5 RESTSPIELZEIT")):
        log("LIVE_CARD_DEFERRED: wrong fixture, score or market scope")
        return None
    row={**tip,**quote,"match":tip["match"],"live_event_id":fixture,
         "live_source":match.get("live_source"),"current_score":tip["score"],
         "match_minute":match["minute"]}
    try:
        day=_stamp(row.get("kickoff")).astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()
        return send_single(cards,token,chat,family,row,day,log)
    except (ValueError,TypeError,KeyError) as exc:
        log("LIVE_CARD_DEFERRED: "+str(exc)[:150])
        return None
