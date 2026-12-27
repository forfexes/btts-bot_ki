"""Corner Sniper V4, on the exact pinned BTTS stadium background.

Display-only. No fetching, odds changes, predictions, sample data or fallback logos.
This renderer needs explicit visual release; older saved versions remain untouched.
"""
from PIL import Image, ImageDraw, ImageFilter
from zoneinfo import ZoneInfo

import netrattler_master_cards as master
from netrattler_corner_template import first, fmt, pct
from netrattler_candidate_settlement import grades, LABELS, COLORS

LAYOUT_V4 = "owner-bright-stadium-single-quote-v4"
CYAN, GOLD, WHITE, MUTED = "#49e6ff", "#ffdc45", "#f5fbff", "#d0e3f7"
NAVY = (4, 13, 26)
W, H = 1122, 1402


def _rgb(s):
    return tuple(bytes.fromhex(s.lstrip("#")))


def _poly(im, box, edge=CYAN, cut=22, *, alpha=228, shape="hex"):
    x0, y0, x1, y1 = box
    c = min(cut, (x1-x0)//4, (y1-y0)//2)
    if shape == "slant":
        points = [(x0+c,y0),(x1,y0),(x1-c,y1),(x0,y1)]
    else:
        points = [(x0+c,y0),(x1-c,y0),(x1,(y0+y1)//2),
                  (x1-c,y1),(x0+c,y1),(x0,(y0+y1)//2)]
    rgb = _rgb(edge)
    halo = Image.new("RGBA", im.size)
    hd = ImageDraw.Draw(halo)
    hd.polygon(points, outline=(*rgb, 220), width=8)
    im.alpha_composite(halo.filter(ImageFilter.GaussianBlur(9)))
    layer = Image.new("RGBA", im.size)
    d = ImageDraw.Draw(layer)
    d.polygon(points, fill=(*NAVY,alpha), outline=(*rgb,255), width=3)
    im.alpha_composite(layer)


def _round(im, box, edge=CYAN, radius=14):
    master._glow(im, box, _rgb(edge), radius, alpha=213, width=2, glow=6)


def _text(im, xy, value, width, size, color=WHITE, min_size=15):
    master._text(ImageDraw.Draw(im), xy, value, width, size, _rgb(color), min_size=min_size)


def _icon(im, kind, x, y, color=GOLD):
    d = ImageDraw.Draw(im)
    s = 29
    if kind == "bars":
        for i, h in enumerate((9,17,25)):
            d.rounded_rectangle((x+i*9,y+s-h,x+6+i*9,y+s), radius=1, fill=color)
    elif kind == "home":
        d.polygon([(x,y+12),(x+14,y),(x+28,y+12)],fill=color)
        d.rectangle((x+5,y+12,x+23,y+27),fill=color)
        d.rectangle((x+12,y+17,x+16,y+27),fill=NAVY)
    elif kind == "h2h":
        d.line((x+2,y+8,x+25,y+8),fill=color,width=4)
        d.polygon([(x+29,y+8),(x+20,y+1),(x+20,y+15)],fill=color)
        d.line((x+4,y+22,x+26,y+22),fill=color,width=4)
        d.polygon([(x,y+22),(x+9,y+15),(x+9,y+29)],fill=color)
    elif kind == "target":
        d.ellipse((x,y,x+29,y+29), outline=color, width=4)
        d.ellipse((x+7,y+7,x+22,y+22),outline=color,width=3)
        d.line((x+13,y+16,x+31,y-2),fill=color,width=4)
    elif kind == "coins":
        for j in (12,6,0):
            d.ellipse((x+3,y+j,x+27,y+j+13), fill="#a6700b",outline=color,width=2)


def _measured_values(row):
    def measured(side, family, size):
        n=first(row, f"{side}_{family}_l{size}", f"{side}_l{size}_{family}",
                f"{side}_avg_{family}_l{size}", f"{side}_{family}_l{size}_avg")
        if n is None and family == "corners" and first(row,f"corner_history_{side}_games")==size:
            n=first(row,f"{side}_avg_corners")
        return n if n is not None and n <= 30 else None
    windows = {family: {side: tuple(measured(side,family,n) for n in (10,15))
                        for side in ("home","away")}
               for family in ("corners","venue_corners")}
    n, average = first(row,"h2h_matches"),first(row,"h2h_avg_corners")
    h2h = n is not None and n > 0 and n.is_integer() and average is not None and average <= 60
    # This is data coverage, not confidence in an outcome or calibrated model probability.
    coverage=sum(all(windows[family][side][i] is not None for side in ("home","away"))
                 for family in windows for i in (0,1)) + int(h2h)
    rows=[]
    for family, label, icon in (("corners","Ecken Ø · L10 / L15","bars"),
                                 ("venue_corners","Heim / Auswärts Ø","home")):
        rows.append((label, icon, *( "   |   ".join(map(fmt,windows[family][side]))
                                      for side in ("home","away"))))
    rows.append(("H2H · Ecken","h2h",fmt(n,0)+" Spiele" if h2h else "—",
                 "Ø "+fmt(average) if h2h else "—"))
    return rows, coverage


def render_corner_v4(row, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required
    from netrattler_one_x_two_card import _telegram_brand
    from netrattler_bright_background import load_bright_master
    _fixture(row)
    _required(row, ("selection", "market", "bookmaker_odds"))
    if not any(word in str(row["market"]).upper() for word in ("ECKE", "CORNER")):
        raise ValueError("Wrong market on Corner Sniper card")
    if any(row.get(k) for k in ("synthetic","estimated","preview_only")):
        raise ValueError("Synthetic tip forbidden in versioned production renderer")
    when=_observed(row,now).astimezone(ZoneInfo("Europe/Zurich"))
    price=_price(row["bookmaker_odds"])
    states=grades(row,settlement)
    original=load_bright_master()
    canvas=original.copy()
    # Exact same immutable masthead, floodlights, grass and dimensions as BTTS.
    master._gold(canvas,(205,262,917,332),skew=35)
    _text(canvas,(561,296),"CORNER SNIPER",650,51,"#070d19")
    # Two genuine crests float above slanted team frames, never circles/photos.
    for side,x in (("home",258),("away",864)):
        field=side+"_crest"
        from netrattler_premium_live_bridge import is_names_only
        if not is_names_only(row,field):
            master._crest(canvas,row[field],(x,454),230)
        _poly(canvas,(x-188,584,x+188,642),cut=28)
        _text(canvas,(x,612),row[side],322,37,min_size=17)
    league=str(row.get("league") or "").strip()
    if league:
        _text(canvas,(561,386),league,290,25,min_size=14)
    _text(canvas,(561,425),when.strftime("%d.%m.%Y | %H:%M"),290,20,min_size=15)
    _poly(canvas,(498,471,624,539),GOLD,cut=18,alpha=218)
    _text(canvas,(561,504),"VS",108,57,GOLD)
    # Exact, labelled data windows. No fabricated totals or H2H win percentages.
    rows, coverage=_measured_values(row)
    _round(canvas,(28,664,1094,868),radius=21)
    for y,(label,icon,left,right) in zip((706,766,826),rows):
        _round(canvas,(47,y-25,395,y+25),radius=10)
        _round(canvas,(727,y-25,1075,y+25),radius=10)
        _icon(canvas,icon,59,y-14)
        _text(canvas,(239,y),left,278,30)
        _text(canvas,(901,y),right,313,30)
        _text(canvas,(561,y),label,299,24,GOLD)
    _poly(canvas,(28,896,208,993),GOLD,cut=24,shape="slant")
    _icon(canvas,"target",45,929)
    _text(canvas,(127,945),"TIPP",98,36)
    _poly(canvas,(198,896,859,993),CYAN,cut=32,shape="slant")
    _text(canvas,(529,945),row["selection"],598,48,min_size=21)
    _poly(canvas,(853,896,1094,993),GOLD,cut=24,shape="slant")
    _text(canvas,(981,923),"QUOTE",175,24)
    _text(canvas,(981,961),fmt(price,2),170,49,GOLD)
    prob, stake=pct(row.get("probability")),first(row,"stake","stake_units","units")
    for x,label,value,icon in (
            (295,"MODELL · WAHRSCHEINLICHKEIT",None if prob is None else fmt(prob)+" %","bars"),
            (827,"EINSATZ",None if stake is None else fmt(stake,2)+" u","coins")):
        if value is not None:
            _poly(canvas,(x-260,1017,x+260,1117),CYAN,cut=23,shape="slant")
            _icon(canvas,icon,x-223,1038)
            _text(canvas,(x+13,1044),label,425,23,min_size=16)
            _text(canvas,(x,1085),value,449,46,GOLD)
    _poly(canvas,(146,1137,976,1200),GOLD,cut=25,alpha=220,shape="slant")
    _text(canvas,(360,1168),f"DATENBASIS   {coverage}/5",335,29,GOLD)
    for i in range(5):
        x=570+67*i
        master._gold(canvas,(x,1150,x+58,1187),skew=13) if i<coverage else _poly(canvas,(x,1150,x+58,1187),edge="#71849b",cut=13,alpha=240,shape="slant")
    status=LABELS[states[0]] if states else "OFFEN"
    total=settlement["legs"][0].get("corners_total") if states else None
    if type(total) is int and 0 <= total <= 60:
        status=f"{total} {'Ecke' if total==1 else 'Ecken'} · {status.capitalize()}"
    _poly(canvas,(80,1223,1042,1295),GOLD,cut=28)
    _text(canvas,(318,1259),"AUSWERTUNG",310,29)
    _text(canvas,(788,1259),status,452,34,COLORS[states[0]] if states else GOLD)
    _poly(canvas,(277,1321,845,1381),CYAN,cut=20)
    _telegram_brand(canvas,y=1351)
    canvas.paste(original.crop((0,0,W,248)),(0,0))
    return master._png(canvas)

