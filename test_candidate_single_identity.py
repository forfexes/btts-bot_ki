"""Einzelkarten: tips speichert keine fixture_id/quote_id; die Auswertung darf trotzdem nur
dieselbe Auswahl mit demselben Provider-Spiel auf die Originalkarte schreiben."""
import pytest
import netrattler_candidate_dispatch as d

ORIGINAL = {"match": "Crystal Palace vs Manchester United", "market": "corners", "tip": "Over 9.5 Ecken",
            "fixture_id": "1557510", "quote_id": "1557510:1x_22bet:corners:over:9.5"}


def settled(fixture="1557510", **payload):
    data = {k: ORIGINAL[k] for k in ("match", "market", "tip")}
    data.update(payload)
    return {"tip_payload": data, "status": "win", "reason": "Corners 10",
            "raw": {"strict_match": True, "result_source": "apifootball_settlement",
                    "result_fixture_id": fixture}}


def test_single_card_takes_identity_from_same_original():
    got = d.settlement_evidence({"original": ORIGINAL}, settled())
    assert got["legs"][0]["status"] == "won" and got["legs"][0]["quote_id"] == ORIGINAL["quote_id"]


@pytest.mark.parametrize("row", [settled(fixture="999"), settled(tip="Over 10.5 Ecken"),
                                 settled(match="Other vs Team"), settled(market="btts")])
def test_other_fixture_or_selection_is_rejected(row):
    with pytest.raises(ValueError):
        d.settlement_evidence({"original": ORIGINAL}, row)
