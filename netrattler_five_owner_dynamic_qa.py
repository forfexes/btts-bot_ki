"""Five NETRATTLER owner-reference families: strict OFFLINE dynamic card QA.

This module renders ONLY onto source-derived blank QA plates. It does not
approve artwork, send to Telegram, access the network, or create predictions.
All data must be supplied by a caller. Sandbox watermark is always visible.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import math
from typing import Mapping

from PIL import Image, ImageDraw

from netrattler_clean_card_renderer import PREMATCH_MAX_AGE, _crest, _logo, _stamp, _text
from netrattler_clean_master_builder import W, H
from netrattler_five_owner_reference_qa import SPECS, build

ROW_H = 110
BODY_TOP = 614
BODY_END = 1092


def _required(row, keys, prefix=""):
    if not isinstance(row, Mapping):
        raise ValueError(prefix + "verified record required")
    for key in keys:
        val = row.get(key)
        if val is None or isinstance(val, str) and not val.strip():
            raise ValueError(prefix + "missing " + key)


def _price(value):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Observed decimal bookmaker odds required") from None
    if not math.isfinite(number) or not (1.01 <= number <= 1000):
        raise ValueError("Invalid bookmaker decimal odds")
    return number


def _snapshot_quote_age(row, max_age):
    """Validate native API-Football scorer snapshot metadata without claiming live odds."""
    marker = row.get("quote_snapshot_source")
    if marker is None:
        return max_age  # Existing sources and historical receipts are unchanged.
    from netrattler_apif_scorer_quotes import APIF_SCORER_SNAPSHOT_SOURCE, APIF_SCORER_SNAPSHOT_MAX_AGE
    import unicodedata
    if marker != APIF_SCORER_SNAPSHOT_SOURCE or row.get("fixture_provider") != "api-football":
        raise ValueError("Unknown quote snapshot provenance")
    def name(value):
        return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())
    fixture = str(row.get("fixture_id") or "")
    bid, mid = row.get("provider_bookmaker_id"), row.get("provider_market_id")
    player = row.get("provider_player_name")
    side = row.get("player_side")
    market = str(row.get("provider_market_name") or "").strip().casefold()
    if (not fixture.isascii() or not fixture.isdecimal() or int(fixture) <= 0
            or str(int(fixture)) != fixture
            or type(bid) is not int or bid <= 0 or type(mid) is not int or mid <= 0
            or not isinstance(player, str) or not name(player)
            or side not in ("home", "away")
            or market != side + " anytime goal scorer"
            or row.get("quote_id") != ":".join(map(str,(fixture,bid,mid,player)))
            or row.get("odds_observed") is not True):
        raise ValueError("Original scorer snapshot receipt is incomplete")
    names = [name(row[k]) for k in ("player","player_name") if row.get(k)]
    if not names or not all(value == name(player) for value in names):
        raise ValueError("Scorer snapshot player identity differs")
    home, away = row.get("home"), row.get("away")
    match = str(row.get("match") or "")
    if (not home or not away) and " vs " in match:
        home, away = match.split(" vs ", 1)
    team_name = home if side == "home" else away
    team_names = [name(row[k]) for k in ("team","player_team") if row.get(k)]
    if not name(home) or not name(away) or not team_names or not all(value == name(team_name) for value in team_names):
        raise ValueError("Scorer snapshot team side differs")
    return min(max_age, APIF_SCORER_SNAPSHOT_MAX_AGE)


def _observed(row, now, prefix=""):
    _required(row, ("bookmaker", "quote_id", "quote_observed_at", "kickoff"), prefix)
    if row.get("quote_observed") is not True or row.get("price_estimated") is not False:
        raise ValueError(prefix + "bookmaker quote must be explicitly observed")
    seen, kickoff = _stamp(row["quote_observed_at"]), _stamp(row["kickoff"])
    if not seen <= now < kickoff or not timedelta(0) <= now-seen <= _snapshot_quote_age(row, PREMATCH_MAX_AGE):
        raise ValueError(prefix + "quote must be fresh and strictly pre-match")
    return kickoff


def _fixture(row):
    _required(row, ("fixture_id", "home", "away", "home_id", "away_id"))
    if (str(row["home_id"]) == str(row["away_id"])
            or str(row["home"]).casefold() == str(row["away"]).casefold()):
        raise ValueError("Ambiguous or identical opponents")
    return str(row["fixture_id"])


def _open_source(category):
    if category not in SPECS:
        raise ValueError("Only five genuine owner reference families supported")
    plate, meta = build(category)
    if (meta.get("production_approved") is not False
            or meta.get("classification") != "owner-derived_clean_QA_NOT_user_original"
            or meta.get("logo_backplates") is not False):
        raise ValueError("Unapproved source provenance incorrectly represented")
    with Image.open(BytesIO(plate)) as check:
        if check.format != "PNG" or check.size != (W, H):
            raise ValueError("Invalid owner-source-derived QA plate")
        check.verify()
    with Image.open(BytesIO(plate)) as image:
        return image.convert("RGBA").copy(), meta


def _draw_match(canvas, meta, match):
    _fixture(match)
    for slot, crest in zip(meta["floating_crest_slots"],
                          (match.get("home_crest"), match.get("away_crest"))):
        _crest(canvas, crest, slot)
    d = ImageDraw.Draw(canvas)
    _text(d, "VS", (W//2, 419), max_width=155, max_height=64,
          start_size=47, color="#FFE56C")
    _text(d, match["home"], (250, 559), max_width=248, max_height=42,
          start_size=23)
    _text(d, match["away"], (872, 559), max_width=248, max_height=42,
          start_size=23)
    # Unter "VS" steht die bestaetigte Anstosszeit (Schweizer Zeit), keine interne ID.
    label = match["fixture_id"]
    if match.get("kickoff"):
        from zoneinfo import ZoneInfo
        local = _stamp(match["kickoff"]).astimezone(ZoneInfo("Europe/Zurich"))
        label = ("Mo","Di","Mi","Do","Fr","Sa","So")[local.weekday()] + local.strftime(" %d.%m. · %H:%M")
    _text(d, label, (W//2, 484), max_width=355,
          max_height=36, start_size=22)


def _stat(row, key, now, fixture_id):
    stats = row.get("stats") or {}
    if not isinstance(stats, Mapping):
        raise ValueError("Verified statistic mapping required")
    item = stats.get(key)
    if item is None:
        if row.get("_production_stats_required"):
            raise ValueError("Missing verified statistic: " + key)
        return "—"
    _required(item, ("value", "source", "event_id", "observed_at"), key+": ")
    if str(item["event_id"]) != fixture_id or _stamp(item["observed_at"]) > now:
        raise ValueError("Mismatched or future observed stat")
    return str(item["value"])


def _single(category, canvas, meta, record, now, *, production=False):
    fixture = _fixture(record)
    _observed(record, now)
    _required(record, ("selection", "market", "bookmaker_odds"))
    allowed = {
        "btts": ("BTTS", "BEIDE TEAMS"),
        "goal": ("TOR", "GOAL", "OVER", "UNDER"),
        "corner": ("ECKE", "CORNER"),
    }[category]
    if not any(word in str(record["market"]).upper() for word in allowed):
        raise ValueError("Wrong market on original family card")
    value = _price(record["bookmaker_odds"])
    if production and category=="goal" and record.get("player_name"):
        for slot, crest in zip(meta["floating_crest_slots"],(record["home_crest"],record["away_crest"])):
            _crest(canvas,crest,slot)
        photo=_logo(record["player_photo"],128,158)
        canvas.alpha_composite(photo,(W//2-photo.width//2,433-photo.height//2))
        d=ImageDraw.Draw(canvas)
        for key,x in (("home",250),("away",872)):
            _text(d,record[key],(x,559),max_width=248,max_height=42,start_size=23)
        _text(d,record["player_name"],(W//2,602),max_width=395,max_height=31,start_size=23,color="#FFE56C")
        _text(d,_stamp(record["kickoff"]).strftime("%d.%m. %H:%M UTC"),(W//2,563),max_width=330,max_height=29,start_size=16)
    else:
        _draw_match(canvas, meta, record)
    d = ImageDraw.Draw(canvas)
    for index in (1, 2, 3):
        name = f"stat_{index}"
        slot = meta["blank_slots"][name]
        _text(d, _stat(record, name, now, fixture),
              (int(slot["x"])+int(slot["width"])//2,
               int(slot["y"])+int(slot["height"])//2),
              max_width=int(slot["width"])-18,
              max_height=int(slot["height"])-9, start_size=27)
    _text(d, f'{record["selection"]} @{value:.2f}', (685, 1168),
          max_width=466, max_height=45, start_size=30, color="#FFE56C")
    return canvas, 0


def _mini_crest(canvas, logo, center):
    icon = _logo(logo, 48, 48)
    cx, cy = center
    x, y = round(cx-icon.width/2), round(cy-icon.height/2)
    if min(x, y) < 0 or x + icon.width > canvas.width or y + icon.height > canvas.height:
        raise ValueError("Authentic crest exceeds selected row")
    canvas.alpha_composite(icon, (x, y))


FORMULA_QUOTE_LABEL = "FORMELQUOTE · KEINE BUCHMACHERQUOTE"


def _ticket(category, record, now, *, allow_names_only=False):
    formula_only = record.get("formula_only") is True
    if formula_only:
        if (record.get("combined_odds_observed") is True
                or record.get("combined_quote_id")
                or record.get("combined_odds") is not None):
            raise ValueError("Formula-only analysis cannot claim a bookmaker ticket")
        total = None
    else:
        _required(record, ("bookmaker", "combined_quote_id", "combined_odds",
                           "kickoff", "quote_observed_at"))
        if record.get("combined_odds_observed") is not True or record.get("price_estimated") is not False:
            raise ValueError("Confirmed combined bookmaker ticket required")
        _observed(dict(record, quote_id=record["combined_quote_id"], quote_observed=True), now)
        total = _price(record["combined_odds"])
    legs = record.get("legs")
    max_legs = 10  # Builder, Combo and Cross/Mix: EVERY count 2..10
    if not isinstance(legs, (list, tuple)) or not 2 <= len(legs) <= max_legs:
        raise ValueError("2 through valid max individually verified legs required")
    for idx, leg in enumerate(legs, 1):
        _fixture(leg)
        _required(leg, ("market", "selection", "bookmaker_odds"), prefix=f"leg {idx}: ")
        _observed(leg, now, prefix=f"leg {idx}: ")
        _price(leg["bookmaker_odds"])
        if not formula_only and str(leg["bookmaker"]).casefold() != str(record["bookmaker"]).casefold():
            raise ValueError("Ticket and legs need same real sportsbook")
        from netrattler_premium_live_bridge import is_names_only
        if not all(isinstance(leg.get(k), Image.Image) or (allow_names_only and is_names_only(leg,k))
                   for k in ("home_crest", "away_crest")):
            raise ValueError("Each fixture needs real transparent club emblems")
        if (str(leg.get("player_name") or "").strip()
                and (not leg.get("player_id") or not (isinstance(leg.get("player_photo"), Image.Image)
                                                  or (allow_names_only and is_names_only(leg,"player_photo"))))):
            raise ValueError("Player builder leg requires authentic athlete photo and player ID")
    if formula_only:
        from premium_joint_formula import estimate_combo
        analysis = estimate_combo([
            dict(event_id=leg["fixture_id"], odds=leg["bookmaker_odds"],
                 odds_observed=True, model_probability=leg.get("model_probability"))
            for leg in legs
        ])
        total = analysis["indicative_leg_product"]
        if total is None:
            raise ValueError("Formula requires individual observed prices")
    return legs, total


def _multi_canvas(base, count):
    # The five-asset clean builder/combo source has a BLANK lower body.
    # Insert new empty original-derived arena area, never old screenshot data.
    extra = max(0, count*ROW_H+36-(BODY_END-BODY_TOP))
    if not extra:
        return base, 0
    expanded = Image.new("RGBA", (W, H+extra), (3, 16, 29, 255))
    expanded.alpha_composite(base.crop((0, 0, W, BODY_END)), (0, 0))
    # Extend only the already-clean, data-free arena. Match the original
    # 70px background grid rhythm, preserving its ambient sides and cyan
    # vertical rails instead of inserting a solid dark rectangle/seam.
    band = base.crop((0, 882, W, 952))
    for offset in range(0, extra, 70):
        height = min(70, extra-offset)
        expanded.alpha_composite(band.crop((0, 0, W, height)),
                                 (0, BODY_END+offset))
    # The central stadium/grid repeats, but the original OUTER floodlight
    # vignette must not repeat as a solid greenish stripe. Interpolate its
    # left/right 78px from the immediately adjoining original rows, so
    # their colors meet with no visible horizontal color cut.
    transitions = Image.new("RGBA", (W, 2))
    transitions.paste(base.crop((0, BODY_END-1, W, BODY_END)), (0, 0))
    transitions.paste(base.crop((0, BODY_END, W, BODY_END+1)), (0, 1))
    smooth = transitions.resize((W, extra), Image.Resampling.BILINEAR)
    for x0, x1 in ((0, 78), (W-78, W)):
        expanded.paste(smooth.crop((x0, 0, x1, extra)),
                       (x0, BODY_END))
    expanded.alpha_composite(base.crop((0, BODY_END, W, H)),
                             (0, BODY_END+extra))
    return expanded, extra


def _bright_plate(category,count=0):
    from netrattler_bright_background import load_bright_master
    from netrattler_clean_master_builder import _font,_fitted
    _,title,labels=SPECS[category]
    extra=max(0,count*ROW_H+36-(BODY_END-BODY_TOP)) if count else 0
    bg=load_bright_master()
    if extra:
        im=Image.new('RGBA',(W,H+extra));im.paste(bg.crop((0,0,W,290)),(0,0));im.paste(bg.crop((0,290,W,H)).resize((W,H+extra-290),Image.Resampling.LANCZOS),(0,290))
    else:
        im=bg
    layer=Image.new('RGBA',im.size);d=ImageDraw.Draw(layer)
    d.rounded_rectangle((145,261,977,324),radius=23,fill=(6,20,33,160),outline='#FDD348',width=4)
    d.text((561,292),title,font=_fitted(d,title,794,43),anchor='mm',fill='#FFE56C',stroke_width=2,stroke_fill='#1A1010')
    d.rounded_rectangle((131,330,991,596),radius=22,fill=(7,25,38,100),outline='#25DFFF',width=4)
    if not count:
        for i,label in enumerate(labels):
            y=638+i*142;d.rounded_rectangle((131,y,991,y+114),radius=18,fill=(8,26,41,180),outline='#25CFF4',width=3)
            d.text((157,y+28),label,font=_fitted(d,label,480,27),fill='#F4D05D',stroke_width=1,stroke_fill='#071525')
    d.rounded_rectangle((135,1102+extra,986,1233+extra),radius=24,fill=(37,27,10,180),outline='#EAC441',width=5)
    d.text((190,1146+extra),'TIPP / QUOTE',font=_font(32),fill='#F9E49A',stroke_width=1,stroke_fill='#1A1010')
    d.rounded_rectangle((350,1241+extra,772,1299+extra),radius=18,fill=(3,18,31,180),outline='#20DFFF',width=3)
    d.rounded_rectangle((100,1310+extra,1022,1383+extra),radius=16,fill=(6,19,31,180),outline='#1DCFF2',width=3)
    d.text((561,1347+extra),'NETRATTLER AI',anchor='mm',font=_font(39),fill='#FCFCFF')
    im.alpha_composite(layer);return im,extra


def _multi(category, base, record, now, *, settlement=None, production=False):
    legs, total = _ticket(category, record, now, allow_names_only=production)
    from netrattler_candidate_settlement import grades, LABELS, COLORS
    from premium_joint_formula import format_observed_leg_odds, SOURCE_DECIMAL_FORMAT
    states = grades(record, settlement)
    from netrattler_bright_background import active
    canvas, extra = _bright_plate(category,len(legs)) if active() else _multi_canvas(base,len(legs))
    draw = ImageDraw.Draw(canvas)
    fixture_count = len({str(leg["fixture_id"]) for leg in legs})
    match_caption = "MEHRERE SPIELE" if fixture_count > 1 else "EIN SPIEL"
    _text(draw, match_caption, (W//2, 428),
          max_width=346, max_height=45, start_size=26, color="#FFE56C")
    quote_label = FORMULA_QUOTE_LABEL if record.get("formula_only") is True else "ECHTE GESAMTQUOTE"
    _text(draw, f"{len(legs)} AUSWAHLEN · {quote_label}",
          (W//2, 487), max_width=470, max_height=32, start_size=16)
    for idx, leg in enumerate(legs, 1):
        y = BODY_TOP + 15 + (idx-1)*ROW_H
        draw.rounded_rectangle((125, y, W-125, y+ROW_H-8),
                               radius=12, fill="#081E30", outline="#1FBADD", width=2)
        from netrattler_premium_live_bridge import is_names_only
        if not (production and is_names_only(leg, "home_crest")):
            _mini_crest(canvas, leg["home_crest"], (173,y+48))
        if not (production and is_names_only(leg, "away_crest")):
            _mini_crest(canvas, leg["away_crest"], (244,y+48))
        _text(draw, f'{idx}. {leg["home"]} – {leg["away"]}',
              (550,y+27), max_width=440, max_height=32, start_size=18)
        player_name = str(leg.get("player_name") or "").strip()
        if player_name and not (production and is_names_only(leg, "player_photo")):
            photo = _logo(leg["player_photo"], 48, 78)
            canvas.alpha_composite(photo, (300-photo.width//2, y+48-photo.height//2))
        market_text = f'{leg["market"]} · {leg["selection"]}'
        if player_name:
            market_text = player_name + " · " + market_text
        _text(draw, market_text,
              (540,y+56), max_width=430, max_height=28, start_size=17,
              color="#FFE56C")
        # Every leg carries its own verified fixture start, not one
        # invented shared time for a cross-game ticket.
        leg_time = _stamp(leg["kickoff"]).strftime("%d.%m.%Y %H:%M UTC")
        _text(draw, leg_time, (540,y+84), max_width=410,
              max_height=23, start_size=17, color="#AEC8D5")
        leg_price = _price(leg["bookmaker_odds"])
        # Receipts predating this marker must redraw their original digits.
        precise = (category in ("builder", "cross_mix")
                   and record.get("individual_quote_format") == SOURCE_DECIMAL_FORMAT)
        price_text = format_observed_leg_odds(leg_price) if precise else f"{leg_price:.2f}"
        _text(draw, '@' + price_text,
              (938,y+36 if states else y+49), max_width=96, max_height=37, start_size=20,
              color="#40F58A")
        if states:
            state=states[idx-1]
            _text(draw, LABELS[state], (938,y+74), max_width=96,
                  max_height=24, start_size=14, color=COLORS[state])
    price_text = f'BERECHNET {total:.2f}' if record.get('formula_only') is True else f'@{total:.2f}'
    _text(draw, f'{category.upper()} {len(legs)} · {price_text}',
          (685, 1169+extra), max_width=470, max_height=45,
          start_size=27, color="#FFE56C")
    return canvas, extra


def _compact_corner(record, now, settlement):
    """Render the approved two-column Corner layout on the clean stadium."""
    from zoneinfo import ZoneInfo
    import netrattler_master_cards as master
    from netrattler_candidate_settlement import grades, LABELS, COLORS
    from netrattler_corner_template import first, fmt

    _fixture(record)
    kickoff = _observed(record, now).astimezone(ZoneInfo("Europe/Zurich"))
    _required(record, ("market", "selection", "bookmaker_odds"))
    if not any(word in str(record["market"]).upper() for word in ("ECKE", "CORNER")):
        raise ValueError("Wrong market on Corner Sniper card")
    price = _price(record["bookmaker_odds"])
    states = grades(record, settlement)
    pitch_first = record.get("corner_layout") == "compact-v2"
    body_shift = 178 if pitch_first else 0
    canvas = master._master()
    cyan, gold, white = "#61DFFA", "#FFD064", "#F6F7FC"
    muted, rail, body = "#ABCBDD", "#2A5870", "#071525"
    draw = ImageDraw.Draw(canvas)

    def label(text, x, y, width, size, color=white):
        _text(draw, str(text), (x, y), max_width=width, max_height=size + 12,
              start_size=size, color=color)

    def panel(bounds, outline, fill=body):
        draw.rounded_rectangle(bounds, radius=24, fill=fill, outline=outline, width=2)

    draw.line((108, 296, 280, 296), fill=cyan, width=2)
    draw.line((842, 296, 1014, 296), fill=cyan, width=2)
    panel((286, 264, 836, 328), gold)
    label("CORNER SNIPER", 561, 296, 500, 41, gold)
    meta = " · ".join(filter(None, (str(record.get("league") or "").strip(),
                                  kickoff.strftime("%d.%m.%Y · %H:%M Uhr"))))
    label(meta, 561, 354, 770, 20, muted)
    for side, x in (("home", 278), ("away", 844)):
        master._crest(canvas, record[side + "_crest"], (x, 487), 158)
        label(record[side], x, 592, 405, 36)
    label("VS", 561, 495, 135, 58, gold)

    rows = []
    for window in (10, 15):
        values = [first(record, f"{side}_corners_l{window}", f"{side}_l{window}_corners",
                        f"{side}_avg_corners_l{window}", f"{side}_corners_l{window}_avg")
                  for side in ("home", "away")]
        if all(v is not None for v in values):
            rows.append((f"Ø Ecken · L{window}", *map(fmt, values)))
    # Older receipts can carry verified averages without a labelled window.
    # Show those as averages, never as L10/L15 or as empty placeholder boxes.
    averages = [first(record, side + "_avg_corners") for side in ("home", "away")]
    if len(rows) < 2 and all(v is not None for v in averages):
        rows.append(("Ø Ecken · Historie", *map(fmt, averages)))
    h2h = first(record, "h2h_avg_corners")
    if rows or h2h is not None:
        panel((60, 636+body_shift, 1063, 969+body_shift), cyan)
        label("ECKENPROFIL", 188, 670+body_shift, 205, 27, cyan)
        draw.line((86, 702+body_shift, 1037, 702+body_shift), fill=rail, width=2)
        if rows:
            label(record["home"].upper(), 291, 733+body_shift, 372, 27)
            label(record["away"].upper(), 832, 733+body_shift, 372, 27)
            draw.line((561, 713+body_shift, 561, 892+body_shift), fill=rail, width=2)
            for i, (caption, home, away) in enumerate(rows):
                y = 798 + body_shift + 62 * i
                draw.line((88, y-31, 1037, y-31), fill=rail, width=2)
                for start, value in ((0, home), (558, away)):
                    label(caption, 199+start, y, 224, 21, muted)
                    label(value, 393+start, y, 107, 34, gold)
        if h2h is not None:
            label("H2H · Ø " + fmt(h2h) + " Ecken", 561, 928+body_shift, 620, 23, muted)

    y = 645 if pitch_first else (994 if rows or h2h is not None else 854)
    if pitch_first:
        panel((60, y, 1063, y+145), gold)
        draw.line((785, y+23, 785, y+120), fill=rail, width=2)
    else:
        panel((60, y, 780, y+145), cyan)
        panel((796, y, 1063, y+145), gold)
    label("ECKENMARKT", 164, y+37, 156, 22, cyan)
    label(record["selection"], 407, y+90, 624, 50)
    label("QUOTE", 930, y+37, 228, 22, muted)
    label(f"{price:.2f}".replace(".", ","), 930, y+93, 227, 59, gold)
    if any(" L" in caption for caption, *_ in rows):
        label("L10 = 10 Spiele · L15 = 15 Spiele", 561, 1175, 732, 21, muted)

    panel((60, 1230, 1063, 1290), gold)
    label("AUSWERTUNG", 186, 1260, 202, 25)
    status = LABELS[states[0]] if states else "OFFEN"
    count = settlement["legs"][0].get("corners_total") if states and pitch_first else None
    if type(count) is int and 0 <= count <= 60:
        status = f"{count} {'Ecke' if count == 1 else 'Ecken'} · {status.capitalize()}"
    label(status, 841 if pitch_first else 942, 1260, 380 if pitch_first else 208,
          31 if pitch_first else 25, COLORS[states[0]] if states else gold)
    # The shared Telegram transport supplies @prophunter as the caption.
    return master._png(canvas)


def render_owner_reference_qa(category, record, *, now=None, settlement=None, production=False):
    """Return a watermarked synthetic-data preview only, never an approved tip."""
    if not isinstance(record, Mapping):
        raise ValueError("Strict verified fixture or ticket mapping required")
    now = _stamp(now or datetime.now(timezone.utc))
    if production:
        from netrattler_candidate_production import validate_release_and_data
        validate_release_and_data(category,record,now=now,settlement=settlement)
        if category == "corner" and record.get("corner_layout") in ("compact-v1", "compact-v2"):
            return _compact_corner(record, now, settlement)
        if category == "goal" and record.get("goal_layout"):
            from netrattler_goal_hunter_card import GOAL_LAYOUTS, render_goal_hunter
            if record["goal_layout"] in GOAL_LAYOUTS:
                return render_goal_hunter(record, now, settlement)
    image, meta = _open_source(category)
    if category in ("builder", "combo"):
        image, extra = _multi(category, image, record, now, settlement=settlement, production=production)
    else:
        from netrattler_bright_background import active
        if active():
            image = _bright_plate(category)[0]
        image, extra = _single(category, image, meta, record, now, production=production)
    d = ImageDraw.Draw(image)
    from netrattler_candidate_settlement import footer
    _text(d, footer(record, settlement,production=production), (W//2, 1268+extra),
          max_width=398, max_height=43, start_size=25, color="#FFFFFF")
    buffer = BytesIO()
    image.convert("RGB").save(buffer, "PNG", optimize=True)
    return buffer.getvalue()
