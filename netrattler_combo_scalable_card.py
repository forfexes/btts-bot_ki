"""Versioned compact Combo renderer: 2–3 in one column, 5–10 in two."""
from functools import partial
from math import ceil

from PIL import ImageDraw

from netrattler_candidate_settlement import COLORS, LABELS, grades
from netrattler_clean_card_renderer import _logo
from netrattler_combo_four_card import BLUE, GOLD, NAVY, WHITE, _bright_canvas, _canvas, _overall_result, _selection, _write
from netrattler_master_cards import _png

LAYOUT = "stadium-compact-combo-v1"
LAYOUT_V2 = "stadium-compact-original-crown-v2"
COUNTS = frozenset({2, 3, 5, 6, 7, 8, 9, 10})
TINT_OPACITY = .31


def _slots(count):
    if count not in COUNTS:
        raise ValueError("Unsupported compact combination size")
    if count <= 3:
        step = 234
        start = 373 + ((3 - count) * step) // 2
        return [(68, start + i * step, 986, step) for i in range(count)]
    left_count = ceil(count / 2)
    right_count = count - left_count
    step = min(224, 780 // left_count)
    start = 335 + (780 - left_count * step) // 2
    return ([(58, start + i * step, 478, step) for i in range(left_count)] +
            [(589, start + ((left_count - right_count) * step) // 2 + i * step, 478, step)
             for i in range(right_count)])


def render_scalable_combo(record, now, settlement=None):
    from netrattler_five_owner_dynamic_qa import _ticket

    legs, total = _ticket("combo", record, now, allow_names_only=True)
    count = len(legs)
    slots = _slots(count)
    if record.get("formula_only") is not True:
        raise ValueError("Compact Combo requires a formula price")
    states = grades(record, settlement)
    bright = record.get("combo_layout") == LAYOUT_V2
    image = _bright_canvas() if bright else _canvas(TINT_OPACITY)
    write = partial(_write, stroke=2) if bright else _write
    draw = ImageDraw.Draw(image)
    write(draw, f"{count}ER-KOMBI", 561, 285, 922, 67, WHITE, "mm")
    if count >= 5:
        draw.line((561, 338, 561, 1110), fill="#587186", width=1)

    for index, (leg, (x, y, width, step)) in enumerate(zip(legs, slots)):
        compact = count >= 5
        crest_size = 43 if compact else 66
        name_size = 32 if compact else 46
        icon_x = x + (24 if compact else 55)
        name_x = x + (56 if compact else 113)
        names_width = (width - 62) if compact else 487
        from netrattler_premium_live_bridge import is_names_only
        for suffix, offset in (("home", 30 if compact else 50), ("away", 77 if compact else 123)):
            mid = y + offset
            if not is_names_only(leg, f"{suffix}_crest"):
                icon = _logo(leg[f"{suffix}_crest"], crest_size, crest_size)
                image.alpha_composite(icon, (icon_x - icon.width // 2, mid - icon.height // 2))
            write(draw, leg[suffix], name_x, mid, names_width, name_size, WHITE)

        odds_text = f'{float(leg["bookmaker_odds"]):.2f}'.replace(".", ",")
        right = x + width - 5
        if compact:
            # V2 stronger text outlines need enough room for the later grade.
            # Keep the odds and selection at the same position before/after edit.
            write(draw, _selection(leg), name_x, y + (110 if bright else 124), width - 174, 24,
                  WHITE if bright else BLUE, stroke=3 if bright else 1)
            write(draw, odds_text, right, y + (110 if bright else 123), 106, 34, GOLD, "rm")
            if states:
                state = states[index]
                write(draw, LABELS[state], right, y + (140 if bright else 144), 135, 18, COLORS[state], "rm")
        else:
            write(draw, odds_text, right, y + 57, 290, 57, GOLD, "rm")
            write(draw, _selection(leg), right, y + 126, 343, 31, WHITE if bright else BLUE,
                  "rm", stroke=3 if bright else 1)
            if states:
                state = states[index]
                write(draw, LABELS[state], right, y + 167, 315, 21, COLORS[state], "rm")
        draw.line((x, y + step - 5, x + width, y + step - 5), fill="#587186", width=1)

    write(draw, "FORMELQUOTE", 72, 1160, 510, 51, WHITE)
    write(draw, f"{total:.2f}".replace(".", ","), 1032, 1160, 432, 56, GOLD, "rm")
    if states:
        result, color = _overall_result(states)
        write(draw, result, 561, 1220, 980, 35, color, "mm")
    draw.polygon(((390, 1285), (429, 1271), (421, 1305), (410, 1297),
                  (404, 1304), (404, 1292)), fill=BLUE)
    draw.line((405, 1292, 423, 1277), fill=NAVY, width=2)
    write(draw, "@prophunter", 445, 1288, 312, 33, WHITE)
    return _png(image)
