"""Approved Goal Hunter presentation, using only verified candidate inputs."""
from math import isfinite
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter

from netrattler_candidate_settlement import COLORS, LABELS, grades
from netrattler_clean_card_renderer import _stamp, _text
from netrattler_master_cards import _master, _png

GOAL_LAYOUT_V1 = "floating-l15-v1"
GOAL_LAYOUT = "floating-neon-v2"
GOAL_LAYOUTS = (GOAL_LAYOUT_V1, GOAL_LAYOUT)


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


def quote_stand_title(record):
    # Only newly marked provider snapshots show the original recorded quote time.
    # Historical card receipts without this marker remain visually unchanged.
    if record.get("quote_snapshot_source") != "api-football-prematch-scorer":
        return "QUOTE"
    stamp = _stamp(record["quote_observed_at"]).astimezone(ZoneInfo("Europe/Zurich"))
    return "QUOTE-STAND " + stamp.strftime("%d.%m. %H:%M")


def render_goal_hunter(record, now, settlement, *, booking=False):
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required

    _fixture(record)
    kickoff = _observed(record, now).astimezone(ZoneInfo("Europe/Zurich"))
    _required(record, ("market", "selection", "bookmaker_odds", "player_name"))
    if booking or record.get("goal_layout") != GOAL_LAYOUT or not _omitted(record, "player_photo"):
        _required(record, ("player_photo",))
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
    if not booking and record.get("goal_layout") == GOAL_LAYOUT:
        return _render_neon_goal(record, kickoff, player, price, model, form, window, states)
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
            (quote_stand_title(record),f"{price:.2f}".replace(".",",")),("MODELL",model),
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


def _omitted(row, field):
    from netrattler_premium_live_bridge import is_names_only
    return is_names_only(row,field)


def _render_neon_goal(record, kickoff, player, price, model, form, window, states):
    """Render the approved slanted neon design with live values only."""
    canvas = _master()
    gold, cyan, green, white = "#FFD35B", "#65E7FF", "#54FF91", "#FAFDFF"

    def shape(box, slant):
        a,b,c,d = box
        return ((a+slant,b),(c,b),(c-slant,d),(a,d))

    def panel(box, edge=gold, *, slant=27, fill="#071525"):
        points = shape(box, slant)
        a,b,c,d = box
        pad = 24
        x,y = max(0,a-pad), max(0,b-pad)
        glow = Image.new("RGBA", (min(canvas.width,c+pad)-x, min(canvas.height,d+pad)-y))
        local = tuple((px-x,py-y) for px,py in points)
        ImageDraw.Draw(glow).line((*local, local[0]), fill=edge, width=15, joint="curve")
        canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(8)), (x,y))
        d = ImageDraw.Draw(canvas)
        d.polygon(points, fill=fill)
        d.line((*points, points[0]), fill=edge, width=4, joint="curve")
        return d

    def label(value, x, y, width, size, color=white):
        _text(ImageDraw.Draw(canvas), str(value), (x,y), max_width=width,
              max_height=size+12, start_size=size, color=color)

    def target(x,y,size,color=gold):
        d = ImageDraw.Draw(canvas)
        d.ellipse((x-size,y-size,x+size,y+size), outline=color, width=4)
        d.ellipse((x-5,y-5,x+5,y+5), fill=color)
        for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)):
            d.line((x+dx*(size-8),y+dy*(size-8),x+dx*(size+9),y+dy*(size+9)),
                   fill=color,width=4)

    d = panel((172,246,959,331), slant=39, fill=gold)
    d.polygon(((211,249),(344,249),(307,328),(174,328)), fill="#071525")
    target(252,287,24)
    label("GOAL HUNTER",625,288,534,58,"#061323")
    label("ANYTIME GOALSCORER",561,355,875,40,gold)
    label(kickoff.strftime("%d.%m.%Y · %H:%M Uhr"),561,385,650,19,"#C2D9EC")

    if not _omitted(record, "player_photo"):
        _floating(canvas, record["player_photo"], (561,585), 606, 375)
    if not _omitted(record, "home_crest"):
        _floating(canvas, record["home_crest"], (206,515), 204, 212)
    if not _omitted(record, "away_crest"):
        _floating(canvas, record["away_crest"], (916,515), 204, 212)
    for start, name in ((30,record["home"]),(749,record["away"])):
        panel((start,661,start+343,746), cyan)
        label(str(name).upper(),start+171,705,282,35)
    panel((482,713,641,776), slant=23)
    label("VS",561,746,90,39,gold)
    panel((153,782,973,870), slant=40)
    label(player.upper(),561,826,706,56)

    suffix = window or ""
    scored = f"{form[0]}/{suffix[4:]}" if form else "–"
    average = f"{form[1]:.2f}".replace(".", ",") if form else "–"
    for i,(title,value) in enumerate((
        (quote_stand_title(record),f"{price:.2f}".replace(".",",")),("MODELL",model),
        ("MIT TOR"+suffix,scored),("TORE/SPIEL"+suffix,average),
    )):
        x=31+i*267
        panel((x,895,x+253,1071), cyan, slant=12)
        label(title,x+126,935,228,27)
        panel((x+12,968,x+241,1055), green if i == 1 else gold, slant=13)
        label(value,x+126,1010,194,53)

    panel((41,1101,1091,1185), cyan, slant=34)
    target(244,1142,21)
    label(player.split()[-1]+" trifft",653,1142,653,56)
    panel((32,1217,687,1306), slant=33)
    target(100,1261,23)
    label("AUSWERTUNG",281,1261,276,33)
    outcome=LABELS[states[0]] if states else "OFFEN"
    label(outcome,532,1261,245,40,COLORS[states[0]] if states else gold)
    d = ImageDraw.Draw(canvas)
    d.line(((722,1222),(694,1303)), fill=gold, width=4)
    d.polygon(((732,1260),(795,1238),(780,1282),(763,1269),(753,1280),(756,1264)), fill=white)
    d.line(((757,1266),(789,1244)),fill="#071525",width=3)
    label("@prophunter",929,1261,257,35)
    return _png(canvas)
