"""Original cards use the fixture's Swiss day, not the evening batch day."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
import pytest
import netrattler_strict_delivery as strict


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _tip(**extra):
    return {"match": "QA Home vs QA Away", "bookmaker": "Pinnacle",
            "oddsYes": 2.45, "_kickoff": "2099-12-07T00:00:00Z", **extra}


def _window():
    return _time("2099-12-06T19:00:00Z"), _time("2099-12-07T11:00:00Z")


def test_real_transport_records_the_next_swiss_day_inside_evening_window():
    row = _tip(commence_time="2099-12-07T01:00:00+01:00")
    day = strict.regular_tip_day(row, "2099-12-06", _window())
    assert day.isoformat() == "2099-12-07"
    cards = Mock()
    cards.render_card.return_value = b"mock original png"
    cards._send_photo.return_value = 999
    with patch.object(strict, "verified_regular_payload", return_value=True):
        assert strict.send_regular(cards, "OFFLINE", "OFFLINE", "btts", row, day) == 999
    entries, rendered_day = cards.render_card.call_args.args
    assert rendered_day == day and entries[0][1]["oddsYes"] == 2.45
    assert cards.save_card.call_args.args[:4] == ("OFFLINE", 999, entries, day)


@pytest.mark.parametrize("kickoff,windows", [
    ("2099-12-07T11:00:00Z", _window()), # exclusive end
    ("2099-12-05T23:00:00+01:00", _window()), # previous Swiss day
    ("2099-12-07T00:00:00Z", None), # no explicit window
    ("2099-12-07T00:00:00", _window()), # no timezone
    ("2099-12-08T00:00:00Z", _window()),
])
def test_unverified_or_outside_window_is_rejected(kickoff, windows):
    with pytest.raises(ValueError):
        strict.regular_tip_day(_tip(_kickoff=kickoff), "2099-12-06", windows)


def test_conflicting_offsets_do_not_resolve_to_any_day():
    with pytest.raises(ValueError, match="contradictory"):
        strict.regular_tip_day(_tip(kickoff_utc="2099-12-07T00:30:00Z"), "2099-12-06", _window())


def test_existing_same_day_valid_when_no_window_is_provided():
    day = strict.regular_tip_day(_tip(_kickoff="2099-12-06T22:00:00Z"), "2099-12-06")
    assert day.isoformat() == "2099-12-06"


def test_batch_passes_selected_window_and_uses_same_day_for_dedup_send_and_storage():
    code = Path("btts_bot.py").read_text()
    tree = ast.parse(code)
    sender = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "send_top_tips"][-1]
    code = ast.get_source_segment(code, sender)
    for snippet in ("prefetch_sent_tips_for_date(tip_day)", "is_valid_tip(r, tip_day)",
                    "is_duplicate_tip(match_name, market_id, tip_day)",
                    "tip_day, log)", "mark_tip_sent(match_name, market_id, tip_day)",
                    '"date": str(tip_day)', 'f"{market_id}_{tip_day}_'):
        assert snippet in code
    assert any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
               and n.func.id == "send_top_tips" and any(k.arg == "regular_window"
               and ast.unparse(k.value) == "(_win_start_utc, _win_end_utc)" for k in n.keywords)
               for n in ast.walk(tree))
