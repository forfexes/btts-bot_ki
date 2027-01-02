"""Offline V2 approval preview: exact master, strict receipts, preserved v1."""
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from math import prod
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops
import pytest

import netrattler_combo_four_card as four
import netrattler_combo_scalable_card as scalable
from netrattler_candidate_production import edit, render, send
from netrattler_candidate_dispatch import restore_record
from netrattler_telegram_safe_zone import append_safe_margin, assert_safe_margin
from netrattler_stadium_portrait import load_master
from test_netrattler_combo_scalable_card import ticket, NOW


@pytest.mark.parametrize("count", range(2, 11))
def test_original_header_and_untinted_stadium_in_actual_send(count):
    row = ticket(count)
    module = four if count == 4 else scalable
    record, photos = [], []
    fake = SimpleNamespace(_send_photo=lambda _token, _chat, _caption, png, _log:
                           (photos.append(png), 17)[1])
    with patch.object(module, "_write", wraps=module._write) as paint:
        assert send(fake, "OFFLINE", "QA", "combo", row,
                    reserve=lambda s: True,
                    confirm=lambda s: record.append(s) is None, now=NOW) == 17
    assert record[0]["original"]["combo_layout"] == module.LAYOUT_V2
    assert "combo_layout" not in row
    labels = [call.args[1] for call in paint.call_args_list]
    assert labels.count("FORMELQUOTE") == 1
    assert labels.count("Beide treffen: Ja") == count
    assert all(call.args[6] == module.WHITE and call.kwargs["stroke"] == 3
               for call in paint.call_args_list
               if call.args[1] == "Beide treffen: Ja")
    assert f'{prod(leg["bookmaker_odds"] for leg in row["legs"]):.2f}'.replace(".", ",") in labels
    assert [x for x in labels if x.startswith("TEST ")] == [
        leg[key] for leg in row["legs"] for key in ("home", "away")]
    im = Image.open(BytesIO(photos[0])).convert("RGB")
    owner = load_master()
    # Read the pinned new Combo asset independently from its loader.
    raw = four.BRIGHT_MASTER.read_bytes()
    assert sha256(raw).hexdigest() == four.BRIGHT_SHA256
    composite = Image.open(BytesIO(raw)).convert("RGB")
    assert im.size == owner.size == composite.size == (1122, 1402)
    assert not ImageChops.difference(im.crop(four.BRIGHT_HEADER), owner.crop(four.BRIGHT_HEADER)).getbbox()
    # No additional blur/tint in the new layout, nor a fallback to the old stadium.
    for box in ((0, 330, 35, 1120), (1075, 335, 1122, 1120)):
        assert not ImageChops.difference(im.crop(box), composite.crop(box)).getbbox()
    assert ImageChops.difference(composite.crop((0,350,1122,1402)),owner.crop((0,350,1122,1402))).getbbox()
    assert photos[0] == render("combo", dict(row, combo_layout=module.LAYOUT_V2), now=NOW)
    assert_safe_margin(photos[0], append_safe_margin(photos[0]))


@pytest.mark.parametrize("count", (3, 4, 10))
def test_v2_edit_on_exact_receipt_and_preserve_legacy_layout(count):
    row = ticket(count)
    module = four if count == 4 else scalable
    receipts, edits = [], []
    fake = SimpleNamespace(_send_photo=lambda *_: 51,
                           _edit_photo=lambda _token, chat, mid, png, _log:
                           (edits.append((chat, mid, png)), True)[1])
    assert send(fake, "OFFLINE", "QA", "combo", row,
                reserve=lambda s: True, confirm=lambda s: receipts.append(s) is None,
                now=NOW) == 51
    grades = dict(verified=True, legs=[dict(
        fixture_id=leg["fixture_id"], quote_id=leg["quote_id"],
        status="lost" if i == 0 else "won", source="offline-fixture")
        for i, leg in enumerate(row["legs"])])
    old = dict(row, combo_layout=module.LAYOUT)
    def encoded(icon):
        out = BytesIO()
        icon.save(out,format="PNG")
        return out.getvalue()
    assets = {leg[side]: encoded(leg[side+"_crest"]) for leg in row["legs"] for side in ("home","away")}
    fake._badge_bytes = assets.__getitem__
    new = restore_record(fake, receipts[0])
    assert new["combo_layout"] == module.LAYOUT_V2
    with pytest.raises(ValueError):
        edit(fake, "OFFLINE", receipts[0], old, grades)
    with pytest.raises(ValueError):
        edit(fake, "OFFLINE", receipts[0], new, dict(grades, legs=grades["legs"][:-1]))
    assert not edits
    with patch.object(module, "_write", wraps=module._write) as paint:
        assert edit(fake, "OFFLINE", receipts[0], new, grades)
    assert edits[0][:2] == ("QA", 51)
    im = Image.open(BytesIO(edits[0][2])).convert("RGB")
    assert not ImageChops.difference(im.crop((0,0,1122,248)),load_master().crop((0,0,1122,248))).getbbox()
    labels = [x.args[1] for x in paint.call_args_list]
    assert labels.count("FORMELQUOTE") == 1
    assert labels.count("GESAMT: VERLOREN") == 1
    # Explicit v1 selection still renders the original small-logo canvas, not V2.
    old_im = Image.open(BytesIO(render("combo",old,now=NOW,settlement=grades))).convert("RGB")
    assert ImageChops.difference(old_im.crop((0,0,1122,248)),load_master().crop((0,0,1122,248))).getbbox()


@pytest.mark.parametrize("count", (3,4,10))
def test_v2_no_quote_or_identity_gate_weakening(count):
    module = four if count == 4 else scalable
    row = dict(ticket(count), combo_layout=module.LAYOUT_V2)
    with pytest.raises(ValueError):
        render("combo", dict(row, combined_odds=12.0), now=NOW)
    with pytest.raises(ValueError):
        render("combo", dict(row, synthetic=True), now=NOW)
    row["legs"][0]["quote_observed"] = False
    with pytest.raises(ValueError):
        render("combo", row, now=NOW)
    row = dict(ticket(count), combo_layout=module.LAYOUT_V2)
    row["legs"][0]["quote_observed_at"] = NOW - timedelta(hours=19)
    with pytest.raises(ValueError):
        render("combo", row, now=NOW)


def test_ten_leg_grade_does_not_overlap_brighter_odds_or_row_rule():
    row = dict(ticket(10), combo_layout=scalable.LAYOUT_V2)
    grade = dict(verified=True, legs=[dict(fixture_id=leg['fixture_id'],
        quote_id=leg['quote_id'], status='won', source='offline-fixture') for leg in row['legs']])
    paint = []
    def check(draw, text, x, y, width, size, color, anchor='lm', *, stroke=1):
        bounds = draw.textbbox((x,y), text, font=four._face(size), anchor=anchor, stroke_width=stroke)
        paint.append((text,x,y,bounds))
        return real(draw,text,x,y,width,size,color,anchor,stroke=stroke)
    real = scalable._write
    with patch.object(scalable, '_write', side_effect=check):
        render('combo',row,now=NOW,settlement=grade)
    # The conservative full-size text bounds must not overlap, even if actual
    # rendering reduces the font size for a long label or high price.
    for leg,(x,y,width,step) in zip(row['legs'],scalable._slots(10)):
        odd = next(b for text,xx,yy,b in paint if xx==x+width-5 and yy==y+110)
        result = next(b for text,xx,yy,b in paint if text=='GEWONNEN' and xx==x+width-5 and yy==y+140)
        assert odd[3] < result[1]
        assert result[3] < y+step-5


def test_missing_or_modified_combo_stadium_never_falls_back(tmp_path):
    row = dict(ticket(3), combo_layout=scalable.LAYOUT_V2)
    fake = tmp_path/'modified.png'
    with patch.object(four, 'BRIGHT_MASTER', fake):
        with pytest.raises(FileNotFoundError):
            render('combo',row,now=NOW)
        fake.write_bytes(b'invalid png')
        with pytest.raises(ValueError, match='sha256_mismatch'):
            render('combo',row,now=NOW)
    # Even a pinned hash cannot authorize replacing the original crown.
    modified = tmp_path/'wrong-header.png'
    im = four._bright_canvas().convert('RGB')
    im.putpixel((0,0), (255,0,0))
    im.save(modified)
    with patch.object(four,'BRIGHT_MASTER',modified), patch.object(four,'BRIGHT_SHA256',sha256(modified.read_bytes()).hexdigest()):
        with pytest.raises(ValueError, match='masthead_mismatch'):
            render('combo',row,now=NOW)
