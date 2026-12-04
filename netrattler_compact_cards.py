"""Compact, data-only NETRATTLER artwork. No providers, forecasts or transport."""
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from math import isfinite
from zoneinfo import ZoneInfo
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 1122, 1402
HEADER = 248
CYAN, BLUE, GOLD = "#65DDFF", "#268CEC", "#FFCD63"
WHITE, MUTED, LINE = "#F4F9FF", "#AEC8DF", "#294F6D"
GREEN, RED = "#7DE8AE", "#FF909D"
REGULAR_TITLES = {"btts":"BTTS · BEIDE TREFFEN", "over25":"OVER 2.5 · TORE",
                  "btts_ht":"BTTS · 1. HALBZEIT", "over15_ht":"OVER 1.5 · 1. HALBZEIT",
                  "1x2":"1X2 · SPIELAUSGANG", "var":"VAR · EINGRIFF"}
CANDIDATE_TITLES = {"goal":"GOAL HUNTER", "corner":"CORNER SNIPER", "builder":"PROP BUILDER",
                    "combo":"COMBO", "cross_mix":"CROSS / MIX", "player_props":"PLAYER PROPS",
                    "fouls_cards":"FOULS · TACKLES · KARTEN", "late_goals":"LATE GOALS",
                    "live_halftime":"LIVE HALBZEIT", "last_minute_goal":"LAST MINUTE GOAL"}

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

def _start(title, subtitle=""):
    from netrattler_stadium_portrait import load_master
    original = load_master().convert("RGBA")
    im = original.copy()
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


def _finish(im, original, result="OFFEN"):
    _box(im,(58,1212,1064,1284),BLUE,16)
    _text(im,(89,1248),"AUSWERTUNG",24,CYAN,anchor="lm",slant=True)
    result=result or "OFFEN"
    c=GREEN if result.startswith("GEWONNEN") else RED if result.startswith("VERLOREN") else WHITE
    _text(im,(1034,1248),result,29,c,anchor="rm",width=681)
    _telegram_brand(im)
    im.paste(original.crop((0,0,W,HEADER)),(0,0))
    return png(im)

def png(im):
    stream=BytesIO()
    im.convert("RGB").save(stream,"PNG",optimize=True)
    return stream.getvalue()

def _pair(im, home, away, first, second, *, y=440, x=(250,872), size=146, score=None, clock="", contrast=False):
    for name, art, px in ((home,first,x[0]),(away,second,x[1])):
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

def regular(market, spec, home, away, first, second):
    im, original=_start(REGULAR_TITLES[market],spec.get("league") or "")
    _pair(im,home,away,first,second,clock=spec.get("kickoff") or "",
          contrast=spec.get("crest_contrast") is True)
    _pick(im,552,spec["tip"],spec["odds"])
    evidence=[]
    history=spec.get("h2h") or {}
    for date,score in (history.get("recent") or ())[:3]:
        evidence.append((date,f"{score}"))
    form=spec.get("form") or ()
    for club, sequence in zip((home,away),form):
        if isinstance(sequence,str) and re.fullmatch(r"[WDL]{3,5}",sequence):
            evidence.append((f"Form · {club}", " · ".join({"W":"S","D":"U","L":"N"}[x] for x in sequence)))
    prob=spec.get("prob")
    if prob is not None:
        evidence.append(("Modell · Wahrscheinlichkeit",f"{prob:.0f} %"))
    title="H2H · HEIM : GAST / FORM" if history.get("recent") else "VERIFIZIERTER KONTEXT / MODELL"
    _rows(im,710,title,evidence)
    result=spec.get("result") or "OFFEN"
    if spec.get("final_score"):
        result=f"{result} · {spec['final_score']}"
    return _finish(im,original,result)

def _when(value):
    if not value:
        return ""
    t=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if t.utcoffset() is None:
        raise ValueError("Invalid observed kickoff time")
    return t.astimezone(ZoneInfo("Europe/Zurich")).strftime("%d.%m. · %H:%M")

def _observed_stats(record, now, category):
    from netrattler_clean_card_renderer import LABELS, _stamp
    names = {"goal":("Torprognose / xG","Form L10 / L15","Teamstärke"),
             "corner":("Ecken L10 / L15","Schüsse / Ecken","Ecken Over / Under")}.get(category,LABELS.get(category,()))
    stats=record.get("stats") or {}
    if not isinstance(stats,dict):
        raise ValueError("Verified stats mapping required")
    rows=[]
    for i,label in enumerate(names,1):
        # The fixture receipt supplies the only score; stat feeds can lag it.
        if category=="live_halftime" and label=="SPIELSTAND":
            continue
        stat=stats.get(f"stat_{i}")
        if (isinstance(stat,dict) and stat.get("source") and stat.get("observed_at")
            and str(stat.get("event_id") or "")==str(record["fixture_id"])
            and _stamp(stat["observed_at"])<=now and stat.get("value") is not None
            and str(stat["value"]).strip()):
            rows.append((label,stat["value"]))
    return rows

def _multi(family, record, rows, total, states, result):
    if not 2<=len(rows)<=10:
        raise ValueError("Compact multi-leg renderer supports 2–10 original selections")
    im,original=_start(CANDIDATE_TITLES[family],f"{len(rows)} AUSWAHLEN · " + ("EIN SPIEL" if family=="builder" else "MEHRERE SPIELE"))
    row_h=min(130,650//len(rows))
    for j,row in enumerate(rows):
        y=372+j*row_h
        mid=y+(row_h-6)//2
        _box(im,(58,y,1064,y+row_h-7),BLUE,14)
        _text(im,(88,mid),j+1,19,CYAN)
        player=row.get("player_name")
        if player:
            _place(im,row["player_photo"],139,mid,(44,min(56,row_h-15)),player=True)
        _place(im,row["home_crest"],202,mid,(47,min(47,row_h-17)))
        _place(im,row["away_crest"],264,mid,(47,min(47,row_h-17)))
        match=f"{row['home']} – {row['away']}"
        _text(im,(315,mid-11),f"{player} · {match}" if player else match,23,WHITE,anchor="lm",width=530)
        _text(im,(315,mid+14),row["selection"],20,MUTED,anchor="lm",width=530)
        _text(im,(1024,mid-7 if states else mid),_price(row["bookmaker_odds"]),26,WHITE,anchor="rm",width=115)
        if states:
            from netrattler_candidate_settlement import LABELS,COLORS
            _text(im,(1024,mid+15),LABELS[states[j]],13,COLORS[states[j]],anchor="rm",width=145)
    _pick(im,1050," · ".join((str(len(rows))+" Legs", "Einzelquoten ×")),total,quote_label="BERECHNET")
    return _finish(im,original,result)

def candidate(family, record, now, settlement=None, *, ticket=None):
    from netrattler_candidate_settlement import footer, grades
    result=footer(record,settlement,production=True).split(": ",1)[-1]
    if ticket is not None:
        rows,total=ticket
        return _multi(family,record,rows,total,grades(record,settlement),result)
    im,original=_start(CANDIDATE_TITLES[family],record.get("league") or "")
    home,away=record["home"],record["away"]
    first,second=record["home_crest"],record["away_crest"]
    stats=_observed_stats(record,now,family)
    player=record.get("player_name")
    if player:
        _place(im,record["player_photo"],273,567,(383,397),player=True)
        _box(im,(59,773,485,855),BLUE,16)
        _text(im,(272,813),player,36,WHITE,width=386,slant=True)
        _box(im,(504,375,1064,607),BLUE)
        for club,logo,px in ((home,first,645),(away,second,922)):
            _place(im,logo,px,472,(122,122))
            _text(im,(px,565),club,22,WHITE,width=235)
        _text(im,(782,467),"VS",30,CYAN)
        _text(im,(783,590),_when(record["kickoff"]),15,MUTED)
        if stats:
            _box(im,(504,629,1064,855),BLUE)
            _text(im,(533,660),"VERIFIZIERTE STATISTIK",20,CYAN,anchor="lm",slant=True)
            for i,(label,value) in enumerate(stats[:3]):
                y=707+i*53
                _line(im,(532,y-19,1035,y-19))
                _text(im,(533,y+1),label,20,MUTED,anchor="lm",width=265)
                _text(im,(1034,y+1),value,22,WHITE,anchor="rm",width=223)
        _pick(im,879,record["selection"],record["bookmaker_odds"])
    else:
        live=family in {"late_goals","live_halftime"}
        clock=(f"LIVE · {record['match_minute']}′" if live else _when(record["kickoff"]))
        _pair(im,home,away,first,second,score=record.get("current_score") if live else None,clock=clock)
        _pick(im,570,record["selection"],record["bookmaker_odds"])
        _rows(im,739,"LIVE-DATEN" if live else "VERIFIZIERTE STATISTIK",stats)
    return _finish(im,original,result)

def last_minute(fields, first, second):
    im,original=_start(CANDIDATE_TITLES["last_minute_goal"],fields["league"])
    score=f"{fields['hg']}:{fields['ag']}"
    _pair(im,fields["home"],fields["away"],first,second,score=score,clock=f"LIVE · {fields['minute']}′")
    _pick(im,570,"Noch ein Tor",label="LIVE-AUSWAHL")
    stats=[]
    if fields.get("xg_home") is not None and fields.get("xg_away") is not None:
        stats.append(("xG · Heim / Gast",f"{fields['xg_home']} / {fields['xg_away']}"))
    labels={"shots":"Schüsse","sot":"Schüsse aufs Tor","corners":"Ecken","possession":"Ballbesitz","attacks":"Angriffe"}
    for key,pair in (fields.get("stats") or {}).items():
        if key in labels:
            stats.append((labels[key],f"{pair[0]} / {pair[1]}"))
    if fields.get("over_probability") is not None:
        stats.append(("Modell · weiteres Tor",f"{float(fields['over_probability']):.0f} %"))
    _rows(im,739,"LIVE-DATEN · HEIM / GAST",stats)
    state=str(fields.get("status") or "offen").upper()
    if fields.get("final_score") is not None:
        final = fields["final_score"]
        final = ":".join(map(str,final)) if isinstance(final,(tuple,list)) else str(final)
        state=f"{state} · {final}"
    return _finish(im,original,state)
