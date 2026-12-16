"""Released four-selection formula card. No network calls or demo values."""
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from netrattler_candidate_settlement import COLORS, LABELS, grades
from netrattler_clean_card_renderer import _logo
from netrattler_master_cards import _png
from netrattler_stadium_portrait import load_master

LAYOUT = "four-stadium-blue-v1"
BLUE, GOLD, WHITE = "#55BFFF", "#FFE791", "#F6F7FC"
NAVY = (4, 15, 29)
HEADER = Path(__file__).resolve().parent / 'assets/goal_hunter_original_header.webp'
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


def _write(draw, text, x, y, max_width, size, color, anchor="lm"):
    text = str(text).strip()
    if not text or len(text) > 180 or any(c in text for c in "\r\n"):
        raise ValueError("Invalid four-selection display text")
    for n in range(size, 17, -1):
        face = _face(n)
        if draw.textlength(text, font=face) <= max_width - 4:
            draw.text((x, y), text, font=face, fill=color, anchor=anchor,
                      stroke_width=1, stroke_fill=NAVY)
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


def render_four_combo(record, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _ticket

    legs, total = _ticket("combo", record, now)
    if len(legs) != 4 or record.get("formula_only") is not True:
        raise ValueError("Four-selection formula card requires exactly four observed legs")
    states = grades(record, settlement)
    source = load_master().convert("RGBA")
    # Keep the owner artwork and let the actual stadium show through the
    # softened, translucent body. There are no opaque row boxes or logo tiles.
    image = source.copy()
    # Use the established small gold crown and wordmark, not the wider AI
    # masthead baked into the shared stadium. Crop above the market banner.
    header_plate = source.crop((0, 245, source.width, 408)).resize(
        (source.width, 246), Image.Resampling.BICUBIC)
    header_plate = Image.blend(header_plate, Image.new("RGBA", header_plate.size,
                              NAVY + (255,)), .46)
    image.paste(header_plate, (0, 0))
    with Image.open(HEADER) as original_header:
        mark = original_header.convert("RGBA").crop((97, 0, 593, 101))
    mark = mark.resize((692, 141), Image.Resampling.LANCZOS)
    # Feather the photographic crop into its navy surround, with the text
    # and crest inside the fully opaque interior.
    mask = Image.new("L", (692, 141), 0)
    ImageDraw.Draw(mask).rectangle((19, 3, 672, 137), fill=255)
    image.paste(mark, ((source.width - mark.width)//2, 45),
                mask.filter(ImageFilter.GaussianBlur(11)))
    arena = source.filter(ImageFilter.GaussianBlur(7))
    tint = Image.new("RGBA", source.size, NAVY + (0,))
    alpha = Image.new("L", (1, source.height))
    alpha.putdata([max(0, min(172, int((y - 246) * 1.9))) for y in range(source.height)])
    tint.putalpha(alpha.resize(source.size))
    arena.alpha_composite(tint)
    image.paste(arena.crop((0, 246, source.width, source.height)), (0, 246))
    draw = ImageDraw.Draw(image)

    _write(draw, "4ER-KOMBI", 561, 305, 920, 70, WHITE, "mm")
    for index, leg in enumerate(legs):
        y = 354 + 183 * index
        for key, crest_key, mid in (("home", "home_crest", y + 42),
                                   ("away", "away_crest", y + 111)):
            icon = _logo(leg[crest_key], 61, 61)
            image.alpha_composite(icon, (125 - icon.width // 2, mid - icon.height // 2))
            _write(draw, leg[key], 180, mid, 495, 46, WHITE)
        _write(draw, f'{float(leg["bookmaker_odds"]):.2f}'.replace(".", ","),
               1032, y + 46, 310, 60, GOLD, "rm")
        _write(draw, _selection(leg), 1032, y + 111, 336, 31, BLUE, "rm")
        if states:
            state = states[index]
            _write(draw, LABELS[state], 1032, y + 151, 315, 20, COLORS[state], "rm")
        draw.line((68, y + 174, 1054, y + 174), fill="#587186", width=1)

    _write(draw, "FORMELQUOTE", 72, 1154, 510, 53, WHITE)
    _write(draw, f"{total:.2f}".replace(".", ","), 1032, 1154, 430, 59, GOLD, "rm")
    draw.polygon(((390, 1285), (429, 1271), (421, 1305), (410, 1297),
                  (404, 1304), (404, 1292)), fill=BLUE)
    draw.line((405, 1292, 423, 1277), fill=NAVY, width=2)
    _write(draw, "@prophunter", 445, 1288, 312, 34, WHITE)
    return _png(image)
