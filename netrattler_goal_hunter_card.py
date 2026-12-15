"""Approved Goal Hunter presentation, using only verified candidate inputs."""
from math import isfinite
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from netrattler_candidate_settlement import COLORS, LABELS, grades
from netrattler_clean_card_renderer import _stamp, _text
from netrattler_master_cards import _master, _png


def goal_window(series, size):
    """One measured integer goal total per actual appearance, no gap compression."""
    if not isinstance(series, (list, tuple)) or len(series) != size:
        return None
    if any(type(x) not in (int, float) or not isfinite(x) or
           not 0 <= x <= 100 or int(x) != x for x in series):
        return None
    return sum(x > 0 for x in series), sum(series) / size


def _floating(canvas, original, center, max_w, max_h):
    asset = original.convert("RGBA")
    alpha = asset.getchannel("A")
    if alpha.getextrema()[0] != 0:
        raise ValueError("Goal Hunter requires genuine transparent artwork")
    bounds = alpha.point(lambda x: 255 if x >= 24 else 0).getbbox()
    if not bounds:
        raise ValueError("Goal Hunter asset has no visible artwork")
    asset = asset.crop(bounds)
    if min(asset.size) < 24:
        raise ValueError("Goal Hunter asset is too small")
    scale = min(max_w / asset.width, max_h / asset.height, 3.0)
    asset = asset.resize((round(asset.width * scale), round(asset.height * scale)),
                         Image.Resampling.LANCZOS)
    canvas.alpha_composite(asset, (round(center[0]-asset.width/2),
                                   round(center[1]-asset.height/2)))


def yellow_card_selection(record):
    """Only explicit verified player booking yes/over 0.5, never generic cards."""
    if record.get("category") != "yellow_cards" or type(record.get("line")) not in (int, float) or record["line"] != .5:
        return False
    player = str(record.get("player_name") or "").strip().casefold()
    market = str(record.get("market") or "").strip().casefold()
    return bool(player and market in {
        f"{player} will get yellow card - yes",
        f"{player} total yellow cards over 0.5",
    })


def render_goal_hunter(record, now, settlement, *, booking=False):
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required

    _fixture(record)
    kickoff = _observed(record, now).astimezone(ZoneInfo("Europe/Zurich"))
    _required(record, ("market", "selection", "bookmaker_odds", "player_name", "player_photo"))
    if booking and not yellow_card_selection(record):
        raise ValueError("Explicit player yellow-card market required")
    if not booking and str(record["market"]).strip().upper() != "GOAL SCORER":
        raise ValueError("Goal Hunter requires an anytime goalscorer market")
    player = str(record["player_name"]).strip()
    price = _price(record["bookmaker_odds"])
    p = record.get("probability")
    model = (f"{p:.0f} %" if type(p) in (int, float) and isfinite(p)
             and 0 < p <= 100 else "–")
    form = None
    window = None
    stat = "yellow" if booking else "goal"
    for size in (15, 10):
        form = goal_window(record.get(f"form_{stat}_l{size}_series"), size)
        if form is not None:
            window = f" · L{size}"
            break
    scored = f"{form[0]}/{size}" if form is not None else "–"
    average = f"{form[1]:.2f}".replace(".", ",") if form is not None else "–"
    states = grades(record, settlement)
    image = _master()
    _floating(image, record["player_photo"], (561, 586), 440, 378)
    _floating(image, record["home_crest"], (209, 504), 180, 190)
    _floating(image, record["away_crest"], (913, 504), 180, 190)
    d = ImageDraw.Draw(image)
    gold, cyan, white, dark = "#FFD064", "#61DFFA", "#F6F7FC", "#071525"

    def label(text, x, y, width, size, color=white):
        _text(d, str(text), (x,y), max_width=width, max_height=size+12,
              start_size=size, color=color)

    def panel(x0,y0,x1,y1,edge=gold):
        d.rounded_rectangle((x0,y0,x1,y1),radius=21,fill=dark,outline=edge,width=3)

    panel(214,263,908,329)
    label("KARTE" if booking else "GOAL HUNTER",561,296,660,49,gold)
    if booking:
        d.rounded_rectangle((546,345,576,377),radius=4,fill=gold)
    else:
        label("ANYTIME GOALSCORER",561,360,780,29,gold)
    label(kickoff.strftime("%d.%m.%Y · %H:%M Uhr"),561,391,650,17,"#ABCBDD")

    for start, name in ((54,record["home"]),(758,record["away"])):
        panel(start,675,start+311,744,cyan)
        label(str(name).upper(),start+155,709,276,28)
    panel(505,725,617,775)
    label("VS",561,750,88,29,gold)
    panel(140,789,982,866)
    label(player.upper(),561,828,794,50)

    for i,(title,value) in enumerate((
            ("QUOTE",f"{price:.2f}".replace(".",",")),("MODELL",model),
            (("MIT GELB" if booking else "MIT TOR")+(window or ""),scored),
            (("GELBE/SPIEL" if booking else "TORE/SPIEL")+(window or ""),average))):
        x=32+i*267
        panel(x,890,x+253,1059,cyan)
        label(title,x+126,932,222,22,gold)
        label(value,x+126,1004,216,47)

    panel(47,1090,1075,1179,cyan)
    label((player+" wird verwarnt") if booking else (player.split()[-1]+" trifft"),561,1135,988,52)
    panel(47,1213,705,1293)
    outcome=LABELS[states[0]] if states else "OFFEN"
    col=COLORS[states[0]] if states else gold
    label("AUSWERTUNG",207,1253,282,24)
    label(outcome,527,1253,320,31,col)
    d.polygon(((752,1250),(797,1236),(786,1270),(772,1261),(764,1269),(765,1257)),
              fill=white)
    d.line((766,1258,788,1244),fill=dark,width=2)
    label("@prophunter",942,1253,259,27)
    return _png(image)
