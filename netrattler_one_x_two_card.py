"""Compact, data-only NETRATTLER artwork. No providers, forecasts or transport."""
from functools import lru_cache
from io import BytesIO
from math import isfinite

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 1122, 1402
HEADER = 248
CYAN, BLUE, GOLD = "#65DDFF", "#268CEC", "#FFCD63"
WHITE, MUTED, LINE = "#F4F9FF", "#AEC8DF", "#294F6D"
GREEN, RED = "#7DE8AE", "#FF909D"
@lru_cache(maxsize=180)
def _font(n, heavy=True, slant=False):
    style = ("BoldOblique" if slant else "Bold") if heavy else ""
    return ImageFont.truetype("DejaVuSans" + ("-" + style if style else "") + ".ttf", n)

def _text(im, xy, value, n=25, color=WHITE, *, anchor="mm", width=930, heavy=True, slant=False):
    value = " ".join(str(value).split())
    if not value:
        return
    d = ImageDraw.Draw(im)
    while n > 13 and d.textlength(value, font=_font(n, heavy, slant)) > width:
        n -= 1
    if d.textlength(value, font=_font(n, heavy, slant)) > width:
        raise ValueError("Verified text exceeds compact card slot")
    d.text(xy, value, anchor=anchor, font=_font(n, heavy, slant),
           fill=color, stroke_width=1, stroke_fill="#06101C")

def _box(im, b, edge=CYAN, radius=18):
    layer = Image.new("RGBA", im.size)
    rgb = tuple(bytes.fromhex(edge[1:]))
    ImageDraw.Draw(layer).rounded_rectangle(b, radius, outline=(*rgb,152), width=5)
    im.alpha_composite(layer.filter(ImageFilter.GaussianBlur(5)))
    layer = Image.new("RGBA", im.size)
    ImageDraw.Draw(layer).rounded_rectangle(b, radius, fill=(5,17,34,238),
                                          outline=(*rgb,242), width=2)
    im.alpha_composite(layer)

def _line(im, xy, color=LINE):
    ImageDraw.Draw(im).line(xy, fill=color, width=2)

def _start(title, subtitle="", *, bright=False):
    from netrattler_stadium_portrait import load_master
    if bright:
        from netrattler_bright_background import load_bright_master
        original=load_bright_master()
    else:
        original=load_master().convert("RGBA")
    im=original.copy()
    if not bright:
        # Less opacity at the stadium horizon, no modification to crown/header.
        alpha = Image.new("L", (1,H))
        alpha.putdata([0 if y < 255 else min(176, (y-255)//5) for y in range(H)])
        layer = Image.new("RGBA", (W,H), (4,13,28,0))
        layer.putalpha(alpha.resize((W,H)))
        im.alpha_composite(layer)
    _line(im, (54,294,210,294), CYAN)
    _line(im, (912,294,1068,294), CYAN)
    _text(im,(561,294),title,37,CYAN,width=685,slant=True)
    _text(im,(561,337),subtitle,19,MUTED,width=960)
    return im, original

def _asset(value, limit, *, player=False, contrast=False):
    if isinstance(value, Image.Image):
        a = value.convert("RGBA")
    elif isinstance(value, (bytes,bytearray)):
        with Image.open(BytesIO(value)) as source:
            a = source.convert("RGBA")
    else:
        raise ValueError("Verified transparent artwork required")
    alpha = a.getchannel("A")
    bounds = alpha.point(lambda n: 255 if n>=24 else 0).getbbox()
    minimum = 45 if player else 24
    if alpha.getextrema()[0]>=250 or not bounds:
        raise ValueError("Opaque rectangular tile or blank artwork prohibited")
    a = a.crop(bounds)
    if min(a.size)<minimum:
        raise ValueError("Original visible artwork too small")
    scale=min(limit[0]/a.width,limit[1]/a.height)
    if scale>4:
        raise ValueError("Original artwork requires too much enlargement")
    a=a.resize((round(a.width*scale),round(a.height*scale)),Image.Resampling.LANCZOS)
    if player and a.height>100:
        ramp=Image.new("L",(1,a.height))
        ramp.putdata([min(255,round(255*(a.height-1-y)/21)) for y in range(a.height)])
        a.putalpha(ImageChops.multiply(a.getchannel("A"),ramp.resize(a.size)))
    if contrast:
        padded=Image.new("L",(a.width+8,a.height+8))
        padded.paste(a.getchannel("A"),(4,4))
        rim=ImageChops.subtract(padded.filter(ImageFilter.MaxFilter(5)),padded)
        mark=Image.new("RGBA",padded.size,(227,240,255,0))
        mark.putalpha(rim.point(lambda n:n*3//4))
        mark.alpha_composite(a,(4,4))
        a=mark
    return a

def _place(im, value, x, y, limit, **kw):
    art=_asset(value,limit,**kw)
    im.alpha_composite(art,(round(x-art.width/2),round(y-art.height/2)))

def _telegram_brand(im, y=1324):
    """Native vector plane, not an emoji or web asset; one centered CTA."""
    handle = "@prophunter"
    mark_w, mark_h, gap = 38, 34, 13
    width = ImageDraw.Draw(im).textlength(handle, font=_font(28, True, True))
    x = round((W - (mark_w + gap + width)) / 2)
    scale = 4
    icon = Image.new("RGBA", (mark_w*scale, mark_h*scale))
    draw = ImageDraw.Draw(icon)
    vector = [(1,14),(36,2),(31,31),(21,24),(16,29),(12,20)]
    fold = [(12,20),(29,8),(19,22),(16,29)]
    def points(shape):
        return [(p*scale,q*scale) for p,q in shape]
    draw.polygon(points(vector),fill=CYAN)
    draw.polygon(points(fold),fill="#0A3353")
    im.alpha_composite(icon.resize((mark_w,mark_h),Image.Resampling.LANCZOS),
                       (x,y-mark_h//2))
    _text(im,(x+mark_w+gap,y),handle,28,WHITE,slant=True,anchor="lm")


def _finish(im, original, result="OFFEN", *, compact_body=False):
    top = 952 if compact_body else 1212
    _box(im, (58, top, 1064, top+72), BLUE, 16)
    _text(im,(89,top+36),"AUSWERTUNG",24,CYAN,anchor="lm",slant=True)
    result=result or "OFFEN"
    c=GREEN if result.startswith("GEWONNEN") else RED if result.startswith("VERLOREN") else WHITE
    _text(im,(1034,top+36),result,29,c,anchor="rm",width=681)
    _telegram_brand(im, top+112)
    im.paste(original.crop((0,0,W,HEADER)),(0,0))
    if compact_body:
        from netrattler_stadium_portrait import TIGHT_DIMENSIONS
        # The original header, club art and selection stay at their native
        # size. Remove the empty pitch band, rather than stretching artwork.
        im = im.crop((0, 0, *TIGHT_DIMENSIONS))
    return png(im)

def png(im):
    stream=BytesIO()
    im.convert("RGB").save(stream,"PNG",optimize=True)
    return stream.getvalue()

NAME_ONLY_CREST = object()  # explicit internal omission marker, never a synthetic image


def _pair(im, home, away, first, second, *, y=440, x=(250,872), size=146, score=None, clock="", contrast=False):
    for name, art, px in ((home,first,x[0]),(away,second,x[1])):
        if art is not NAME_ONLY_CREST:
            _place(im,art,px,y,(size,size),contrast=contrast)
        _text(im,(px,y+size//2+24),name,27,width=335)
    _text(im,(561,y-14),score if score else "VS",59 if score else 39,WHITE,slant=True)
    if clock:
        _text(im,(561,y+43),clock,21,CYAN,width=305)

def _price(v):
    if isinstance(v,bool):
        raise ValueError("Invalid verified price")
    v=float(v)
    if not isfinite(v) or not 1 < v < 100000:
        raise ValueError("Invalid verified price")
    return f"{v:.2f}"

def _pick(im, y, choice, price=None, *, label="AUSWAHL", quote_label="QUOTE"):
    _box(im,(58,y,1064,y+139),GOLD)
    _text(im,(89,y+34),label,20,GOLD,anchor="lm",width=675)
    _text(im,(88,y+91),choice,47,WHITE,anchor="lm",width=683 if price is not None else 935,slant=True)
    if price is not None:
        _line(im,(782,y+22,782,y+117))
        _text(im,(923,y+33),quote_label,17,GOLD,width=248)
        _text(im,(923,y+90),_price(price),49,GOLD,width=240,slant=True)

def _rows(im, y, title, rows, *, bottom=1190):
    rows=[(str(k), str(v)) for k,v in rows if v is not None and str(v).strip()][:7]
    if not rows:
        return
    step=min(60,(bottom-y-68)//len(rows))
    if step<39:
        raise ValueError("Verified evidence cannot fit compact card")
    _box(im,(58,y,1064,y+65+len(rows)*step),BLUE)
    _text(im,(88,y+34),title,23,CYAN,anchor="lm",slant=True)
    for i,(tag,value) in enumerate(rows):
        line_y=y+65+i*step
        _line(im,(86,line_y,1036,line_y))
        _text(im,(89,line_y+step//2),tag,25,SOFT_OR_WHITE,anchor="lm",width=480)
        _text(im,(1035,line_y+step//2),value,28,WHITE,anchor="rm",width=461)

SOFT_OR_WHITE = MUTED

def _team_form(im, home, away, forms):
    _box(im, (58, 840, 1064, 953), BLUE)
    _text(im, (88, 863), "FORM · BIS ZU 5 BELEGTE SPIELE", 22, CYAN, anchor="lm")
    _text(im, (1035, 863), "S SIEG · U REMIS · N NIEDERLAGE", 16, MUTED, anchor="rm")
    for left, team, letters in zip((88, 591), (home, away), forms):
        _text(im, (left, 893), team, 18, MUTED, anchor="lm", width=423)
        if not isinstance(letters, str) or not 1 <= len(letters) <= 5 or set(letters) - set("SUN"):
            _text(im, (left, 926), "KEINE FORM BELEGT", 18, MUTED, anchor="lm")
            continue
        for i, letter in enumerate(letters):
            x = left + 25 + i * 53
            color = {"S": GREEN, "U": GOLD, "N": RED}[letter]
            _text(im, (x, 926), letter, 27, color)
        _text(im, (left + 285, 926), f"{len(letters)}/5", 16, MUTED, anchor="lm")


def render(spec, home, away, first, second):
    """The production 1X2 layout. The master header remains pixel-exact."""
    im, original = _start("1X2 · SPIELAUSGANG", spec.get("league") or "", bright=spec.get("bright_stadium",False))
    _pair(im, home, away, first, second, clock=spec.get("kickoff") or "", contrast=True)
    book = spec.get("bookmaker")
    _pick(im, 552, spec["tip"], spec["odds"], quote_label=f"QUOTE · {book}" if book else "QUOTE")
    evidence = []
    prob = spec.get("prob")
    if prob is not None:
        ev = (prob / 100.0 * spec["odds"] - 1.0) * 100.0
        evidence.append(("Modell · Wahrscheinlichkeit / EV", f"{prob:.0f} %   /   {ev:+.1f} %"))
    _rows(im, 710, "MODELL", evidence, bottom=855)
    has_form = "team_form" in spec
    if has_form:
        _team_form(im, home, away, spec["team_form"])
    _rows(im, 969 if has_form else 865, spec.get("h2h_title") or "VERIFIZIERTES H2H · OBIGE TEAMREIHENFOLGE",
          spec.get("h2h") or ())
    result = spec.get("result") or "OFFEN"
    if spec.get("final_score"):
        result = f"{result} · {spec['final_score']}"
    return _finish(im, original, result)


def _render_btts_layout(spec, home, away, first, second, *, title):
    """Shared geometry; market-specific title is selected only by explicit wrappers."""
    im, original = _start(title, spec.get("league") or "", bright=spec.get("bright_stadium",False))
    _pair(im, home, away, first, second, clock=spec.get("kickoff") or "", contrast=True)
    _pick(im, 552, spec["tip"], spec["odds"])
    evidence = []
    if spec.get("bookmaker"):
        evidence.append(("Buchmacher", spec["bookmaker"]))
    prob = spec.get("prob")
    if prob is not None:
        ev = (prob / 100.0 * spec["odds"] - 1.0) * 100.0
        evidence.append(("Modell · Wahrscheinlichkeit / EV", f"{prob:.0f} %   /   {ev:+.1f} %"))
    _rows(im, 735, "QUOTE UND MODELL", evidence)
    result = spec.get("result") or "OFFEN"
    if spec.get("final_score"):
        result = f"{result} · {spec['final_score']}"
    return _finish(im, original, result, compact_body=spec.get("compact_body", False))


def render_btts(spec, home, away, first, second):
    """Compact BTTS shares the same unchanged owner masthead and floating crests."""
    return _render_btts_layout(spec, home, away, first, second, title="BTTS · BEIDE TEAMS TREFFEN")


def render_correlated_btts_over25(spec, home, away, first, second):
    """Approved BTTS geometry for one independently observed correlated market."""
    return _render_btts_layout(spec, home, away, first, second, title="BTTS + OVER 2.5")


def render_regular_market(market, spec, home, away, first, second):
    """Compact regular markets, with wording keyed by the validated market."""
    title, pick = {
        "over25": ("OVER 2.5 · SPIEL", "ÜBER 2.5 TORE"),
        "btts_ht": ("BTTS · 1. HALBZEIT", "JA · BEIDE TREFFEN IN HZ 1"),
        "over15_ht": ("OVER 1.5 · 1. HALBZEIT", "ÜBER 1.5 TORE IN HZ 1"),
        "var": ("VAR · EINGRIFF", "JA · VAR-EINGRIFF"),
    }[market]
    im, original = _start(title, spec.get("league") or "", bright=spec.get("bright_stadium",False))
    _pair(im, home, away, first, second, clock=spec.get("kickoff") or "", contrast=True)
    _pick(im, 552, pick, spec["odds"])
    evidence = []
    if spec.get("bookmaker"):
        evidence.append(("Buchmacher", spec["bookmaker"]))
    prob = spec.get("prob")
    if prob is not None:
        ev = (prob / 100.0 * spec["odds"] - 1.0) * 100.0
        evidence.append(("Modell · Wahrscheinlichkeit / EV", f"{prob:.0f} %   /   {ev:+.1f} %"))
    _rows(im, 735, "QUOTE UND MODELL", evidence)
    result = spec.get("result") or "OFFEN"
    if spec.get("final_score"):
        result = f"{result} · {spec['final_score']}"
    return _finish(im, original, result, compact_body=spec.get("compact_body", False))
