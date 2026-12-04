"""Render only on the exact owner-selected, data-free stadium PNG.

No screenshot patches, replacement master, external calls or Telegram access.
The file must be uploaded verbatim to the pinned repository path.
"""
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
import math
import re

from PIL import Image, ImageDraw, ImageFont, ImageChops

MASTER = Path(__file__).resolve().parent / "assets/premium_master/netrattler_master_background_20261127.png"
DIGEST = "b240ae8aafd192a2ee4bd39c30add32e6bcccd7aa2110ea9bfb7e42d488cae3b"
DIMENSIONS = (1122, 1402)
VERSION = "compact-stadium-20261204"
LEGACY_VERSION = "master-background-20261127"
REGULAR = frozenset({"btts", "over25", "btts_ht", "over15_ht", "1x2", "var"})
TITLES = {"btts":"BTTS", "over25":"OVER 2.5", "btts_ht":"BTTS · 1. HALBZEIT",
          "over15_ht":"OVER 1.5 · 1. HALBZEIT", "1x2":"1X2", "var":"VAR"}
GOLD = (255,218,104)
WHITE = (250,251,255)
CYAN = (58,211,247)

def load_master(path=None):
    path = MASTER if path is None else Path(path)
    if not path.is_file():
        raise ValueError("owner_stadium_master_missing: " + MASTER.name)
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("owner_stadium_master_sha256_mismatch")
    with Image.open(BytesIO(raw)) as source:
        if source.format != "PNG" or source.size != DIMENSIONS:
            raise ValueError("owner_stadium_master_dimensions_mismatch")
        return source.convert("RGB")

def master_ready():
    try:
        load_master()
        return True
    except (ValueError,OSError):
        return False

def font(size):
    for name in ("DejaVuSansCondensed-Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    raise ValueError("Required scalable stadium card font missing")

def _label(draw, xy, value, width, size, color=WHITE):
    value = str(value or "").strip()
    if not value:
        return
    if "\n" in value or len(value)>140:
        raise ValueError("Invalid one-line source label")
    for n in range(size, 21, -1):
        f=font(n)
        if draw.textlength(value,font=f)+4<=width:
            draw.text(xy,value,font=f,anchor="mm",fill=color,stroke_width=3,stroke_fill=(3,13,26))
            return
    raise ValueError("Verified label does not fit original stadium slot")

def _crest(canvas, crest, center):
    # Upstream adapter has already verified authentic transparent crest bytes.
    rgba = crest.convert("RGBA")
    if rgba.getchannel("A").getextrema()[0] == 255:
        raise ValueError("Opaque crest forbidden")
    scale = min(220 / rgba.width, 220 / rgba.height)
    if scale > 4:
        raise ValueError("Crest too small for original stadium")
    rgba = rgba.resize((round(rgba.width*scale),round(rgba.height*scale)), Image.Resampling.LANCZOS)
    canvas.paste(rgba,(center[0]-rgba.width//2,center[1]-rgba.height//2),rgba)

def _verified_time(tip):
    raw = str(tip.get("commence_time") or tip.get("kickoff_utc") or "").strip()
    if not raw:
        return ""
    try:
        stamp=datetime.fromisoformat(raw.replace("Z","+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return ""
        return stamp.astimezone(ZoneInfo("Europe/Zurich")).strftime("%d.%m.%Y · %H:%M Uhr")
    except (ValueError,TypeError,OverflowError):
        return ""


def _verified_h2h(tip):
    """Display-only: never turn model inputs into purported match evidence."""
    if tip.get("h2h_source") not in {"verified_history", "api_football"}:
        return None
    n = tip.get("h2h_matches")
    raw_btts = tip.get("h2h_btts")
    if type(n) is not int or n < 1 or not isinstance(raw_btts, str):
        return None
    btts = re.fullmatch(r"(\d+)/(\d+)", raw_btts)
    if not btts or int(btts[2]) != n or int(btts[1]) > n:
        return None
    try:
        average = float(tip.get("h2h_avg_goals"))
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 <= average <= 50:
        return None
    recent = []
    cutoff = _verified_time(tip)[:10]
    try:
        cutoff = datetime.strptime(cutoff, "%d.%m.%Y").date() if cutoff else None
    except ValueError:
        cutoff = None
    for item in (tip.get("h2h_recent") or [])[:3] if isinstance(tip.get("h2h_recent"), list) else []:
        if not isinstance(item, dict):
            continue
        try:
            played = date.fromisoformat(item.get("date", ""))
        except (TypeError, ValueError):
            continue
        hg, ag = item.get("home_goals"), item.get("away_goals")
        if cutoff is None or played >= cutoff or any(type(g) is not int or not 0 <= g <= 50 for g in (hg, ag)):
            continue
        recent.append((played.strftime("%d.%m.%y"), f"{hg}:{ag}"))
    return {"count": n, "btts": raw_btts, "goals": f"{average:.1f}", "recent": recent}


def render_regular(market, selection, tip, home, away, first, second, price, result=None):
    """Regular single-market card on the pinned master background."""
    if market not in REGULAR:
        raise ValueError("No master layout for this category")
    price = float(price)
    if not math.isfinite(price) or not 1 < price < 100:
        raise ValueError("Invalid observed single price")
    load_master()  # pinned digest check
    from netrattler_compact_cards import regular
    prob = tip.get("probability")
    if prob is not None and prob != "":
        from netrattler_btts_owner_original import _percent
        prob = float(_percent(prob, strict=True).rstrip("%").replace(",", "."))
    else:
        prob = None
    marks = (result or {}).get("marks") or {}
    state = {"win": "GEWONNEN", "won": "GEWONNEN", "loss": "VERLOREN", "lost": "VERLOREN",
             "void": "VOID", "push": "PUSH"}.get(str(marks.get("0") or "").lower(), "OFFEN")
    kick = _verified_time(tip).replace(" Uhr", "")
    final_score = None
    if market == "1x2":
        ft = re.fullmatch(r"(\d{1,2})\s*[-:–]\s*(\d{1,2})", str((result or {}).get("ft") or "").strip())
        if ft and state in {"GEWONNEN", "VERLOREN"}:
            final_score = f"{int(ft[1])}:{int(ft[2])}"
        selection = {"1": "1 · HEIMSIEG", "X": "X · UNENTSCHIEDEN", "2": "2 · AUSWÄRTSSIEG"}.get(str(selection).strip().upper(), selection)
    spec = dict(title=TITLES[market], tip=selection, odds=price, prob=prob, optional_prob=True,
                league=str(tip.get("league") or "").strip() or None,
                kickoff=kick or None, result=state, final_score=final_score, stats=[],
                h2h=_verified_h2h(tip) if market in {"1x2","over25"} else None,
                form=tuple(tip.get("verified_card_form") or ()) if market in {"1x2","over25"} else (),
                crest_contrast=market == "1x2",
                footer_text="@prophunter" if market == "1x2" else "NETRATTLER AI")
    if result and tip.get("card_template_version")==LEGACY_VERSION:
        from netrattler_master_cards import render_match
        if market!="1x2":
            spec.update(h2h=None,crest_contrast=False)
        return render_match(spec,home,away,first,second)
    return regular(market, spec, home, away, first, second)
