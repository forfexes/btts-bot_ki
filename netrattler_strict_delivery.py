"""Fail-closed production card transport. No legacy text fallback."""
from io import BytesIO
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from PIL import Image, ImageChops
from netrattler_premium_live_bridge import _split_match, _book_price
from netrattler_visual_gate import club_same
from netrattler_scorer_qualification import qualifies
from netrattler_stadium_portrait import (
    REGULAR, DIMENSIONS, TIGHT_DIMENSIONS, TIGHT_CARD_VERSIONS,
    load_master, _verified_time, regular_card_version,
)

def scorer_eligible(tip):
    try:
        home,away=_split_match(tip.get("match"))
        team=tip.get("team")
        if sum(club_same(team,t) for t in (home,away))!=1:
            return False,"unverified_player_team"
        if not str(tip.get("player") or "").strip():
            return False,"missing_player"
        return qualifies(tip.get("odds"),tip.get("probability"),
                         tip.get("_source") or tip.get("bookmaker") or tip.get("odds_source"))
    except (ValueError,TypeError,AttributeError):
        return False,"invalid_scorer"

def verified_regular_payload(payload, *, expected_dimensions=None, bright=False):
    """Validate the actual outgoing PNG against the pinned owner master."""
    if not isinstance(payload, (bytes, bytearray)):
        return False
    try:
        if bright:
            from netrattler_bright_background import load_bright_master
            master = load_bright_master().convert("RGB")
        else:
            master = load_master()
        with Image.open(BytesIO(payload)) as source:
            valid_sizes = ((expected_dimensions,) if expected_dimensions is not None
                           else (DIMENSIONS, TIGHT_DIMENSIONS))
            if source.format != "PNG" or source.size not in valid_sizes:
                return False
            is_tight = source.size == TIGHT_DIMENSIONS
            source.verify()
        with Image.open(BytesIO(payload)) as source:
            image = source.convert("RGB")
        # The masthead is reserved artwork, never a data overlay.
        region = (0, 0, DIMENSIONS[0], 248 if bright else 225)
        if ImageChops.difference(master.crop(region), image.crop(region)).getbbox() is not None:
            return False
        if bright:
            # New regular cards leave the stadium edges untouched. Reject an
            # old or substituted background before checking rendered fields.
            for strip in ((0,300,12,500),(1110,700,1122,900)):
                if ImageChops.difference(master.crop(strip), image.crop(strip)).getbbox() is not None:
                    return False
        # A blank owner master is not a rendered tip. Both the matchup area
        # and the selection/price area must contain actual data overlays.
        # The shortened formats still require the matchup, selection and
        # visible result panel. Tall legacy guards remain unchanged.
        required = ((40, 550, DIMENSIONS[0]-40, 692), (40, 952, DIMENSIONS[0]-40, 1024)) if is_tight else (
            (40, 900, DIMENSIONS[0]-40, 1170),
        )
        for box in ((40, 400, DIMENSIONS[0]-40, 520), *required):
            if ImageChops.difference(master.crop(box), image.crop(box)).getbbox() is None:
                return False
        return True
    except (OSError, ValueError, SyntaxError, TypeError):
        return False


def verified_bright_regular_payload(payload, market):
    if market not in REGULAR:
        return False
    expected = TIGHT_DIMENSIONS if market in TIGHT_CARD_VERSIONS else DIMENSIONS
    return verified_regular_payload(payload, expected_dimensions=expected, bright=True)

def _regular_kickoff(row):
    stamps=[row[k] for k in ("commence_time","kickoff_utc","_kickoff","kickoff","starts","time_utc","time")
            if _verified_time({"commence_time":row.get(k)})]
    if not stamps:
        raise ValueError("unverified kickoff")
    instants={datetime.fromisoformat(str(s).strip().replace("Z","+00:00")).astimezone(timezone.utc)
              for s in stamps}
    if len(instants)!=1:
        raise ValueError("contradictory kickoff evidence")
    return stamps[0], next(iter(instants))


def regular_tip_day(tip, run_day, window=None):
    """Resolve the Swiss fixture date, with next-day rollover only within the selected run window."""
    _, kickoff = _regular_kickoff(tip)
    base = date.fromisoformat(str(run_day)[:10])
    swiss_day = kickoff.astimezone(ZoneInfo("Europe/Zurich")).date()
    if swiss_day == base:
        return base
    if swiss_day == base + timedelta(days=1) and window is not None:
        start, end = window
        if (isinstance(start, datetime) and isinstance(end, datetime)
                and start.utcoffset() is not None and end.utcoffset() is not None
                and start <= kickoff < end):
            return swiss_day
    raise ValueError("fixture day differs from target date")


def send_regular(cards,token,chat,market,tip,target_date,log=print):
    if not token or not chat or market not in REGULAR:
        log("ORIGINAL_CARD_DEFERRED: unsupported market or missing destination")
        return None
    try:
        row=dict(tip)
        _book_price(row)
        # Never reinterpret an unverified local clock as a real fixture.
        stamp,kickoff=_regular_kickoff(row)
        if kickoff.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            log("ORIGINAL_CARD_DEFERRED: prematch fixture already started")
            return None
        # target_date is the publication's intended Swiss fixture day. Never
        # send a valid but wrong-day fixture from a stale candidate batch.
        if kickoff.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() != str(target_date)[:10]:
            log("ORIGINAL_CARD_DEFERRED: fixture day differs from target date")
            return None
        row["commence_time"]=stamp
        row["card_template_version"]=regular_card_version(market)
        if market == "1x2":
            from netrattler_reviewed_h2h import attach
            from netrattler_card_team_form import attach as attach_form
            row = attach_form(attach(row))
        entries=[(market,row)]
        payload=cards.render_card(entries,target_date)
        if not verified_bright_regular_payload(payload, market):
            log("ORIGINAL_CARD_DEFERRED: invalid or altered original PNG")
            return None
        if kickoff <= datetime.now(timezone.utc):
            log("ORIGINAL_CARD_DEFERRED: kickoff elapsed during render")
            return None
        mid=cards._send_photo(token,chat,"",payload,log)
        if not isinstance(mid,int) or isinstance(mid,bool) or mid<=0:
            return None
        # Do not send the same tip again if secondary card history fails.
        try:
            cards.save_card(chat,mid,entries,target_date,log)
        except Exception as exc:
            log("ORIGINAL_CARD_HISTORY_FAILED: "+type(exc).__name__)
        return mid
    except Exception as exc:
        log("ORIGINAL_CARD_DEFERRED: "+type(exc).__name__+": "+str(exc)[:100])
        return None


def send_correlated_combo(cards, token, chat, tip, target_date, log=print):
    """Dedicated observed BTTS+Over 2.5 route. No retry or legacy fallback."""
    if not token or not chat:
        return None
    try:
        from netrattler_correlated_combo_card import VERSION, receipt, verified_payload
        row = dict(tip)
        receipt(row)
        stamp, kickoff = _regular_kickoff(row)
        if kickoff.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() != str(target_date)[:10]:
            raise ValueError("fixture day differs from target date")
        if row.get("card_template_version") not in (None, VERSION):
            raise ValueError("unsupported existing correlated layout")
        row["commence_time"] = stamp
        row["card_template_version"] = VERSION
        entries = [("combo", row)]
        payload = cards.render_card(entries, target_date)
        if not verified_payload(payload):
            raise ValueError("invalid or altered correlated original PNG")

        def pre_send():
            try:
                receipt(row)
                return None
            except ValueError as exc:
                return str(exc)

        if pre_send():
            return None
        mid = cards._send_photo(token, chat, "", payload, log,
                                before_send=pre_send, max_attempts=1)
        if type(mid) is not int or mid <= 0:
            return None
        try:
            cards.save_card(chat, mid, entries, target_date, log)
        except Exception as exc:
            log("ORIGINAL_CARD_HISTORY_FAILED: " + type(exc).__name__)
        return mid
    except Exception as exc:
        log("CORRELATED_CARD_DEFERRED: " + type(exc).__name__ + ": " + str(exc)[:100])
        return None
