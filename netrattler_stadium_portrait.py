"""Render only on the exact owner-selected, data-free stadium PNG.

No screenshot patches, replacement master, external calls or Telegram access.
The file must be uploaded verbatim to the pinned repository path.
"""
from datetime import date, datetime
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
import math

from PIL import Image, ImageDraw, ImageFont, ImageChops

MASTER = Path(__file__).resolve().parent / "assets/premium_master/netrattler_master_background_20261127.png"
DIGEST = "b240ae8aafd192a2ee4bd39c30add32e6bcccd7aa2110ea9bfb7e42d488cae3b"
DIMENSIONS = (1122, 1402)
VERSION = "master-background-20261127"
PREVIOUS_COMPACT = {"1x2": "compact-1x2-20261205", "btts": "compact-btts-20261206"}
STAMPED_1X2 = "compact-1x2-20261207"
ONE_X_TWO_VERSION = "compact-1x2-20261209-form"
BTTS_VERSION = "compact-btts-20261220-tight"
TIGHT_CARD_VERSIONS = {"btts": BTTS_VERSION, "over25": "compact-over25-20261220-tight"}
TIGHT_DIMENSIONS = (1122, 1122)
PREVIOUS_TALL = {"btts": "compact-btts-20261207", "over25": "compact-over25-20261206"}
COMPACT_EXTRA = {"over25": "compact-over25-20261206", "btts_ht": "compact-btts-ht-20261206",
                 "over15_ht": "compact-over15-ht-20261206", "var": "compact-var-20261206"}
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

def _verified_regular_time(tip):
    """Read the same zoned kickoff fields as strict original-card transport."""
    stamps = [tip.get(key) for key in ("commence_time", "kickoff_utc", "_kickoff",
              "kickoff", "starts", "time_utc", "time")
              if _verified_time({"commence_time": tip.get(key)})]
    parsed = {datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
              for value in stamps}
    return (_verified_time({"commence_time": stamps[0]}) if len(parsed) == 1 else "")


def _observed_bookmaker(tip, price):
    from netrattler_premium_live_bridge import _book_price
    try:
        checked_price, bookmaker = _book_price(tip)
    except ValueError:
        return None
    return bookmaker if checked_price == price else None


def _h2h_rows(tip, kickoff, home, away):
    """Only trusted, confirmed prior score rows; no inferred model aggregates."""
    if tip.get("h2h_source") not in {"verified_history", "api_football"} or not kickoff:
        return []
    from netrattler_crest_identity import same_club
    order = tip.get("h2h_evidence_order")
    if not isinstance(order, (list, tuple)) or len(order) != 2:
        return []
    if not same_club(order[0], home) or not same_club(order[1], away):
        return []
    matches = tip.get("h2h_recent")
    if not isinstance(matches, list):
        return []
    cutoff = datetime.strptime(kickoff[:10], "%d.%m.%Y").date()
    grouped = {}
    for item in matches[:10]:
        if not isinstance(item, dict):
            continue
        try:
            day = date.fromisoformat(item.get("date", ""))
        except (TypeError, ValueError):
            continue
        h, a = item.get("home_goals"), item.get("away_goals")
        if day >= cutoff or any(type(g) is not int or not 0 <= g <= 50 for g in (h, a)):
            continue
        grouped.setdefault(day, set()).add((h, a))
    rows = []
    for day, scores in sorted(grouped.items(), reverse=True):
        if len(scores) == 1:
            h, a = next(iter(scores))
            rows.append((day.strftime("%d.%m.%Y"), f"{h}:{a}"))
    return rows[:3]


def _base_regular_version(market):
    return {"1x2": ONE_X_TWO_VERSION, **COMPACT_EXTRA, **TIGHT_CARD_VERSIONS}.get(market, VERSION)


def regular_card_version(market):
    base=_base_regular_version(market)
    return base + "-bright-20261224" if market in REGULAR else base

def can_edit_regular_layout(market, version):
    return market in REGULAR and (
        version in (regular_card_version(market), _base_regular_version(market)) or
        version == VERSION or
        (market in PREVIOUS_TALL and version == PREVIOUS_TALL[market]) or
        (market == "1x2" and version == STAMPED_1X2) or
        (market in PREVIOUS_COMPACT and version == PREVIOUS_COMPACT[market])
    )


def render_regular(market, selection, tip, home, away, first, second, price, result=None):
    """Regular single-market card on the pinned master background."""
    if market not in REGULAR:
        raise ValueError("No master layout for this category")
    price = float(price)
    if not math.isfinite(price) or not 1 < price < 100:
        raise ValueError("Invalid observed single price")
    load_master()  # pinned digest check
    import netrattler_master_cards as M
    prob = tip.get("probability")
    if prob is not None and prob != "":
        from netrattler_btts_owner_original import _percent
        prob = float(_percent(prob, strict=True).rstrip("%").replace(",", "."))
    else:
        prob = None
    marks = (result or {}).get("marks") or {}
    state = {"win": "GEWONNEN", "won": "GEWONNEN", "loss": "VERLOREN", "lost": "VERLOREN",
             "void": "VOID", "push": "PUSH"}.get(str(marks.get("0") or "").lower(), "OFFEN")
    stored_version=tip.get("card_template_version")
    if stored_version is not None and not can_edit_regular_layout(market,stored_version):
        raise ValueError("Unknown regular card layout")
    bright = stored_version == regular_card_version(market) or (stored_version is None and result is None)
    historical_version=(_base_regular_version(market) if bright else stored_version) if result is not None else None
    previous_compact = market in PREVIOUS_COMPACT and historical_version == PREVIOUS_COMPACT[market]
    historical = historical_version == VERSION
    compact_body = (market in TIGHT_CARD_VERSIONS and
                    (result is None or historical_version == TIGHT_CARD_VERSIONS[market]))
    kickoff_reader = _verified_time if historical or previous_compact else _verified_regular_time
    kick = kickoff_reader(tip).replace(" Uhr", "")
    spec = dict(title=TITLES[market], tip=selection, odds=price, prob=prob, optional_prob=True,
                league=str(tip.get("league") or "").strip() or None,
                kickoff=kick or None, result=state, stats=[], compact_body=compact_body,
                regular_presentation=(market in {"btts", "over25", "btts_ht", "over15_ht"}))
    if bright:
        spec["bright_stadium"]=True
    if market == "btts" and not (result is not None and tip.get("card_template_version") == VERSION):
        from netrattler_one_x_two_card import render_btts
        spec["bookmaker"] = _observed_bookmaker(tip, price)
        spec["tip"] = {"YES": "JA · BEIDE TREFFEN", "NO": "NEIN · NICHT BEIDE TREFFEN",
                       "BTTS YES": "JA · BEIDE TREFFEN", "BTTS NO": "NEIN · NICHT BEIDE TREFFEN"
                      }.get(str(selection).strip().upper(), selection)
        ft = re.fullmatch(r"(\d{1,2})\s*[-:–]\s*(\d{1,2})", str((result or {}).get("ft") or "").strip())
        if ft and state in {"GEWONNEN", "VERLOREN"}:
            spec["final_score"] = f"{int(ft[1])}:{int(ft[2])}"
        return render_btts(spec, home, away, first, second)
    if market == "1x2" and not (result is not None and tip.get("card_template_version") == VERSION):
        from netrattler_one_x_two_card import render
        if result is None or historical_version == ONE_X_TWO_VERSION:
            from netrattler_card_team_form import HOME_FORM, AWAY_FORM
            spec["team_form"] = (tip.get(HOME_FORM), tip.get(AWAY_FORM))
        spec["tip"] = {"1": "1 · HEIMSIEG", "X": "X · UNENTSCHIEDEN", "2": "2 · AUSWÄRTSSIEG",
                       "1X": "1X · HEIMSIEG ODER REMIS", "X2": "X2 · REMIS ODER AUSWÄRTSSIEG",
                       "12": "12 · HEIM- ODER AUSWÄRTSSIEG"}.get(selection, selection)
        if not previous_compact:
            spec["bookmaker"] = _observed_bookmaker(tip, price)
        from netrattler_reviewed_h2h import unavailable, visible
        reviewed = visible(tip, home, away)
        if reviewed is None:
            spec["h2h"] = _h2h_rows(tip, kick, home, away)
            if not spec["h2h"] and unavailable(tip, home, away):
                spec["h2h_title"] = "H2H · DATENLAGE"
                spec["h2h"] = [("KEINE VERIFIZIERTEN ERGEBNISSE", "NICHT BELEGT")]
        else:
            spec["h2h_title"], spec["h2h"] = reviewed
        ft = re.fullmatch(r"(\d{1,2})\s*[-:–]\s*(\d{1,2})", str((result or {}).get("ft") or "").strip())
        if ft and state in {"GEWONNEN", "VERLOREN"}:
            spec["final_score"] = f"{int(ft[1])}:{int(ft[2])}"
        return render(spec, home, away, first, second)
    if market in COMPACT_EXTRA and not (result is not None and tip.get("card_template_version") == VERSION):
        from netrattler_one_x_two_card import render_regular_market
        spec["bookmaker"] = _observed_bookmaker(tip, price)
        score_key = {"over25": "ft", "btts_ht": "ht", "over15_ht": "ht"}.get(market)
        score = re.fullmatch(r"(\d{1,2})\s*[-:–]\s*(\d{1,2})", str((result or {}).get(score_key) or "").strip())
        if score_key and score and state in {"GEWONNEN", "VERLOREN"}:
            prefix = "HZ " if score_key == "ht" else ""
            spec["final_score"] = f"{prefix}{int(score[1])}:{int(score[2])}"
        return render_regular_market(market, spec, home, away, first, second)
    return M.render_match(spec, home, away, first, second)
