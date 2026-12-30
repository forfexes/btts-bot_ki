"""Exercise the whole settlement-to-photo route without network or artwork."""
from datetime import date
from unittest.mock import Mock

import pytest

import netrattler_card_only_results as co
import netrattler_settlement_v16_final as settlement
import netrattler_stats_match_cards as cards

DAY = "2026-12-24"
MATCH = "Home vs Away"


def card(chat, msg, pick="1"):
    tip = dict(match=MATCH, date=DAY, tip=pick, odds=2.1, card_template_version="approved")
    return dict(card_id=f"{chat}_{msg}", chat_id=chat, message_id=msg,
                match=MATCH, card_date=DAY, entries=[["1x2", tip]])


@pytest.fixture
def edits(monkeypatch):
    import netrattler_stadium_portrait as portrait
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    monkeypatch.setenv("ENABLE_RESULT_IN_CARD", "true")
    monkeypatch.setattr(portrait, "master_ready", lambda: True)
    monkeypatch.setattr(portrait, "can_edit_regular_layout", lambda m, v: v == "approved")
    monkeypatch.setattr(settlement, "TG_TOKEN", "test")
    monkeypatch.setattr(cards, "_sb", lambda: ("https://example.invalid/netrattler_match_cards", {}))
    monkeypatch.setattr(cards, "_crest_cache_load", lambda: None)
    records = [card("-10", 21), card("-20", 21), card("-10", 22, "2")]
    monkeypatch.setattr(cards.requests, "get", lambda *a, **k: Mock(ok=True, json=lambda: records))
    monkeypatch.setattr(cards.requests, "patch", Mock())
    monkeypatch.setattr(cards.requests, "post", Mock())
    monkeypatch.setattr(cards.time, "sleep", lambda _: None)
    monkeypatch.setattr(cards, "render_card", lambda *a: b"test")
    seen = []
    monkeypatch.setattr(cards, "_edit_photo", lambda token, chat, msg, *a, **k:
                        seen.append((chat, msg)) or True)
    return seen


def row():
    return dict(status="win", tip_date=DAY, market_group="1x2", result_home=2, result_away=0,
                tip_payload=dict(match=MATCH, market="1x2", tip="1", telegram_chat_id="-10",
                                 telegram_msg_id=21))


def test_only_exact_original_receives_result(edits):
    settlement.send_result_cards([row()])
    assert edits == [("-10", 21)]


@pytest.mark.parametrize("changes", [
    {"telegram_chat_id": "-20"}, {"telegram_msg_id": 22},
])
def test_conflicting_receipts_never_retarget(edits, changes):
    settlement.send_result_cards([{**row(), **changes}])
    assert not edits


@pytest.mark.parametrize("field,value", [
    ("telegram_chat_id", None), ("telegram_msg_id", None), ("telegram_msg_id", 0),
    ("telegram_msg_id", 22),  # same fixture, different selection
])
def test_invalid_or_mismatched_target_is_not_broadcast(edits, field, value):
    item = row()
    item["tip_payload"][field] = value
    settlement.send_result_cards([item])
    assert not edits


def test_independent_cards_not_collapsed_or_redirected(edits):
    originals = [card("-10", 21), card("-20", 21)]
    tips = co.open_card_tips(originals, set(), date(2026, 12, 25))
    rows = co.settle_card_tips(tips, [], lambda *_: {"home_score": 2, "away_score": 0},
                               settlement.settle_score_market)
    assert len(rows) == 2
    settlement.send_result_cards(rows)
    assert edits == [("-10", 21), ("-20", 21)]


def test_unproven_line_and_wrong_match_are_not_graded():
    wrong_line = card("-10", 1)
    wrong_line["entries"] = [["over25", {"tip": "Over 3.5"}]]
    different = card("-10", 2)
    different["entries"][0][1]["match"] = "Away vs Home"
    assert co.open_card_tips([wrong_line, different], set(), date(2026, 12, 25)) == []


@pytest.mark.parametrize("override", [
    {"tip_date": ""}, {"tip_date": "2026-12-23"},
    {"tip_payload": {**row()["tip_payload"], "telegram_chat_id": None, "telegram_msg_id": None}},
])
def test_missing_identity_or_wrong_day_never_falls_back_to_fixture(edits, override):
    settlement.send_result_cards([{**row(), **override}])
    assert not edits


def test_conflicting_outcomes_on_same_original_are_withheld(edits):
    settlement.send_result_cards([row(), {**row(), "status": "loss"}])
    assert not edits
