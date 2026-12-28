"""Nine-family production rendering and transport contract.

Only the explicit owner-authorized, pinned source-derived layouts are allowed.
Callers must supply actual original source receipts and an atomic durable
reservation/confirmation interface. No synthetic data, legacy artwork, new
tables or Telegram text fallback. This adapter does not generate predictions.
"""
from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
from io import BytesIO
from collections.abc import Mapping
import json
import re

from PIL import Image
from netrattler_lmg_owner_release import git_blob
from netrattler_clean_card_renderer import _stamp, _logo
from netrattler_premium_live_bridge import _book_price, is_names_only
from netrattler_builder_engine import is_bookmaker_source
from netrattler_crest_identity import same_club
from netrattler_candidate_settlement import grades

ROOT=Path(__file__).resolve().parent
AUTH=ROOT/".github/netrattler-all-family-owner-authorization.json"
FAMILIES=frozenset(("goal","corner","builder","combo","player_props",
                   "fouls_cards","late_goals","live_halftime","cross_mix"))
MULTI=frozenset(("builder","combo","cross_mix"))
LIVE=frozenset(("late_goals","live_halftime"))
FIVE=frozenset(("goal","corner","builder","combo"))
PINNED_GENERATORS={
    "netrattler_clean_master_builder.py":"5dc713ebc074aea67d6210bc151d192549fbb158",
    "netrattler_five_owner_reference_qa.py":"b7a1426499d08615675c0ddb4421c1a5a356325f",
}
VERSION="owner-derived-nine-v1"

def require_release(family):
    from netrattler_clean_master_builder import SOURCE_MAP
    from netrattler_five_owner_reference_qa import SPECS
    if family not in FAMILIES:
        raise ValueError("Unsupported owner-derived production family")
    data=json.loads(AUTH.read_text(encoding="utf-8"))
    row=(data.get("families") or {}).get(family) or {}
    expected=(SPECS[family][0] if family in FIVE else SOURCE_MAP[family])
    if (data.get("owner_release_requested") is not True
        or data.get("scope")!="all-16-netrattler-card-families"
        or row.get("owner_release_authorized") is not True
        or row.get("source_kind")!="source_reference_for_derived_master"
        or ROOT/str(row.get("source_path") or "")!=expected
        or git_blob(expected)!=row.get("source_git_blob")):
        raise ValueError("Pinned owner-derived master release required")
    for path,digest in PINNED_GENERATORS.items():
        if git_blob(ROOT/path)!=digest:
            raise ValueError("Owner-derived master generator changed")
    return row["source_git_blob"]

def _asset_signature(image):
    icon=_logo(image,96,96)
    return sha256(icon.tobytes()+str(icon.size).encode()).hexdigest()

def validate_release_and_data(family,record,*,now=None,settlement=None):
    require_release(family)
    if not isinstance(record,Mapping):
        raise ValueError("Original source record required")
    if any(record.get(k) for k in ("synthetic","_synthetic","estimated","estimated_odds","model_only","preview_only")):
        raise ValueError("Synthetic/preview record forbidden in production")
    rows=record.get("legs") if family in MULTI else [record]
    if not isinstance(rows,list) or not (2<=len(rows)<=10 if family in MULTI else len(rows)==1):
        raise ValueError("Wrong production selection count")
    if family in MULTI and record.get("formula_only") is not True:
        raise ValueError("Owner rule: combination prices are calculated from observed legs")
    if not str(record.get("ticket_id") or "").strip():
        raise ValueError("Stable original ticket identity required")
    seen=set()
    fixtures={}
    for row in rows:
        if not isinstance(row,Mapping):
            raise ValueError("Original selection mapping required")
        for k in ("fixture_id","quote_id","home_id","away_id","home","away","selection","bookmaker"):
            if not str(row.get(k) or "").strip():
                raise ValueError("Missing original provider evidence: "+k)
        key=tuple(str(row[k]) for k in ("fixture_id","quote_id"))
        if key in seen:
            raise ValueError("Repeated source quote receipt")
        seen.add(key)
        identity=tuple(str(row[k]) for k in ("home_id","away_id","home","away"))+(_stamp(row.get("kickoff")),)
        if fixtures.setdefault(key[0],identity)!=identity:
            raise ValueError("Conflicting original fixture")
        if (same_club(row["home"],row["away"]) or str(row["home_id"])==str(row["away_id"])):
            raise ValueError("Contradictory club identity")
        if (row.get("quote_observed") is not True or row.get("price_estimated") is not False
                or not is_bookmaker_source(row["bookmaker"])
                or any(row.get(k) for k in ("synthetic","_synthetic","estimated","model_only","preview_only"))):
            raise ValueError("Explicit original observed bookmaker evidence required")
        _book_price(row)
        signatures = []
        for field in ("home_crest", "away_crest"):
            if row.get("names_only_"+field) is True:
                if not is_names_only(row, field):
                    raise ValueError("Invalid original names-only crest evidence")
            else:
                signatures.append(_asset_signature(row.get(field)))
        if len(signatures) == 2 and signatures[0] == signatures[1]:
            raise ValueError("Duplicate opponent crest pixels")
        if family in LIVE:
            if (str(row.get("live_event_id"))!=str(row["fixture_id"])
                    or not row.get("live_source")
                    or not re.fullmatch(r"[0-9]{1,2}:[0-9]{1,2}",str(row.get("current_score") or ""))):
                raise ValueError("Exact live fixture score and identity required")
        if family in ("player_props","goal") or row.get("player_name"):
            # Owner-Freigabe 17.12.2026: Torschuetzen-Einzelkarte ohne Startelf-Pflicht.
            if (not row.get("player_id") or not row.get("player_name")
                or (family != "goal" and row.get("confirmed_starter") is not True)
                or str(row.get("player_team_id")) not in (str(row["home_id"]),str(row["away_id"]))
                or (not row.get("player_photo_source") and not is_names_only(row, "player_photo"))):
                gaps = [k for k in ("player_id", "player_name", "player_team_id", "player_photo_source")
                        if not row.get(k)]
                raise ValueError("Verified player identity, photo provenance and starting XI required"
                                 + (" · fehlt: " + ",".join(gaps) if gaps else ""))
            # A supplied club label and native player-team ID must identify the same side.
            # The player portrait is loaded by name/club; the renderer selects the crest by ID.
            team = row.get("player_team")
            if team is not None and team != "":
                home_side = same_club(team, row["home"])
                away_side = same_club(team, row["away"])
                expected_id = row["home_id"] if home_side else row["away_id"]
                if (not isinstance(team, str) or home_side == away_side
                        or str(row["player_team_id"]) != str(expected_id)):
                    raise ValueError("Player club label contradicts native fixture side")
            if row.get("names_only_player_photo") is True:
                if not is_names_only(row, "player_photo"):
                    raise ValueError("Invalid original names-only player evidence")
            else:
                _asset_signature(row.get("player_photo"))
    if family=="builder" and len(fixtures)!=1:
        raise ValueError("Single-match builder must use one fixture")
    if family=="cross_mix" and len(fixtures)<2:
        raise ValueError("Cross/Mix requires separate fixtures")
    grades(record,settlement)

def render(family,record,*,now=None,settlement=None):
    from netrattler_bright_background import background
    if not isinstance(record, Mapping):
        raise ValueError("Invalid card record")
    with background(record.get("card_background_version")):
        return _render_with_background(family,record,now=now,settlement=settlement)

def _render_with_background(family,record,*,now=None,settlement=None):
    now=_stamp(now or datetime.now(timezone.utc))
    from netrattler_five_owner_dynamic_qa import render_owner_reference_qa
    from netrattler_clean_card_renderer import render_qa_card,render_cross_mix_qa
    from netrattler_clean_master_builder import render_clean_master
    if family == "goal" and record.get("goal_layout"):
        from netrattler_goal_hunter_card import GOAL_LAYOUTS, render_goal_hunter
        if record["goal_layout"] in GOAL_LAYOUTS:
            validate_release_and_data(family,record,now=now,settlement=settlement)
            return render_goal_hunter(record, now, settlement)
    if family == "fouls_cards" and record.get("booking_layout") == "floating-l15-v1":
        from netrattler_goal_hunter_card import render_goal_hunter
        validate_release_and_data(family,record,now=now,settlement=settlement)
        return render_goal_hunter(record, now, settlement, booking=True)
    if family == "combo" and record.get("combo_layout"):
        from netrattler_combo_four_card import LAYOUT, LAYOUT_V2, render_four_combo
        from netrattler_combo_scalable_card import LAYOUT as SCALABLE, LAYOUT_V2 as SCALABLE_V2, render_scalable_combo
        renderer = {LAYOUT: render_four_combo, LAYOUT_V2: render_four_combo,
                    SCALABLE: render_scalable_combo, SCALABLE_V2: render_scalable_combo}.get(record["combo_layout"])
        if renderer is None:
            raise ValueError("Unknown versioned combo card layout")
        validate_release_and_data(family,record,now=now,settlement=settlement)
        return renderer(record,now,settlement)
    if family == "corner" and record.get("corner_layout"):
        from netrattler_corner_owner_card import LAYOUT, LAYOUT_V1, LAYOUT_V2, LAYOUT_V4, render_owner_corner
        if record["corner_layout"] in (LAYOUT, LAYOUT_V1, LAYOUT_V2, LAYOUT_V4):
            validate_release_and_data(family,record,now=now,settlement=settlement)
            return render_owner_corner(record,now,settlement)
    if family in FIVE:
        return render_owner_reference_qa(family,record,now=now,settlement=settlement,production=True)
    if family=="cross_mix":
        return render_cross_mix_qa(record,now=now,settlement=settlement,production=True)
    plate,meta=render_clean_master(family)
    return render_qa_card(plate,meta,record,now=now,settlement=settlement,production=True)

def _snapshot(row):
    if isinstance(row,Image.Image):
        return {"asset_digest":_asset_signature(row)}
    if isinstance(row,datetime):
        return _stamp(row).isoformat()
    if isinstance(row,Mapping):
        return {str(k):_snapshot(v) for k,v in row.items()}
    if isinstance(row,(list,tuple)):
        return [_snapshot(x) for x in row]
    if row is None or type(row) in (str,int,float,bool):
        return row
    raise ValueError("Unserializable original source snapshot")

def snapshot(family,record,rendered_at,chat):
    return {"version":VERSION,"family":family,"ticket_id":record["ticket_id"],
            "chat_id":str(chat),"source_blob":require_release(family),
            "rendered_at":_stamp(rendered_at).isoformat(),
            "original":_snapshot(record)}

def _verify_outgoing_png(payload):
    """Reject a bad final bitmap before creating a durable reservation."""
    if not isinstance(payload,(bytes,bytearray)):
        raise ValueError("Outgoing card is not PNG bytes")
    try:
        with Image.open(BytesIO(payload)) as image:
            if image.format!="PNG":
                raise ValueError("Outgoing card must be PNG")
            image.verify()
        with Image.open(BytesIO(payload)) as image:
            image.load()
    except (OSError,SyntaxError,TypeError,Image.DecompressionBombError) as exc:
        raise ValueError("Unreadable outgoing card PNG") from exc

def _verify_prematch_at_send(family,record,clock):
    if family in LIVE:
        return
    from netrattler_five_owner_dynamic_qa import _observed
    rows=record["legs"] if family in MULTI else (record,)
    for row in rows:
        _observed(row,clock)

def send(cards,token,chat,family,record,*,reserve,confirm,log=print,now=None):
    """Production photo send only after a caller's durable atomic reservation.

    reserve(state) must return True only for a new durable unique ticket.
    confirm(state) stores the exact positive Telegram receipt in that same
    reservation. A failure after send must retain the reservation, not retry.
    """
    if not token or not chat:
        raise ValueError("Missing Telegram destination")
    clock=_stamp(now or datetime.now(timezone.utc))
    if family == "corner":
        # Save the layout in new receipts, without rebranding old originals.
        from netrattler_corner_owner_card import LAYOUT_V4
        record = dict(record, corner_layout=LAYOUT_V4)
    elif family == "combo" and isinstance(record.get("legs"), list) and 2 <= len(record["legs"]) <= 10:
        if len(record["legs"]) == 4:
            from netrattler_combo_four_card import LAYOUT_V2
        else:
            from netrattler_combo_scalable_card import LAYOUT_V2
        record = dict(record, combo_layout=LAYOUT_V2)
    elif family == "goal" and record.get("player_name"):
        from netrattler_goal_hunter_card import GOAL_LAYOUT
        record = dict(record, goal_layout=GOAL_LAYOUT)
    elif family == "fouls_cards":
        from netrattler_goal_hunter_card import yellow_card_selection
        if yellow_card_selection(record):
            record = dict(record, booking_layout="floating-l15-v1")
    from netrattler_bright_background import VERSION as BACKGROUND_VERSION
    if family not in ("combo", "corner"):
        record = dict(record, card_background_version=BACKGROUND_VERSION)
    payload=render(family,record,now=clock)
    _verify_outgoing_png(payload)
    state=snapshot(family,record,clock,chat)
    _verify_prematch_at_send(family,record,_stamp(now or datetime.now(timezone.utc)))
    if reserve(state) is not True:
        log("CANDIDATE_SEND_DEFERRED: duplicate or unavailable durable reservation")
        return None
    try:
        _verify_prematch_at_send(family,record,_stamp(now or datetime.now(timezone.utc)))
    except ValueError:
        log("CANDIDATE_SEND_DEFERRED: pre-match evidence expired during reservation; no upload")
        return None
    mid=cards._send_photo(token,chat,"",payload,log)
    if type(mid) is not int or mid<=0:
        log("CANDIDATE_SEND_UNCONFIRMED: reservation retained for reconciliation")
        return None
    receipt=dict(state,message_id=mid)
    if confirm(receipt) is not True:
        log("CANDIDATE_RECEIPT_PERSIST_FAILED: never re-send reserved ticket")
    return mid

def edit(cards,token,state,record,settlement,*,log=print):
    """Re-render original immutable inputs using the original render timestamp.

    Caller must load state from the durable reservation and supply independently
    verified grades; photos must still resolve to the exact saved pixel hashes.
    """
    if (not isinstance(state,Mapping) or state.get("version")!=VERSION
            or type(state.get("message_id")) is not int or state["message_id"]<=0
            or not str(state.get("chat_id") or "") or not token
            or settlement is None):
        raise ValueError("Confirmed original Telegram receipt and final grades required")
    family=state.get("family")
    clock=_stamp(state.get("rendered_at"))
    expected=snapshot(family,record,clock,state["chat_id"])
    if any(state.get(k)!=v for k,v in expected.items()):
        raise ValueError("Original source/asset snapshot differs; settlement deferred")
    payload=render(family,record,now=clock,settlement=settlement)
    return cards._edit_photo(token,state["chat_id"],state["message_id"],payload,log)
