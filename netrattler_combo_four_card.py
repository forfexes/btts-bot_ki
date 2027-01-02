"""Released four-selection formula card. No network calls or demo values."""
from functools import lru_cache, partial
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from netrattler_candidate_settlement import COLORS, LABELS, grades
from netrattler_clean_card_renderer import _logo
from netrattler_master_cards import _png
from netrattler_stadium_portrait import load_master

LAYOUT = "four-stadium-blue-v1"
LAYOUT_V2 = "four-stadium-original-crown-v2"
BLUE, GOLD, WHITE = "#55BFFF", "#FFE791", "#F6F7FC"
NAVY = (4, 15, 29)
HEADER = Path(__file__).resolve().parent / 'assets/goal_hunter_original_header.webp'
BRIGHT_MASTER = Path(__file__).resolve().parent / 'assets/premium_master/netrattler_combo_stadium_20261224.png'
BRIGHT_SHA256 = '1246b80eeae7cfa87ada45bf0885ef7a49f4aed741687654734e2d0177dcbcd9'
BRIGHT_SIZE = (1122, 1402)
BRIGHT_HEADER = (0, 0, 1122, 248)
DISPLAY_SELECTIONS = {
    ("btts", "yes"): "Beide treffen: Ja",
    ("btts", "btts yes"): "Beide treffen: Ja",
    ("over25", "over 2.5"): "Über 2,5 Tore",
    ("btts_ht", "btts yes ht"): "Beide treffen: Ja · 1. HZ",
    ("over15_ht", "over 1.5 ht"): "Über 1,5 Tore · 1. HZ",
}


@lru_cache(maxsize=64)
def _face(size):
    return ImageFont.truetype("DejaVuSans-Bold.ttf", size)


def _write(draw, text, x, y, max_width, size, color, anchor="lm", *, stroke=1):
    text = str(text).strip()
    if not text or len(text) > 180 or any(c in text for c in "\r\n"):
        raise ValueError("Invalid four-selection display text")
    for n in range(size, 17, -1):
        face = _face(n)
        if draw.textlength(text, font=face) <= max_width - (2 * stroke + 2):
            draw.text((x, y), text, font=face, fill=color, anchor=anchor,
                      stroke_width=stroke, stroke_fill=NAVY)
            return
    raise ValueError("Four-selection display text does not fit")


def _selection(leg):
    market, selection = (str(leg[k]).strip() for k in ("market", "selection"))
    if market.casefold() == "goal scorer" and leg.get("player_name"):
        return f'{leg["player_name"]} trifft'
    friendly = DISPLAY_SELECTIONS.get((market.casefold(), selection.casefold()))
    if friendly:
        return friendly
    if market.casefold() == "1x2" or selection.casefold() in {"yes", "ja", "no", "nein"}:
        return f"{market} · {selection}"
    return selection


def _canvas(tint_opacity=.66):
    source = load_master().convert("RGBA")
    # Keep the owner artwork and let the actual stadium show through the
    # softened, translucent body. There are no opaque row boxes or logo tiles.
    arena = source.filter(ImageFilter.GaussianBlur(7))
    image = Image.blend(arena, Image.new("RGBA", source.size, NAVY + (255,)), tint_opacity)
    # Reuse the source sky for a soft, seamless masthead area. Do not let
    # the original big AI logo or the edge of a rectangular crop show through.
    header_plate = arena.crop((0, 281, source.width, 340)).resize(
        (source.width, 333), Image.Resampling.BICUBIC)
    header_plate = Image.blend(header_plate, Image.new("RGBA", header_plate.size,
                              NAVY + (255,)), .58)
    fade = Image.new("L", (1, 333))
    fade.putdata([max(0, min(255, int((333 - y) * 3.1))) for y in range(333)])
    image.paste(header_plate, (0, 0), fade.resize(header_plate.size))
    # The established compact gold crown and wordmark, above its baked
    # market banner. A feathered mask avoids any opaque crop perimeter.
    with Image.open(HEADER) as original_header:
        mark = original_header.convert("RGBA").crop((97, 0, 593, 101))
    mark = mark.resize((692, 141), Image.Resampling.LANCZOS)
    mask = Image.new("L", mark.size, 0)
    ImageDraw.Draw(mask).rectangle((19, 3, 672, 137), fill=255)
    image.paste(mark, ((source.width - mark.width)//2, 45),
                mask.filter(ImageFilter.GaussianBlur(11)))
    return image


def _bright_canvas():
    """Combo-only approved composite; exact original masthead, new stadium."""
    raw = BRIGHT_MASTER.read_bytes()
    if sha256(raw).hexdigest() != BRIGHT_SHA256:
        raise ValueError("combo_stadium_master_sha256_mismatch")
    with Image.open(BytesIO(raw)) as source:
        if source.format != "PNG" or source.size != BRIGHT_SIZE:
            raise ValueError("combo_stadium_master_dimensions_mismatch")
        result = source.convert("RGB")
    # Fail closed if even one pixel of the owner crown/wordmark is replaced.
    if ImageChops.difference(result.crop(BRIGHT_HEADER),
                             load_master().crop(BRIGHT_HEADER)).getbbox():
        raise ValueError("combo_stadium_owner_masthead_mismatch")
    return result.convert("RGBA")


def _overall_result(states):
    """Display the formula ticket's sporting result, not a bookmaker payout."""
    if "lost" in states:
        result = "lost"
    elif "won" in states:
        result = "won"
    elif len(set(states)) == 1:
        result = states[0]
    else:
        return "GESAMT: OHNE WERTUNG", COLORS["void"]
    return f"GESAMT: {LABELS[result]}", COLORS[result]


def render_four_combo(record, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _ticket

    legs, total = _ticket("combo", record, now, allow_names_only=True)
    if len(legs) != 4 or record.get("formula_only") is not True:
        raise ValueError("Four-selection formula card requires exactly four observed legs")
    states = grades(record, settlement)
    bright = record.get("combo_layout") == LAYOUT_V2
    image = _bright_canvas() if bright else _canvas()
    write = partial(_write, stroke=2) if bright else _write
    draw = ImageDraw.Draw(image)

    write(draw, "4ER-KOMBI", 561, 305, 920, 70, WHITE, "mm")
    for index, leg in enumerate(legs):
        y = 354 + 183 * index
        from netrattler_premium_live_bridge import is_names_only
        for key, crest_key, mid in (("home", "home_crest", y + 42),
                                   ("away", "away_crest", y + 111)):
            if not is_names_only(leg, crest_key):
                icon = _logo(leg[crest_key], 61, 61)
                image.alpha_composite(icon, (125 - icon.width // 2, mid - icon.height // 2))
            write(draw, leg[key], 180, mid, 495, 46, WHITE)
        write(draw, f'{float(leg["bookmaker_odds"]):.2f}'.replace(".", ","),
               1032, y + 46, 310, 60, GOLD, "rm")
        write(draw, _selection(leg), 1032, y + 111, 336, 31,
              WHITE if bright else BLUE, "rm", stroke=3 if bright else 1)
        if states:
            state = states[index]
            write(draw, LABELS[state], 1032, y + 151, 315, 20, COLORS[state], "rm")
        draw.line((68, y + 174, 1054, y + 174), fill="#587186", width=1)

    write(draw, "FORMELQUOTE", 72, 1154, 510, 53, WHITE)
    write(draw, f"{total:.2f}".replace(".", ","), 1032, 1154, 430, 59, GOLD, "rm")
    if states:
        result, color = _overall_result(states)
        write(draw, result, 561, 1220, 980, 35, color, "mm")
    draw.polygon(((390, 1285), (429, 1271), (421, 1305), (410, 1297),
                  (404, 1304), (404, 1292)), fill=BLUE)
    draw.line((405, 1292, 423, 1277), fill=NAVY, width=2)
    write(draw, "@prophunter", 445, 1288, 312, 34, WHITE)
    return _png(image)
