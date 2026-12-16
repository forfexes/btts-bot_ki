"""Pinned NETRATTLER formula cards through the production receipt contract."""
from io import BytesIO
import math
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest

from netrattler_candidate_production import send, render
import netrattler_five_owner_dynamic_qa as owner
import netrattler_master_cards as master
import netrattler_combo_scalable_card as compact
from test_netrattler_five_owner_dynamic_qa import NOW, crest, one

FORMULA_LABEL = "FORMELQUOTE · KEINE BUCHMACHERQUOTE"


def record_for(family):
    legs = [one(f"QA-{i}", i) for i in (1, 2, 3)]
    if family == "builder":
        legs = [one("QA-1", 1) for _ in range(3)]
    for i, leg in enumerate(legs):
        leg.update(bookmaker="Pinnacle" if i % 2 else "Bet365",
                   quote_id=f"QA-QUOTE-{i}", bookmaker_odds=1.8+i/10)
    return dict(ticket_id="SANDBOX-FORMULA", formula_only=True,
                combined_odds_observed=False, legs=legs)


@pytest.mark.parametrize("family", ("combo", "builder", "cross_mix"))
def test_real_formula_renderer_and_mocked_receipt(family):
    row = record_for(family)
    states = []
    payloads = []

    def photo(_token, chat, _caption, png, _log):
        assert chat == "qa-chat"
        with Image.open(BytesIO(png)) as im:
            assert im.format == "PNG"
            im.verify()
        payloads.append(png)
        return 42

    with patch.object(owner, "_text", wraps=owner._text) as owned, \
         patch.object(master, "_text", wraps=master._text) as base, \
         patch.object(compact, "_write", wraps=compact._write) as compact_text:
        assert send(SimpleNamespace(_send_photo=photo), "qa-token", "qa-chat", family, row,
                    reserve=lambda state: states.append(("reserve", state)) is None,
                    confirm=lambda state: states.append(("confirm", state)) is None,
                    now=NOW) == 42
    assert [action for action, _ in states] == ["reserve", "confirm"]
    original = states[0][1]["original"]
    assert states[1][1]["message_id"] == 42
    assert original["formula_only"] is True and original["combined_odds_observed"] is False
    assert "combined_quote_id" not in original and "combined_odds" not in original
    assert [leg["quote_id"] for leg in original["legs"]] == [f"QA-QUOTE-{i}" for i in range(3)]
    labels = [str(c.args[1]) for c in owned.call_args_list] + [str(c.args[2]) for c in base.call_args_list]
    price = math.prod(item["bookmaker_odds"] for item in row["legs"])
    if family == "combo":
        labels = [str(c.args[1]) for c in compact_text.call_args_list]
        assert labels.count("FORMELQUOTE") == 1
        assert labels.count(f"{price:.2f}".replace(".", ",")) == 1
    else:
        compact_text.assert_not_called()
        assert any(FORMULA_LABEL in label for label in labels)
        assert any(f"{price:.2f}" in label for label in labels)
    assert not any(x in label for label in labels for x in ("ECHTE GESAMTQUOTE", "AUSZAHLUNG", "GEWINN", "ROI"))
    assert len(payloads) == 1

    for wrong in (dict(row, combined_quote_id="NOT-A-TICKET"), dict(row, combined_odds=8.1)):
        with pytest.raises(ValueError):
            render(family, wrong, now=NOW)


def test_cross_formula_product_above_real_bookmaker_range_is_still_indicative():
    row = record_for("cross_mix")
    for leg in row["legs"]:
        leg["bookmaker_odds"] = 12.0
    with patch.object(master, "_text", wraps=master._text) as drawn:
        render("cross_mix", row, now=NOW)
    labels = [c.args[2] for c in drawn.call_args_list]
    assert any(FORMULA_LABEL in text and "1728.00" in text for text in labels)


def test_legacy_cross_retains_observed_bookmaker_total_and_stays_offline():
    from netrattler_clean_card_renderer import render_cross_mix_qa

    row = record_for("cross_mix")
    row.update(formula_only=False, combined_odds_observed=True,
               combined_quote_id="QA-OBSERVED-BOOK-RECEIPT", combined_odds=4.42,
               bookmaker="Pinnacle", price_estimated=False,
               kickoff=row["legs"][0]["kickoff"],
               quote_observed_at=row["legs"][0]["quote_observed_at"])
    for leg in row["legs"]:
        leg["bookmaker"] = "Pinnacle"
    assert round(math.prod(x["bookmaker_odds"] for x in row["legs"]), 2) != 4.42
    with patch.object(owner, "_text", wraps=owner._text) as drawn:
        png = render_cross_mix_qa(row, now=NOW)
    with Image.open(BytesIO(png)) as image:
        assert image.format == "PNG"
        image.verify()
    labels = [str(c.args[1]) for c in drawn.call_args_list]
    assert any("ECHTE GESAMTQUOTE" in label for label in labels)
    assert any("@4.42" in label for label in labels)
    assert not any(FORMULA_LABEL in label or "BERECHNET" in label for label in labels)
    with pytest.raises(ValueError, match="combination prices are calculated from observed legs"):
        render_cross_mix_qa(row, now=NOW, production=True)
