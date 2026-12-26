"""Dedicated, versioned BTTS + Over 2.5 card on the approved BTTS geometry.

This is one correlated market, not a multi-leg Combo, and never derives odds.
All source validation is delegated to the common correlated receipt validator.
"""
from datetime import datetime
import re

from PIL import Image
from netrattler_stadium_portrait import (
    _verified_regular_time, load_master, TIGHT_DIMENSIONS,
)
from netrattler_premium_telegram_adapter import verified_match_clubs, _crest
from netrattler_crest_identity import same_club

VERSION = "compact-btts-over25-20261226-bright"


def receipt(tip, *, now=None, historical=False):
    from netrattler_correlated_observation import (
        validate_correlated_combo_receipt, trusted_correlated_receipt,
    )
    if not isinstance(tip, dict) or tip.get("legs") or tip.get("leg_details"):
        raise ValueError("Correlated single market cannot contain ticket legs")
    checked = validate_correlated_combo_receipt(tip, now=now, historical=historical)
    if trusted_correlated_receipt(tip) is not True:
        raise ValueError("No authorized correlated quote adapter receipt")
    return checked


def is_version(market, tip):
    return market == "combo" and isinstance(tip, dict) and tip.get("card_template_version") == VERSION


def _score_state(result):
    if result is None:
        return "OFFEN", None
    marks = result.get("marks") or {}
    mark = str(marks.get("0") or "").lower()
    if mark in {"win", "won", "loss", "lost"}:
        ft = re.fullmatch(r"(\d{1,2})\s*[-:–]\s*(\d{1,2})", str(result.get("ft") or "").strip())
        if not ft:
            raise ValueError("Correlated combo result needs a final score")
        h, a = int(ft[1]), int(ft[2])
        hit = h > 0 and a > 0 and h + a >= 3
        if hit != (mark in {"win", "won"}):
            raise ValueError("Correlated combo result contradicts final score")
        return ("GEWONNEN" if hit else "VERLOREN"), f"{h}:{a}"
    if mark == "void":
        return "VOID", None
    raise ValueError("Unsupported correlated combo result")


def render(tip, target_date, *, crest_provider, result=None, now=None):
    if not is_version("combo", tip):
        raise ValueError("Correlated combo requires exact owner layout version")
    price, bookmaker = receipt(tip, now=now, historical=result is not None)
    load_master()
    kick = _verified_regular_time(tip).replace(" Uhr", "")
    if not kick:
        raise ValueError("Unverified kickoff")
    if datetime.strptime(kick[:10], "%d.%m.%Y").date().isoformat() != str(target_date)[:10]:
        raise ValueError("Wrong Swiss fixture date")
    _, home, away = verified_match_clubs(tip)
    if same_club(home, away):
        raise ValueError("Duplicate club identity in verified fixture")
    state, score = _score_state(result)
    prob = tip.get("probability")
    if prob is not None and prob != "":
        from netrattler_btts_owner_original import _percent
        prob = float(_percent(prob, strict=True).rstrip("%").replace(",", "."))
    else:
        prob = None
    first, second = (_crest(crest_provider(team)) for team in (home, away))
    def fingerprint(crest):
        im = crest.copy()
        im.thumbnail((96, 96), Image.Resampling.LANCZOS)
        return im.size, im.tobytes()
    if fingerprint(first) == fingerprint(second):
        raise ValueError("Duplicate visible club crest in verified fixture")
    spec = dict(tip="JA · BEIDE TREFFEN + ÜBER 2.5 TORE",
                odds=price, bookmaker=bookmaker, prob=prob,
                league=str(tip.get("league") or "").strip() or None,
                kickoff=kick, result=state, final_score=score,
                compact_body=True, bright_stadium=True)
    from netrattler_one_x_two_card import render_correlated_btts_over25
    return render_correlated_btts_over25(spec, home, away, first, second)


def verified_payload(payload):
    from netrattler_strict_delivery import verified_regular_payload
    return verified_regular_payload(payload, expected_dimensions=TIGHT_DIMENSIONS, bright=True)


def result_matches(tip, result):
    """New version only: require the same ordered teams, fixture day and score."""
    try:
        receipt(tip, historical=True)
        if result.get("group") != "combo":
            return False
        kick = _verified_regular_time(tip).replace(" Uhr", "")
        day = datetime.strptime(kick[:10], "%d.%m.%Y").date().isoformat()
        declared = [str(result[k])[:10] for k in ("tip_date", "date") if result.get(k)]
        if not declared or any(d != day for d in declared):
            return False
        _, h, a = verified_match_clubs(tip)
        _, rh, ra = verified_match_clubs(result)
        if not (same_club(h, rh) and same_club(a, ra)):
            return False
        # Same clubs/day is not a native result join. Do not repaint until
        # the trusted settlement path delivers the exact provider namespace
        # and fixture ID (never synthesize or infer either from names).
        result_id = result.get("fixture_id")
        if (type(result_id) not in (int, str)
                or str(result_id) != str(tip["fixture_id"])
                or result.get("fixture_provider") != tip["fixture_provider"]):
            return False
        _score_state({"marks": {"0": result.get("status")}, "ft": result.get("ft")})
        return True
    except (ValueError, TypeError, AttributeError, KeyError):
        return False
