"""Production adapter for verified NETRATTLER premium match masters.

No Telegram, Supabase or web calls here. The caller supplies verified team
crest image bytes; missing crests fail closed instead of using fake shields.
"""
from __future__ import annotations

import io
import math
import os

from PIL import Image, ImageDraw, ImageFont
from netrattler_premium_verified_cards import render_verified_png

MARKETS = {
    "btts": ("btts", "BTTS YES"),
    "over25": ("over", "OVER 2.5 YES"),
    "btts_ht": ("btts_halftime", "BTTS 1. HZ"),
    "over15_ht": ("over_halftime", "OVER 1.5 1. HZ"),
    "1x2": ("match_result", "1X2"),
    "combo": ("cross_mix", "BTTS + OVER 2.5"),
    "var": ("var", "VAR-EINGRIFF – JA"),
}


def _price(tip, market=None):
    # A combined ticket is not an individual-leg price. Its independently
    # observed bookmaker total can exceed 100 for large 6-12 leg parlays.
    if market == "combo":
        evidence = tip.get("features") if isinstance(tip.get("features"), dict) else {}
        # A stored observed flag and ticket ID do not turn formula-derived
        # odds into an actual bookmaker quote. Old source writers used both
        # root and nested feature fields for these contradictory markers.
        def is_estimated(source):
            return (source.get("combined_quote_calculated") is True
                    or source.get("builder_odds_estimated_from_legs") is True
                    or str(source.get("price_type") or "").strip().lower()
                    in {"estimated", "derived_builder", "calculated_from_leg_odds"})
        observed = (tip.get("combined_odds_observed") is True
                    or evidence.get("combined_odds_observed") is True)
        quote_id = str(tip.get("combined_quote_id")
                       or evidence.get("combined_quote_id") or "").strip()
        if not observed or not quote_id or is_estimated(tip) or is_estimated(evidence):
            raise ValueError("Verified bookmaker combined ticket missing")
        # Never use plain odds/oddsYes here: they may contain a single-leg quote.
        keys = ("combined_odds", "total_odds")
        ceiling = 100000.0
    else:
        keys = ("oddsYes", "odds", "odd", "price")
        ceiling = 100.0
    for key in keys:
        try:
            num = float(tip.get(key))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(num) and 1.01 <= num < ceiling:
            return num
    raise ValueError("Verified original bookmaker odds missing")


def _font(size=28):
    for name in ("/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _crest(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 150:
        raise ValueError("Real team crest missing: no placeholders allowed")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        if min(im.size) < 40:
            raise ValueError("Team crest has insufficient resolution")
        crest=im.convert("RGBA")
        # A full opaque JPG/PNG rectangle is a pasted sticker, NOT a
        # transparent free-floating team emblem. Refuse it, never invent a
        # backing disc or attempt to remove a photographed background.
        alpha=crest.getchannel("A")
        if alpha.getextrema()[0]>=255:
            raise ValueError("Crest provider returned opaque rectangular tile")
        visible=alpha.point(lambda v:255 if v>=24 else 0).getbbox()
        if visible is None:
            raise ValueError("Authentic crest has no visible artwork")
        crest=crest.crop(visible)
        if min(crest.size)<12:
            raise ValueError("Visible genuine crest too small")
        return crest
    except (OSError, ValueError) as exc:
        raise ValueError("Invalid genuine team crest") from exc


def _fit(draw, text, maxwidth, size=26):
    text = str(text or "").strip()
    for n in range(size, 15, -1):
        f = _font(n)
        if draw.textbbox((0,0),text,font=f)[2] <= maxwidth:
            return f
    raise ValueError("Team text would overflow approved premium layout")


def verified_match_clubs(tip):
    """Club names used by the renderer, also used to load exact crest receipts."""
    name = str(tip.get("match") or "")
    if " vs " in name:
        home, away = [p.strip() for p in name.split(" vs ",1)]
    elif " - " in name:
        home, away = [p.strip() for p in name.split(" - ",1)]
    else:
        raise ValueError("Two verified club names required")
    if not home or not away or home == away:
        raise ValueError("Invalid verified club pairing")
    return name, home, away


def render(entries, target_date, *, crest_provider, result=None):
    # Central direct-call guard: SVG skeletons and patched owner screenshots
    # are not equivalent to visually accepted user-original Telegram masters.
    strict = os.getenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1") != "0"
    if strict:
        from netrattler_stadium_portrait import REGULAR, master_ready
        if len(entries)!=1 or entries[0][0] not in REGULAR or not master_ready():
            raise ValueError("premium_master_not_visually_approved")
    if len(entries) != 1:
        raise ValueError("Premium single-market card needs one real selection")
    market, tip = entries[0]
    if market not in MARKETS:
        raise ValueError("Premium market not mapped: " + str(market))
    if not isinstance(tip, dict) or tip.get("_no_real_odds") or tip.get("synthetic") or tip.get("estimated_odds"):
        raise ValueError("Unverified odds or tip cannot be rendered")
    name, home, away = verified_match_clubs(tip)
    # Real bookmaker/source evidence must exist in the original guarded tip.
    provenance = (tip.get("bookmaker") or tip.get("odds_source")
                  or tip.get("_source") or tip.get("source"))
    if not str(provenance or "").strip():
        raise ValueError("Real bookmaker source missing")
    category, selection = MARKETS[market]
    if market == "var":
        # VAR bookie rule coverage and event-level settlement are not yet
        # verified globally. A parser-observed price is NOT a publishable tip.
        if tip.get("tip_eligible") is not True or tip.get("settlement_rule_verified") is not True:
            raise ValueError("VAR publication blocked: bookmaker rules/settlement not verified")
        from datetime import datetime
        start = str(tip.get("commence_time") or "").strip()
        try:
            kickoff = datetime.fromisoformat(start.replace("Z", "+00:00"))
            if kickoff.tzinfo is None or kickoff.utcoffset() is None:
                raise ValueError("naive kickoff")
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("VAR publication requires a verified timezone-aware match kickoff") from exc
        # Both fields may be supplied by different upstream collectors.
        # Never let a YES selection conceal a contradictory NO tip (or vice versa).
        declarations = [str(tip[key]).strip().upper()
                        for key in ("selection", "tip")
                        if tip.get(key) is not None and str(tip[key]).strip()]
        if not declarations or any(value not in ("YES", "JA", "TRUE", "1")
                                   for value in declarations):
            raise ValueError("VAR-EINGRIFF JA requires consistent verified YES selections")
    # Never publish "YES" when a qualified source pick actually says NO.
    # The absence of a separate selection field is valid for markets whose
    # canonical type already implies YES, but explicit contradictory values
    # must fail closed instead of silently reversing the betting direction.
    if market in ("btts", "over25", "btts_ht", "over15_ht", "combo"):
        # Two upstream direction fields can disagree. Do not ignore a NO
        # merely because another field happens to contain YES.
        declarations = (str(tip.get(key) or "").strip().upper()
                        for key in ("selection", "tip"))
        if any(declared in ("NO", "NEIN", "FALSE", "0", "UNDER", "UNTER")
               for declared in declarations):
            raise ValueError("Market selection contradicts premium YES artwork")
    if market == "combo":
        # A combined bet needs an independently observed ticket quote.
        # Multiplying component prices does not establish its bookmaker price.
        if (tip.get("combined_odds_observed") is not True
                or not str(tip.get("combined_quote_id") or "").strip()):
            raise ValueError("Combo requires verified combined bookmaker quote")
    if market == "1x2":
        selections = [str(tip[k]).strip().upper()
                      for k in ("selection", "tip")
                      if tip.get(k) is not None and str(tip[k]).strip()]
        if not selections or any(choice not in
               ("1", "X", "2", "1X", "X2", "12", "HOME", "DRAW", "AWAY")
               for choice in selections):
            raise ValueError("1X2 selection not verified")
        canonical = {"HOME": "1", "DRAW": "X", "AWAY": "2"}
        canonical_selections = {canonical.get(x, x) for x in selections}
        if len(canonical_selections) != 1:
            raise ValueError("Conflicting 1X2 selections")
        selection = canonical_selections.pop()
    if strict:
        from netrattler_stadium_portrait import render_regular
        from netrattler_premium_live_bridge import _book_price
        price, _book = _book_price(tip)
        if price != _price(tip, market):
            raise ValueError("Conflicting source quote")
        from netrattler_crest_identity import same_club
        if same_club(home, away):
            raise ValueError("Duplicate club identity in verified fixture")
        from netrattler_one_x_two_card import NAME_ONLY_CREST, _asset
        def native_id(key):
            value = tip.get(key)
            return (str(value) if type(value) in (str, int) and
                    str(value).isascii() and str(value).isdecimal() and
                    0 < len(str(value)) <= 20 and int(value) > 0 else "")
        identity = (native_id("fixture_id") and native_id("home_id") and
                    native_id("away_id") and
                    int(native_id("home_id")) != int(native_id("away_id")) and
                    all(not tip.get(side) or same_club(tip[side], team)
                        for side, team in (("home", home), ("away", away))))

        def may_omit_media_only():
            """A missing image cannot veto a verified regular pick.

            Native IDs are preferred, but legacy regular-source picks may
            carry only an exact matchup and a verified fixture kickoff.
            This changes *media* availability only: price, bookmaker, market,
            direction, source and kickoff remain protected by the existing
            regular send gate. Reject contradictory or malformed supplied IDs.
            """
            if not all(not tip.get(side) or same_club(tip[side], team)
                       for side, team in (("home", home), ("away", away))):
                return False
            for field in ("fixture_id", "home_id", "away_id"):
                if tip.get(field) not in (None, "") and not native_id(field):
                    return False
            home_id, away_id = native_id("home_id"), native_id("away_id")
            if home_id and away_id and home_id == away_id:
                return False
            if identity:
                return True
            # A missing crest must never manufacture a missing game. Require
            # the original unambiguous, timezone-aware fixture kickoff and
            # its matching local day for source records without native IDs.
            try:
                from netrattler_strict_delivery import _regular_kickoff
                from zoneinfo import ZoneInfo
                _, kickoff = _regular_kickoff(tip)
                return (kickoff.astimezone(ZoneInfo("Europe/Zurich"))
                        .date().isoformat() == str(target_date)[:10])
            except (ValueError, TypeError, OverflowError, AttributeError):
                return False

        media_only_ok = may_omit_media_only()

        def verified_team_crest(team, side):
            marker = "names_only_" + side + "_crest"
            if result is not None and tip.get(marker) is True:
                if not media_only_ok:
                    raise ValueError("Verified fixture required for names-only crest")
                return NAME_ONLY_CREST
            # Old original cards without a marker must never silently become
            # names-only at settlement. Only a new, exact fixture may omit art.
            # An upstream exception is not proof of unavailable artwork.
            raw = crest_provider(team)
            try:
                if not raw:
                    raise ValueError(f"Real team crest missing: {' '.join(team.split())[:64]} (no placeholders allowed)")
                crest = _crest(raw)
                if result is None and media_only_ok:
                    # Match the actual production _pair artwork requirements.
                    _asset(crest, (146, 146), contrast=True)
            except ValueError as exc:
                # Only known decode/visible-art failures after a returned
                # provider payload justify a name-only slot.
                media_error = (str(exc).startswith("Real team crest missing: ") or
                               str(exc) in ("Invalid genuine team crest",
                                   "Real team crest missing: no placeholders allowed",
                                   "Opaque rectangular tile or blank artwork prohibited",
                                   "Original visible artwork too small",
                                   "Original artwork requires too much enlargement"))
                if result is not None or not media_only_ok or not media_error:
                    raise
                tip[marker] = True
                return NAME_ONLY_CREST
            if result is None:
                tip.pop(marker, None)
            return crest

        first, second = verified_team_crest(home, "home"), verified_team_crest(away, "away")
        # Compare visible emblems, not file names or provider URLs. A provider
        # may return the same club image for both different fixture teams.
        def fingerprint(crest):
            im = crest.copy()
            im.thumbnail((96, 96), Image.Resampling.LANCZOS)
            return im.size, im.tobytes()
        if (first is not NAME_ONLY_CREST and second is not NAME_ONLY_CREST and
                fingerprint(first) == fingerprint(second)):
            raise ValueError("Duplicate visible club crest in verified fixture")
        return render_regular(market, selection, tip, home, away, first, second, price, result)
    # Owner-provided authentic BTTS image is now the primary renderer,
    # never a generic substitute SVG. Always clear its baked-in example odds.
    if market == "btts":
        from netrattler_btts_owner_original import render as render_owner_btts
        first = _crest(crest_provider(home))
        second = _crest(crest_provider(away))
        return render_owner_btts(tip,home,away,first,second,_price(tip),result)
    image_bytes = render_verified_png(category, [{
        "match": name, "market": selection,
        "bookmaker_odds": _price(tip, market), "bookmaker": str(provenance),
    }])
    first = _crest(crest_provider(home))
    second = _crest(crest_provider(away))
    with Image.open(io.BytesIO(image_bytes)) as source:
        im = source.convert("RGBA")
    draw = ImageDraw.Draw(im)
    for crest, team, cx in ((first,home,280),(second,away,842)):
        # Crop transparent outer padding in _crest(), then scale the actual
        # emblem up OR down as needed. thumbnail() alone left small crests
        # glued tiny to the top edge of the 116px region.
        zoom=min(104/crest.width,104/crest.height)
        if zoom>4:
            raise ValueError("Genuine club crest too small for premium floating position")
        dims=(max(1,round(crest.width*zoom)),
              max(1,round(crest.height*zoom)))
        crest=crest.resize(dims,Image.Resampling.LANCZOS)
        # 104px max height centred at 283 => y231..335.
        # This also protects the immutable owner/header pixels above y225
        # and leaves at least 14px before the team-name typography.
        im.alpha_composite(crest,(round(cx-crest.width/2),
                                  round(283-crest.height/2)))
        draw.text((cx,361),team,font=_fit(draw,team,430),fill="#FAFCFF",anchor="mm")
    league = str(tip.get("league") or "").strip()
    if league:
        draw.text((561,530),league[:55],font=_fit(draw,league[:55],950,26),
                  fill="#27E6FF",anchor="mm")
    if market == "var":
        from zoneinfo import ZoneInfo
        t = kickoff.astimezone(ZoneInfo("Europe/Zurich")).strftime("%d.%m.%Y · %H:%M")
    else:
        t = str(tip.get("time_local") or tip.get("time") or "").strip()
    if t:
        draw.text((561,585),t[:25],font=_font(27),fill="#FAFCFF",anchor="mm")
    probability = tip.get("probability")
    try:
        n = float(probability)
        if math.isfinite(n) and 0 <= n <= 100:
            draw.text((561,1235),f"MODELL  {n:.1f}%",font=_font(31),
                      fill="#FFE16A",anchor="mm")
    except (ValueError,TypeError):
        pass
    if isinstance(result,dict):
        marks=result.get("marks") or {}
        ft=str(result.get("ft") or "").strip()
        mark=marks.get("0") if isinstance(marks,dict) else None
        status={"win":"GEWONNEN","won":"GEWONNEN","loss":"VERLOREN",
                "lost":"VERLOREN","void":"VOID"}.get(str(mark).lower(),"")
        if ft or status:
            draw.text((561,1280),("FT "+ft+"  "+status).strip()[:46],
                      font=_font(26),fill="#3AFD75" if status=="GEWONNEN" else "#FAFCFF",
                      anchor="mm")
    buf=io.BytesIO()
    im.convert("RGB").save(buf,format="PNG")
    return buf.getvalue()
