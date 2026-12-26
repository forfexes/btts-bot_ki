"""Offline review contract for exact owner-reviewed regular original cards.

No fetch, edit, DB operation or production import.  Its inputs must come from
independently reviewed evidence.  This is not an automatic identity resolver.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def _instant(value):
    if not isinstance(value, str):
        raise ValueError("missing kickoff")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("unqualified kickoff")
    return stamp


def _price(value):
    try:
        result = Decimal(str(value))
    except (ValueError, InvalidOperation, TypeError):
        raise ValueError("invalid price")
    if not result.is_finite() or result <= 1:
        raise ValueError("invalid price")
    return result


def _exact(record, expected):
    return isinstance(record, dict) and all(
        type(record.get(key)) is type(value) and record.get(key) == value
        for key, value in expected.items())


def _score(record):
    pair = (record.get("home_score"), record.get("away_score"))
    if any(type(x) is not int or x < 0 for x in pair):
        raise ValueError("invalid final score")
    return pair


def review_basic_original(tip, card, visual, official, alternatives=()):
    """Build a proposal only; never edit media or settle/write a row.

    visual is an independently reviewed exact archived binding plus the
    visible fields, not Telegram Web DOM identifiers. official is an
    independently reviewed official full-time result; no inferred tip ID.
    """
    try:
        if not all(isinstance(x, dict) for x in (tip, card, visual, official)):
            return None
        group = tip.get("market")
        if group not in {"btts", "over25"} or tip.get("tip") != "YES":
            return None
        chat = tip.get("telegram_chat_id")
        message = tip.get("telegram_msg_id")
        tid = tip.get("tip_id")
        if not isinstance(chat, str) or not chat.startswith("-") or not chat[1:].isdigit() or int(chat[1:]) <= 0:
            return None
        if type(message) is not int or message <= 0 or not isinstance(tid, str) or not tid.strip():
            return None
        if tip.get("status") != "pending" or "result" not in card or card["result"] is not None:
            return None
        day, league, match, time = (tip.get(k) for k in ("date", "league", "match", "time"))
        if not all(isinstance(v, str) and v for v in (day, league, match, time)):
            return None
        parts = match.split(" vs ")
        if len(parts) != 2 or not all(parts) or parts[0] == parts[1]:
            return None
        if not _exact(card, {"chat_id": chat, "message_id": message, "match": match, "card_date": day}):
            return None
        entries = card.get("entries")
        if not isinstance(entries, list) or len(entries) != 1:
            return None
        item = entries[0]
        if not isinstance(item, (tuple, list)) or len(item) != 2 or item[0] != group:
            return None
        entry = item[1]
        if not _exact(entry, {"market": group, "tip": "YES", "date": day, "league": league, "match": match, "time": time}):
            return None
        template = entry.get("card_template_version")
        if not isinstance(template, str) or not template:
            return None
        kickoff = _instant(entry.get("_kickoff"))
        if _instant(entry.get("commence_time")) != kickoff:
            return None
        local = kickoff.astimezone(ZoneInfo("Europe/Zurich"))
        if local.date().isoformat() != day or local.strftime("%H:%M") != time:
            return None
        price = _price(tip.get("odds"))
        if _price(entry.get("odds")) != price or _price(entry.get("oddsYes")) != price:
            return None
        if not _exact(visual, {"reviewed": True, "chat_id": chat, "message_id": message,
                               "tip_id": tid, "date": day, "time": time, "league": league,
                               "match": match, "market": group, "selection": "YES",
                               "status": "pending", "caption": "@prophunter"}):
            return None
        # The printed value is rounded to two decimal places, not a fresh price.
        if _price(visual.get("display_odds")) != price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):
            return None
        if not _exact(official, {"reviewed": True, "status": "FT", "league": league,
                                 "home": parts[0], "away": parts[1]}):
            return None
        if _instant(official.get("kickoff")) != kickoff:
            return None
        url = urlsplit(official.get("url"))
        if url.scheme != "https" or not url.netloc or not url.path or url.username or url.password:
            return None
        hs, aw = _score(official)
        for other in alternatives:
            # alternatives contains only independently reviewed same-identity evidence.
            # Any conflict or different identity in a supplied candidate list blocks.
            if not _exact(other, {"reviewed": True, "status": "FT", "league": league,
                                  "home": parts[0], "away": parts[1]}):
                return None
            if _instant(other.get("kickoff")) != kickoff or _score(other) != (hs, aw):
                return None
        won = hs > 0 and aw > 0 if group == "btts" else hs + aw >= 3
        return {"tip_id": tid, "chat_id": chat, "message_id": message,
                "market": group, "selection": "YES", "match": match, "date": day,
                "kickoff": kickoff.isoformat(), "league": league, "template": template,
                "odds": str(price), "sporting_status": "win" if won else "loss",
                "home_score": hs, "away_score": aw, "official_url": official["url"],
                "original_caption": "@prophunter"}
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return None


def confirmed_original_media_ack(proposal, ack):
    """Validate only an explicit editMessageMedia acknowledgement.

    A positive receipt must refer to the exact original chat and message,
    include actual photo metadata, and preserve the literal original caption.
    This function does not send or write anything.
    """
    if not isinstance(proposal, dict) or not isinstance(ack, dict) or ack.get("ok") is not True:
        return False
    result = ack.get("result")
    if not isinstance(result, dict):
        return False
    chat = result.get("chat")
    photos = result.get("photo")
    return (isinstance(chat, dict)
            and str(chat.get("id")) == proposal.get("chat_id")
            and type(result.get("message_id")) is int
            and result["message_id"] == proposal.get("message_id")
            and result.get("caption") == proposal.get("original_caption") == "@prophunter"
            and isinstance(photos, list) and bool(photos)
            and all(isinstance(p, dict) and isinstance(p.get("file_id"), str)
                    and bool(p["file_id"].strip()) for p in photos))
