"""Offline layout/readback checks for new four-leg receipts and prior originals."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest

from netrattler_candidate_production import edit, render, send
import netrattler_combo_four_card as card
from test_netrattler_five_owner_dynamic_qa import NOW, one
from test_netrattler_production_formula_label import record_for


def four():
    row = record_for("combo")
    row["legs"].append(one("QA-4", 4))
    labels = ["BTTS YES", "OVER 2.5", "BTTS YES", "OVER 2.5"]
    for i, (leg, sel) in enumerate(zip(row["legs"], labels)):
        leg.update(selection=sel, market=("btts" if i % 2 == 0 else "over25"),
                   bookmaker="Pinnacle", bookmaker_odds=(1.78,1.79,1.8,1.81)[i],
                   quote_id=f"QA-NEW-{i}")
    return row


def test_receipt_selects_four_only_and_refreshes_same_photo():
    photos, pending, confirmed, edits = [], [], [], []
    cards = SimpleNamespace(_send_photo=lambda token, chat, caption, png, log:
                            (photos.append((chat, caption, png)), 29)[1],
                            _edit_photo=lambda token, chat, mid, png, log:
                            (edits.append((chat, mid, png)), True)[1])
    row = four()
    with patch.object(card, "_write", wraps=card._write) as paint:
        assert send(cards, "offline", "qa-room", "combo", row, now=NOW,
                    reserve=lambda s: pending.append(s) is None,
                    confirm=lambda s: confirmed.append(s) is None) == 29
    assert pending[0]["original"]["combo_layout"] == card.LAYOUT_V2
    assert "combo_layout" not in row
    labels = [call.args[1] for call in paint.call_args_list]
    assert labels.count("FORMELQUOTE") == 1
    assert "10,38" in labels and "AUSWERTUNG: OFFEN" not in labels
    for label in ("Beide treffen: Ja", "Über 2,5 Tore"):
        assert sum(c.args[1] == label and c.args[6] == card.WHITE and c.kwargs["stroke"] == 3
                   for c in paint.call_args_list) == 2
    assert [c.args[1] for c in paint.call_args_list if c.args[1].startswith("TEST ")] == [
        leg[k] for leg in row["legs"] for k in ("home", "away")]
    with Image.open(BytesIO(photos[0][2])) as img:
        assert img.size == (1122, 1402)
        img.verify()

    evidence = dict(verified=True, legs=[
        dict(fixture_id=leg["fixture_id"], quote_id=leg["quote_id"],
             status=("won", "lost", "void", "push")[i], source="offline-check")
        for i, leg in enumerate(row["legs"])
    ])
    exact = dict(row, combo_layout=card.LAYOUT_V2)
    assert edit(cards, "offline", confirmed[0], exact, evidence) is True
    assert (edits[0][0], edits[0][1]) == ("qa-room", 29)
    assert edits[0][2] != photos[0][2]
    with pytest.raises(ValueError):
        edit(cards, "offline", confirmed[0], row, evidence)


def test_old_layout_stays_and_malformed_new_payload_never_renders():
    with patch.object(card, "render_four_combo", wraps=card.render_four_combo) as new:
        assert render("combo", four(), now=NOW)
        assert render("combo", record_for("combo"), now=NOW)
        new.assert_not_called()
    marked = dict(four(), combo_layout=card.LAYOUT)
    with pytest.raises(ValueError):
        render("combo", dict(marked, combined_odds=10.38), now=NOW)
    with pytest.raises(ValueError):
        render("combo", dict(marked, preview_only=True), now=NOW)
    with pytest.raises(ValueError):
        render("combo", dict(marked, legs=marked["legs"][:-1]), now=NOW)
