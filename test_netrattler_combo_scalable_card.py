"""All new NETRATTLER Combo sizes through the offline production entrypoint."""
from io import BytesIO
from math import prod
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest

from netrattler_candidate_production import edit, render, send
import netrattler_combo_four_card as four
import netrattler_combo_scalable_card as card
from test_netrattler_five_owner_dynamic_qa import NOW, one


def ticket(count):
    legs = []
    for i in range(count):
        leg = one(f"QA-{i}", i)
        leg.update(bookmaker="Pinnacle", bookmaker_odds=1.45 + i / 100,
                   market="btts", selection="BTTS YES")
        legs.append(leg)
    return dict(ticket_id="QA-COMBO", formula_only=True, legs=legs)


@pytest.mark.parametrize("count", range(2, 11))
def test_exact_size_render_send_and_layout_snapshot(count):
    row = ticket(count)
    photos, receipts = [], []
    cards = SimpleNamespace(_send_photo=lambda token, chat, caption, png, log:
                            (photos.append((chat, caption, png)), 31)[1])
    with patch.object(card, "_write", wraps=card._write) as write:
        assert send(cards, "offline", "qa-chat", "combo", row, now=NOW,
                    reserve=lambda _: True, confirm=lambda state: receipts.append(state) is None) == 31
    assert receipts[0]["original"]["combo_layout"] == (four.LAYOUT if count == 4 else card.LAYOUT)
    assert "combo_layout" not in row
    assert len(photos) == 1
    with Image.open(BytesIO(photos[0][2])) as img:
        assert img.size == (1122, 1402)
        img.verify()
    if count != 4:
        labels = [c.args[1] for c in write.call_args_list]
        assert labels.count("FORMELQUOTE") == 1
        assert labels.count("Beide treffen: Ja") == count
        assert [x for x in labels if x.startswith("TEST ")] == [
            leg[key] for leg in row["legs"] for key in ("home", "away")]
        assert f'{prod(leg["bookmaker_odds"] for leg in row["legs"]):.2f}'.replace(".", ",") in labels
        slots = card._slots(count)
        assert len({x for x, _, _, _ in slots}) == (1 if count <= 3 else 2)
        assert all(x + w <= 1122 and y+h < 1160 for x,y,w,h in slots)
    else:
        write.assert_not_called()
        assert photos[0][2] == render("combo", dict(row, combo_layout=four.LAYOUT), now=NOW)


def test_settlement_stays_on_exact_original_and_requires_all_ten_leg_receipts():
    row = ticket(10)
    snapshots, updates = [], []
    cards = SimpleNamespace(_send_photo=lambda *_: 51,
                            _edit_photo=lambda _, chat, mid, png, log:
                            (updates.append((chat, mid, png)), True)[1])
    assert send(cards, "offline", "qa-chat", "combo", row, now=NOW, reserve=lambda _: True,
                confirm=lambda state: snapshots.append(state) is None) == 51
    saved = dict(row, combo_layout=card.LAYOUT)
    settled = {"verified": True, "legs": [
        {"fixture_id": leg["fixture_id"], "quote_id": leg["quote_id"],
         "status": "lost" if i % 2 else "won", "source": "offline-fixture"}
        for i, leg in enumerate(row["legs"])]}
    with pytest.raises(ValueError):
        edit(cards, "offline", snapshots[0], saved, dict(settled, legs=settled["legs"][:-1]))
    assert not updates
    assert edit(cards, "offline", snapshots[0], saved, settled)
    assert updates[0][:2] == ("qa-chat", 51)
    with patch.object(card, "render_scalable_combo", wraps=card.render_scalable_combo) as new:
        assert render("combo", row, now=NOW)  # old receipt uses old layout
        new.assert_not_called()
