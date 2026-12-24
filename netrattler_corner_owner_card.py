"""Approved Corner Sniper masthead/footer with dynamically drawn fixture data."""
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from netrattler_clean_card_renderer import _text
from netrattler_corner_template import first, fmt, pct
from netrattler_candidate_settlement import grades, LABELS, COLORS
import netrattler_master_cards as master

from netrattler_corner_premium_v4 import LAYOUT_V4

LAYOUT_V1 = "owner-original-single-quote-v1"
LAYOUT_V2 = "owner-original-single-quote-v2"
LAYOUT = "owner-original-single-quote-v3"
CHROME = Path(__file__).resolve().parent / "assets/original_templates/corner_owner_chrome.webp"
GOLD, CYAN, NAVY, WHITE = "#ffdc45", "#4be8ff", "#071421", "#f6fbff"


def _render_owner_corner_v1(row, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required

    _fixture(row)
    _required(row, ("selection", "market", "bookmaker_odds"))
    if not any(word in str(row["market"]).upper() for word in ("ECKE", "CORNER")):
        raise ValueError("Wrong market on Corner Sniper card")
    when = _observed(row, now).astimezone(ZoneInfo("Europe/Zurich"))
    price = _price(row["bookmaker_odds"])
    states = grades(row, settlement)
    canvas = _owner_canvas()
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


def _owner_canvas():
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
    return canvas


def _original_grid(row):
    """Fixed reference rows, with exact measured windows or visible missing values."""
    def pair(side, family):
        values = []
        for size in (10, 15):
            value = first(row, f"{side}_{family}_l{size}", f"{side}_l{size}_{family}",
                          f"{side}_avg_{family}_l{size}", f"{side}_{family}_l{size}_avg")
            # The live history collector currently sends an average with its
            # actual sample size. Do not copy it into any other L-window.
            if (value is None and family == "corners"
                    and first(row, f"corner_history_{side}_games") == size):
                value = first(row, f"{side}_avg_corners")
            values.append(fmt(value if value is not None and value <= 30 else None))
        return "  |  ".join(values)

    count = first(row, "h2h_matches")
    average = first(row, "h2h_avg_corners")
    has_h2h = (count is not None and count > 0 and count.is_integer()
               and average is not None and average <= 60)
    return [
        ("Ø Ecken · L10 / L15", *(pair(side, "corners") for side in ("home", "away"))),
        ("Ø Heim / Auswärts", *(pair(side, "venue_corners") for side in ("home", "away"))),
        ("H2H · Ecken", fmt(count, 0) + " Spiele" if has_h2h else "—",
         "Ø " + fmt(average) if has_h2h else "—"),
    ]


def render_owner_corner(row, now, settlement=None):
    """Clean clone of the owner's Barcelona–Chelsea geometry, not its demo data."""
    if row.get("corner_layout") == LAYOUT_V4:
        from netrattler_corner_premium_v4 import render_corner_v4
        return render_corner_v4(row, now, settlement)
    if row.get("corner_layout") == LAYOUT_V1:
        return _render_owner_corner_v1(row, now, settlement)
    from netrattler_five_owner_dynamic_qa import _fixture, _observed, _price, _required

    _fixture(row)
    _required(row, ("selection", "market", "bookmaker_odds"))
    if not any(word in str(row["market"]).upper() for word in ("ECKE", "CORNER")):
        raise ValueError("Wrong market on Corner Sniper card")
    when = _observed(row, now).astimezone(ZoneInfo("Europe/Zurich"))
    price = _price(row["bookmaker_odds"])
    states = grades(row, settlement)
    canvas = _owner_canvas()
    d = ImageDraw.Draw(canvas)

    def text(label, xy, width, size, color=WHITE):
        _text(d, str(label), xy, max_width=width, max_height=size + 15,
              start_size=size, color=color)

    def panel(box, color=CYAN, radius=18):
        for pad, edge in ((6, "#0d456d" if color == CYAN else "#62450c"),
                          (3, "#147ba4" if color == CYAN else "#a7700d")):
            x, y, xx, yy = box
            d.rounded_rectangle((x-pad, y-pad, xx+pad, yy+pad), radius=radius+pad,
                                outline=edge, width=3)
        d.rounded_rectangle(box, radius=radius, fill="#06121d", outline=color, width=3)

    if row.get("league"):
        text(row["league"], (599, 325), 355, 27)
    text(when.strftime("%d.%m.%Y  |  %H:%M"), (599, 373), 355, 24)
    panel((532, 408, 665, 481), GOLD)
    text("VS", (599, 447), 108, 60, GOLD)
    for side, x in (("home", 311), ("away", 886)):
        master._crest(canvas, row[side + "_crest"], (x, 356), 219)
        panel((x-161, 471, x+161, 523))
        text(row[side], (x, 496), 302, 40)

    def windows(side, stem):
        return [first(row, f"{side}_{stem}_l{n}", f"{side}_l{n}_{stem}",
                      f"{side}_avg_{stem}_l{n}", f"{side}_{stem}_l{n}_avg")
                for n in (10, 15)]

    lines = []
    for stem, title in (("corners", "Ecken Ø  ·  L10 | L15"),
                        ("venue_corners", "Heim / Auswärts  ·  L10 | L15")):
        values = [windows(side, stem) for side in ("home", "away")]
        if all(value is not None for pair in values for value in pair):
            lines.append((title, *("  |  ".join(map(fmt, pair)) for pair in values)))
    averages = [first(row, key) for key in ("home_avg_corners", "away_avg_corners")]
    if not lines and None not in averages:
        sizes = [first(row, f"corner_history_{side}_games") for side in ("home", "away")]
        lines.append(("Ecken Ø · Historie",
                      *(fmt(value) + (f"  (L{int(n)})" if n is not None else "")
                        for value, n in zip(averages, sizes))))
    count, h2h = first(row, "h2h_matches"), first(row, "h2h_avg_corners")
    if count is not None and count > 0 and h2h is not None:
        lines.append(("H2H Ecken Ø", fmt(count, 0) + " Spiele", fmt(h2h)))
    expected = first(row, "expected_corners")
    if expected is not None and len(lines) < 3:
        lines.append(("Modell · erwartete Ecken", "", fmt(expected)))
    if row.get("corner_layout") == LAYOUT:
        lines = _original_grid(row)
    if lines:
        panel((34, 543, 1165, 792), radius=29)
        for y, (label, left, right) in zip((588, 668, 746), lines):
            for x, value in ((255, left), (946, right)):
                if value:
                    panel((x-181, y-30, x+181, y+30))
                    text(value, (x, y), 340, 35)
            text(label, (599, y), 304, 27, GOLD)

    panel((34, 823, 900, 934), GOLD, 27)
    panel((899, 823, 1165, 934), CYAN, 27)
    text("TIPP", (153, 873), 210, 47, GOLD)
    text(row["selection"], (536, 874), 668, 57)
    text("QUOTE", (1032, 849), 223, 29)
    text(fmt(price, 2), (1032, 894), 223, 59, GOLD)
    prob, stake = pct(row.get("probability")), first(row, "stake", "stake_units", "units")
    metrics = [("WAHRSCHEINLICHKEIT", None if prob is None else fmt(prob) + " %"),
               ("EINSATZ", None if stake is None else fmt(stake, 2) + " u")]
    for x, (title, value) in zip((307, 892), metrics):
        if value is not None:
            panel((x-270, 954, x+270, 1075), radius=25)
            text(title, (x, 984), 490, 29)
            text(value, (x, 1038), 490, 54, GOLD)
    status = LABELS[states[0]] if states else "OFFEN"
    total = settlement["legs"][0].get("corners_total") if states else None
    if type(total) is int and 0 <= total <= 60:
        status = f"{total} {'Ecke' if total == 1 else 'Ecken'} · {status.capitalize()}"
    panel((174, 1099, 1025, 1183), GOLD, 26)
    text("AUSWERTUNG", (395, 1140), 340, 32)
    text(status, (805, 1140), 365, 33, COLORS[states[0]] if states else GOLD)
    return master._png(canvas)

