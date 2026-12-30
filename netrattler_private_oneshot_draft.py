"""TEST-ONLY one-shot original-card protocol. No transport/storage/DB adapters.

All I/O is injected by synthetic callbacks. A production runner must separately
prove private staging, durable atomic claim, transaction and native readback.
"""
from __future__ import annotations
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import re
from PIL import Image
from netrattler_reviewed_basic_original_offline import (
    review_basic_original, confirmed_original_media_ack,
)
from netrattler_reviewed_result_strip_draft import (
    SIZE, ROI, outside_digest, proposal_digest, render_reviewed_result_strip,
)


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),
                             ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def sha(value):
    return sha256(value).hexdigest()


def exact(a,b):
    return type(a) is type(b) and digest(a)==digest(b)


def _proof(plan,*,card_only=False):
    # No live transport or real plan content appears in this module.
    keys=("expected","visual","official","alternatives","proposal","media_review",
          "original_sha256","preview_sha256","snapshot_sha256")
    if not isinstance(plan,dict) or set(plan)!=set(keys):
        raise ValueError("plan fields")
    expected=plan["expected"]
    if not isinstance(expected,dict) or set(expected)!={"tip","card","settlements"}:
        raise ValueError("complete reviewed snapshot required")
    tip,card,rows=expected["tip"],expected["card"],expected["settlements"]
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise ValueError("one existing exact settlement required")
    settlement=rows[0]
    p=review_basic_original(tip,card,plan["visual"],plan["official"],plan["alternatives"])
    allowed={"win","loss"} if card_only is True else {"loss"}
    if (p is None or not exact(p,plan["proposal"]) or p["sporting_status"] not in allowed or
            card_only is True and p["market"]!="btts"):
        raise ValueError("unsupported or conflicting sporting proof")
    raw=settlement.get("raw")
    binding=settlement.get("tip_payload")
    if not isinstance(binding,dict) or not all(
            type(binding.get(k)) is type(tip.get(k)) and binding.get(k)==tip.get(k)
            for k in ("tip_id","telegram_chat_id","telegram_msg_id","market","tip",
                      "date","time","league","match","odds","status")):
        raise ValueError("settlement original identity binding mismatch")
    if (not isinstance(raw,dict) or settlement.get("status")!="pending" or
            settlement.get("tip_id")!=p["tip_id"] or
            settlement.get("market_group")!=p["market"] or
            type(settlement.get("settlement_id")) is not str or not settlement["settlement_id"] or
            type(card.get("card_id")) is not str or not card["card_id"] or
            type(tip.get("id")) is not int or tip["id"]<=0):
        raise ValueError("invalid exact existing identity")
    if (raw.get("telegram_edit_ok") is not None and raw.get("telegram_edit_ok") is not False or
            raw.get("telegram_image_result_verified") is not None and raw.get("telegram_image_result_verified") is not False or
            type(raw.get("telegram_edit_attempts",0)) is not int or
            raw.get("telegram_edit_attempts",0) != 0 or raw.get("reviewed_exact_edit_receipt") is not None or
            raw.get("telegram_edit_error") or raw.get("telegram_edited_at") or
            raw.get("telegram_edit_surface")):
        raise ValueError("prior transport or unknown acknowledgment")
    if card.get("result") is not None or tip.get("status")!="pending":
        raise ValueError("not exact pending original")
    if digest(expected)!=plan["snapshot_sha256"]:
        raise ValueError("snapshot digest mismatch")
    return p


def _validate(plan, original, preview, *, card_only=False):
    p=_proof(plan,card_only=card_only)
    if (type(original) is not bytes or type(preview) is not bytes or
            len(original)>5_000_000 or len(preview)>5_000_000 or
            not re.fullmatch(r"[0-9a-f]{64}",str(plan["original_sha256"])) or
            not re.fullmatch(r"[0-9a-f]{64}",str(plan["preview_sha256"])) or
            sha(original)!=plan["original_sha256"] or sha(preview)!=plan["preview_sha256"]):
        raise ValueError("private image hash mismatch")
    expected=plan["expected"]
    rendered=render_reviewed_result_strip(original,tip=expected["tip"],card=expected["card"],
        visual=plan["visual"],official=plan["official"],alternatives=plan["alternatives"],
        proposal=p,media_review=plan["media_review"])
    if rendered["preview_png"]!=preview or not rendered["preview_only"] or rendered["can_send"] is not False:
        raise ValueError("exact approved preview mismatch")
    return p


def _claim_key(p):
    # Same original target across distinct plans is one attempt, not one per plan.
    return digest({"kind":"exact-original-edit-v1","chat_id":p["chat_id"],"message_id":p["message_id"]})


def _strict_ack(p,ack):
    if not confirmed_original_media_ack(p,ack):
        return None
    m=ack["result"]
    chat=m.get("chat")
    if type(chat.get("id")) is not int or str(chat["id"])!=p["chat_id"]:
        return None
    if any(not isinstance(photo,dict) or not isinstance(photo.get("file_unique_id"),str) or
           not photo["file_unique_id"].strip() or type(photo.get("width")) is not int or
           type(photo.get("height")) is not int or min(photo["width"],photo["height"])<=0
           for photo in m["photo"]):
        return None
    # Store only private necessary receipt fields, not token/URL/request body.
    return {"chat_id":chat["id"],"message_id":m["message_id"],"caption":m["caption"],
            "photo":[{k:photo[k] for k in ("file_id","file_unique_id","width","height")}
                    for photo in m["photo"]]}


def _ack_from_receipt(receipt,p,plan_digest):
    if not isinstance(receipt,dict) or set(receipt)!={"kind","plan_digest","claim_key","ack"}:
        return None
    if (receipt["kind"]!="verified_edit_ack" or receipt["plan_digest"]!=plan_digest or
            receipt["claim_key"]!=_claim_key(p) or not isinstance(receipt["ack"],dict)):
        return None
    a=receipt["ack"]
    if set(a)!={"chat_id","message_id","caption","photo"}:
        return None
    try:
        ack={"ok":True,"result":{"chat":{"id":a["chat_id"]},"message_id":a["message_id"],
                                "caption":a["caption"],"photo":a["photo"]}}
        strict=_strict_ack(p,ack)
        return strict if strict is not None and exact(strict,a) else None
    except (TypeError,KeyError,ValueError):
        return None


def _desired(expected,p,receipt):
    # Generic synthetic post-state; no financial or identity values are invented.
    # Any production adapter must separately map these fields transactionally.
    result=deepcopy(expected)
    result["tip"]["status"]="loss"
    result["card"]["result"]={"marks":{"0":"loss"},"ft":f'{p["home_score"]}-{p["away_score"]}'}
    row=result["settlements"][0]
    row["status"]="loss"
    row["result_home"]=p["home_score"]
    row["result_away"]=p["away_score"]
    row["raw"].update({"telegram_edit_ok":True,"telegram_image_result_verified":True,
                       "telegram_edit_surface":"image","telegram_edit_attempts":1,
                       "reviewed_exact_edit_receipt":deepcopy(receipt)})
    return result


def _finish_locked(tx,io,plan,p,receipt):
    # Native readback is a distinct required proof from transport ACK.
    # Callback must verify the correct returned photo/caption, not simply bool HTTP200.
    if io.verify_original_readback(deepcopy(p),deepcopy(receipt)) is not True:
        return "ack_readback_unverified"
    snap=tx.read_snapshot()
    if not exact(snap,plan["expected"]):
        return "post_ack_snapshot_changed"
    desired=_desired(plan["expected"],p,receipt)
    if tx.compare_and_set(plan["snapshot_sha256"],deepcopy(desired)) is not True:
        return "ack_db_cas_failed"
    if tx.commit() is not True:
        return "ack_db_commit_unknown"
    # Read committed state under separately authenticated readback callback.
    if not exact(io.read_committed(),desired):
        return "ack_db_readback_mismatch"
    return "confirmed"


def execute_once(plan,original,preview,io):
    """Synthetic seam: create durable attempt first; at most ONE media call."""
    try:
        p=_validate(plan,original,preview)
        if not exact(io.read_committed(),plan["expected"]):
            return "preflight_mismatch"
        key,pd=_claim_key(p),digest(plan)
        if io.create_claim(key,pd) is not True: # atomic create only, never reuse
            return "claim_unavailable"
    except Exception:
        return "preflight_blocked"
    tx=None
    try:
        tx=io.begin_locked()
        if not exact(tx.read_snapshot(),plan["expected"]):
            return "claimed_snapshot_changed"
        # This is the only media edit seam and only exact original target.
        ack=io.edit_original({"chat_id":p["chat_id"],"message_id":p["message_id"],
                              "media_type":"photo","caption":p["original_caption"],
                              "png":preview})
        verified=_strict_ack(p,ack)
        if verified is None:
            return "attempt_consumed_ack_unverified"
        receipt={"kind":"verified_edit_ack","claim_key":key,"plan_digest":pd,"ack":verified}
        # Durable create-only receipt before any DB update. No reattempt on failure.
        if io.create_receipt(key,deepcopy(receipt)) is not True:
            return "attempt_consumed_receipt_unavailable"
        return _finish_locked(tx,io,plan,p,receipt)
    except Exception:
        return "attempt_consumed_unknown"
    finally:
        if tx is not None:
            try: tx.close() # rollback uncommitted transaction; never another media call
            except Exception: pass


def recover_db_only(plan,original,preview,io):
    """No media edit seam. Only verified durable claim + receipt and exact CAS."""
    tx=None
    try:
        p=_validate(plan,original,preview)
        key,pd=_claim_key(p),digest(plan)
        if io.read_claim(key)!=pd:
            return "recovery_claim_mismatch"
        receipt=io.read_receipt(key)
        if _ack_from_receipt(receipt,p,pd) is None:
            return "recovery_ack_unverified"
        desired=_desired(plan["expected"],p,receipt)
        current=io.read_committed()
        if exact(current,desired):
            return "already_confirmed"
        if not exact(current,plan["expected"]):
            return "recovery_snapshot_mismatch"
        tx=io.begin_locked()
        if not exact(tx.read_snapshot(),plan["expected"]):
            return "recovery_snapshot_mismatch"
        return _finish_locked(tx,io,plan,p,receipt)
    except Exception:
        return "recovery_blocked"
    finally:
        if tx is not None:
            try: tx.close()
            except Exception: pass
