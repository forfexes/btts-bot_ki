"""Approved Corner Sniper masthead/footer with dynamically drawn fixture data."""
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from netrattler_clean_card_renderer import _text
from netrattler_corner_template import first, fmt, pct
from netrattler_candidate_settlement import grades, LABELS, COLORS
import netrattler_master_cards as master

LAYOUT = "owner-original-single-quote-v1"
CHROME = Path(__file__).resolve().parent / "assets/original_templates/corner_owner_chrome.webp"
GOLD, CYAN, NAVY, WHITE = "#ffdc45", "#4be8ff", "#071421", "#f6fbff"


def render_owner_corner(row, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required

    _fixture(row)
    _required(row, ("selection", "market", "bookmaker_odds"))
    if not any(word in str(row["market"]).upper() for word in ("ECKE", "CORNER")):
        raise ValueError("Wrong market on Corner Sniper card")
    when = _observed(row, now).astimezone(ZoneInfo("Europe/Zurich"))
    price = _price(row["bookmaker_odds"])
    states = grades(row, settlement)
    canvas = master._master().resize((1199, 1312), Image.Resampling.LANCZOS)
    with Image.open(CHROME) as image:
        if image.size != (1199, 364):
            raise ValueError("Wrong owner Corner artwork geometry")
        artwork = image.convert("RGBA")
    for top, source, height, fade_top, fade_bottom in (
        (0, 0, 242, 0, 13), (1190, 242, 122, 16, 0)
    ):
        layer = artwork.crop((0, source, 1199, source + height))
        alpha = Image.new("L", layer.size)
        fill = ImageDraw.Draw(alpha)
        for y in range(height):
            f = min(1, y / fade_top if fade_top else 1,
                    (height - 1 - y) / fade_bottom if fade_bottom else 1)
            fill.line((0, y, 1199, y), fill=round(f * 255))
        canvas.paste(layer, (0, top), alpha)
    d = ImageDraw.Draw(canvas)

    def text(s, xy, width, size, color=WHITE):
        _text(d, str(s), xy, max_width=width, max_height=size + 15,
              start_size=size, color=color)

    def panel(box, edge):
        d.rounded_rectangle(box, radius=22, fill=NAVY, outline=edge, width=3)

    if row.get("league"):
        text(row["league"], (599, 322), 310, 24)
    text(when.strftime("%d.%m.%Y · %H:%M Uhr"), (599, 362), 310, 22)
    text("VS", (599, 435), 120, 55, GOLD)
    for side, x in (("home", 312), ("away", 886)):
        master._crest(canvas, row[side + "_crest"], (x, 360), 216)
        panel((x-161, 474, x+161, 527), CYAN)
        text(row[side], (x, 501), 298, 36)
    rows = []
    for window in (10, 15):
        fields = [first(row, f"{side}_corners_l{window}", f"{side}_l{window}_corners",
                        f"{side}_avg_corners_l{window}", f"{side}_corners_l{window}_avg")
                  for side in ("home", "away")]
        if None not in fields:
            rows.append((f"Ø Ecken · L{window}", fmt(fields[0]), fmt(fields[1])))
    averages = [first(row, side + "_avg_corners") for side in ("home", "away")]
    if not rows and None not in averages:
        rows.append(("Ø Ecken · Historie", *map(fmt, averages)))
    h2h = first(row, "h2h_avg_corners")
    if rows or h2h is not None:
        panel((34, 546, 1165, 794), CYAN)
        for y, (label, left, right) in zip((588, 664), rows):
            panel((64, y-28, 434, y+28), CYAN)
            panel((765, y-28, 1135, y+28), CYAN)
            text(left, (249, y), 340, 34)
            text(right, (952, y), 340, 34)
            text(label, (599, y), 295, 25, GOLD)
        if h2h is not None:
            text("H2H · Ø " + fmt(h2h) + " Ecken", (599, 751), 650, 26, GOLD)
    panel((34, 823, 910, 914), GOLD)
    panel((929, 823, 1165, 914), CYAN)
    text("TIPP", (132, 868), 170, 36, GOLD)
    text(row["selection"], (537, 868), 645, 54)
    text("QUOTE", (1047, 846), 200, 21)
    text(fmt(price, 2), (1047, 883), 200, 42, GOLD)

    probability = pct(row.get("probability"))
    stake = first(row, "stake", "stake_units")
    for x, label, value in (
        (306, "MODELLWAHRSCHEINLICHKEIT", None if probability is None else fmt(probability) + " %"),
        (893, "EINSATZ", None if stake is None else fmt(stake, 2) + " u"),
    ):
        if value is not None:
            panel((x-270, 942, x+270, 1048), CYAN)
            text(label, (x, 965), 497, 25)
            text(value, (x, 1011), 497, 42, GOLD)

    status = LABELS[states[0]] if states else "OFFEN"
    corners_total = settlement["legs"][0].get("corners_total") if states else None
    if type(corners_total) is int and 0 <= corners_total <= 60:
        status = f"{corners_total} {'Ecke' if corners_total == 1 else 'Ecken'} · {status.capitalize()}"
    panel((174, 1075, 1025, 1157), GOLD)
    text("AUSWERTUNG", (399, 1116), 345, 29)
    text(status, (819, 1116), 375, 31, COLORS[states[0]] if states else GOLD)
    return master._png(canvas)
