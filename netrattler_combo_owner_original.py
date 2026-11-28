"""NETRATTLER COMBO 3–12 legs derived from the actual 7/9 PNG originals.

Always preserve the owner's crown, header and original footer; unused row
space is physically removed, and no synthetic generic design is ever used.
Unconfirmed combo prices are explicitly marked as calculated from leg quotes.
No Telegram or network calls.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import math
import os

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

ROOT=Path(__file__).resolve().parent/"assets"/"original_templates"
W,H=1122,1402
NAVY="#071523"
CYAN="#25DFFF"
GOLD="#FFD74D"
WHITE="#F7FBFF"
GREEN="#3FF095"


def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:return ImageFont.truetype(path,size)
        except OSError:pass
    return ImageFont.load_default()


def _label(draw, value, x,y,max_width, size=28,color=WHITE):
    name=str(value or "").strip()
    if not name:
        raise ValueError("COMBO original missing verified field")
    while size>=14 and draw.textlength(name,font=_font(size))>max_width:
        size-=1
    if size<14:
        raise ValueError("Original COMBO text exceeds verified card width")
    draw.text((x,y),name,font=_font(size),fill=color,anchor="mm",
              stroke_width=1,stroke_fill="#01040B")


def _photo_crest(data):
    if not isinstance(data,(bytes,bytearray)) or len(data)<100:
        raise ValueError("Echtes Vereins-Wappen fehlt: keine Platzhalter erlaubt")
    try:
        with Image.open(BytesIO(data)) as source:
            source.load()
            if min(source.size)<40:
                raise ValueError("Low-resolution club crest")
            crest=source.convert("RGBA")
            if crest.getchannel("A").getextrema()[0]>=255:
                raise ValueError("Opaque Combo club crest sticker rejected")
            visible=crest.getchannel("A").point(
                lambda v: 255 if v>=24 else 0).getbbox()
            if visible is None:
                raise ValueError("Club crest has no visible emblem")
            crest=crest.crop(visible)
            if min(crest.size)<12:
                raise ValueError("Real club emblem is too small")
            return crest
    except OSError as exc:
        raise ValueError("Unreadable club crest") from exc


def _num(value,what,minimum,maximum):
    try:num=float(value)
    except (ValueError,TypeError):raise ValueError("Verified "+what+" missing") from None
    if not math.isfinite(num) or not minimum<=num<=maximum:
        raise ValueError("Verified "+what+" outside allowed range")
    return num


def _owner_canvas(n):
    """Load a verified 7/9 source and crop unused rows, never generate a fallback.

    The header and footer are pixel copies from the real owner reference.
    The middle section is repainted with exactly n selection rows.
    """
    if not 3 <= n <= 12:
        raise ValueError("Original COMBO requires 3–12 legs")
    source_legs = 7 if n <= 7 else 9
    path = ROOT / f"NETRATTLER_COMBO_{source_legs}_originalkarte.png"
    if not path.is_file():
        raise FileNotFoundError(f"Actual COMBO-{source_legs} source is missing")
    with Image.open(path) as original:
        original.load()
        if original.format != "PNG" or min(original.size) < 600:
            raise ValueError("Owner original COMBO source invalid")
        source = original.convert("RGBA").resize((W,H),Image.Resampling.LANCZOS)
    # Keep readable original row height even at 10, 11 and 12 legs.
    if n == source_legs:
        return source.copy(), 0
    top, end, footer_start = 304, 1097, 1108
    shift = round((end - top) * (n - source_legs) / source_legs)
    canvas = Image.new("RGBA", (W, H + shift), "#04111D")
    canvas.paste(source.crop((0, 0, W, 280)), (0, 0))
    if shift < 0:
        canvas.paste(source.crop((0, 280, W, footer_start + shift)), (0, 280))
    else:
        canvas.paste(source.crop((0, 280, W, footer_start)), (0, 280))
        # Repeat authentic bottom-row texture; dynamic player rows replace
        # sample contents and the genuine footer moves down unchanged.
        row_top, row_height = 1020, 88
        for offset in range(0, shift, row_height):
            height = min(row_height, shift - offset)
            canvas.paste(source.crop((0, row_top, W, row_top + height)),
                         (0, footer_start + offset))
    canvas.paste(source.crop((0, footer_start, W, H)),
                 (0, footer_start + shift))
    return canvas, shift


def _original_tip_count(im, n, source_legs):
    """Set the true tip count inside the owner's original neon number ribbon.

    The unchanged owner source already says 7 or 9 TIPPS. All derived counts
    must replace those baked digits, without painting over the outer cyan
    outline, metallic COMBO header, crown or football artwork.
    """
    if n == source_legs:
        return
    # Reconstruct only the dark central background beneath the baked number
    # from the original midnight-blue ribbon; keep its neon border untouched.
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    paint = ImageDraw.Draw(overlay)
    for y in range(207, 269):
        shade = abs(y - 238) / 31
        paint.line((360, y, 769, y),
                   fill=(2, int(8 + 6*shade), int(20 + 9*shade), 255),
                   width=1)
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((361, 207, 768, 269),
                                           radius=20, fill=255)
    im.paste(overlay, (0, 0), mask.filter(ImageFilter.GaussianBlur(4)))
    draw = ImageDraw.Draw(im)
    path = "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-BoldOblique.ttf"
    try:
        font = ImageFont.truetype(path, 56)
    except OSError:
        font = _font(56)
    draw.text((560, 239), f"{n} TIPPS", font=font, anchor="mm",
              fill="#F5F8FF", stroke_width=2, stroke_fill="#101625")


def render_original_combo(legs,*,combined_odds,probability,ev,confidence,
                          stake,combined_odds_observed,combined_quote_id,
                          bookmaker,crest_provider,status="OFFEN"):

    # The uploaded original contains baked example details. Until a fully
    # cleaned and visually approved master exists, no screenshot repaint may
    # reach Telegram, even through a direct renderer call.
    legs=list(legs)
    n=len(legs)
    if not 3 <= n <= 10:
        raise ValueError("COMBO on the master background requires 3–10 legs")
    verified = (combined_odds_observed is True and
                bool(str(combined_quote_id or "").strip()) and
                bool(str(bookmaker or "").strip()))
    # Without a confirmed ticket price, calculate from the observed legs below.
    quote = (_num(combined_odds, "combined bookmaker quote", 1.01, 100000.0)
             if verified else None)
    # A multi-game model may supply per-leg probabilities instead of a
    # manually supplied joint percentage. For same-game Builders we require
    # genuine joint/conditional evidence, never an independence assumption.
    prob = None
    if probability is not None:
        prob = _num(probability, "model probability", 0.0, 100.0)
    # An observed bookmaker ticket does not imply an observed model EV.
    # Keep the real quote visible while marking unavailable EV explicitly.
    ev_num=(_num(ev,"expected value",-100.0,100000.0)
            if verified and ev not in (None, "") else None)
    wager=_num(stake,"stake",0.001,5.0)
    if not callable(crest_provider):
        raise ValueError("Verified crest provider missing")
    badges={}
    checked=[]
    for i,leg in enumerate(legs,1):
        if not isinstance(leg,dict):
            raise ValueError("Invalid COMBO leg structure")
        home=str(leg.get("home") or "").strip()
        away=str(leg.get("away") or "").strip()
        market=str(leg.get("market") or "").strip()
        if not (home and away and home.casefold()!=away.casefold() and market):
            raise ValueError(f"Leg {i} missing exact fixture/market")
        price=_num(leg.get("odds"),f"Einzelquote Leg {i}",1.01,10000)
        for team in (home,away):
            if team not in badges:
                badges[team]=_photo_crest(crest_provider(team))
        checked.append((home,away,market,price))
    from premium_joint_formula import estimate_combo
    formula_legs = [
        {"game": f"{home} vs {away}", "odds": price,
         "model_probability": legs[i].get("model_probability",
                                        legs[i].get("probability")),
         "odds_observed": legs[i].get("odds_observed") is True}
        for i, (home, away, market, price) in enumerate(checked)
    ]
    formula = estimate_combo(
        formula_legs,
        conditional_probabilities=(
            legs[0].get("conditional_probabilities") if legs else None),
        joint_observations=(
            legs[0].get("joint_observations") if legs else None),
        observed_ticket=(
            dict(combined_odds_observed=True,
                 combined_quote_id=combined_quote_id, odds=quote)
            if verified else None),
    )
    if quote is None:
        quote = _num(formula["indicative_leg_product"],
                     "calculated combination quote", 1.01, 100000.0)
    if prob is None:
        joint = formula["joint_probability"]
        if joint is None:
            raise ValueError("Model probability missing: no valid joint or independent formula data")
        prob = _num(100 * joint, "joint model probability", 0.0, 100.0)
    import netrattler_master_cards as M
    state=str(status or "OFFEN").strip().upper()
    if state not in ("OFFEN","GEWONNEN","VERLOREN","VOID","PUSH"):
        raise ValueError("Unverified COMBO settlement state")
    try:
        conf=int(float(str(confidence).strip()))
        conf=conf if 1<=conf<=5 else None
    except (TypeError,ValueError):
        conf=None
    rows=[dict(match=f"{h} vs {a_}",market=m,odds=pr,
               home_img=badges[h],away_img=badges[a_])
          for (h,a_,m,pr) in checked]
    return M.render_combo(rows,"combo",state,total=quote,
                          total_label="GESAMTQUOTE" if verified else "BERECHNET",
                          prob=prob,conf=conf)
