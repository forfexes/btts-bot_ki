"""Offline regression through strict Combo selection and photo dispatch."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from PIL import Image
import pytest

import netrattler_builder_guard as guard
import netrattler_candidate_dispatch as dispatch
from netrattler_combo_quote_guard import publishable_combo
from test_netrattler_five_owner_dynamic_qa import crest


def _row(i, clock, **kw):
    return {
        "match": f"Sandbox Home {i} vs Sandbox Away {i}",
        "fixture_id": f"F{i}", "home_id": f"H{i}", "away_id": f"A{i}",
        "quote_id": f"Q{i}", "quote_observed": True, "price_estimated": False,
        "quote_observed_at": clock - timedelta(seconds=25),
        "kickoff": clock + timedelta(minutes=10),
        "bookmaker": "pinnacle", "odds": 2.05, "probability": 77 - i,
        "market": "btts" if i == 1 else "over25", "selection": "YES",
        **kw,
    }


@pytest.fixture
def select(monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setenv("NETRATTLER_COMBO_ALLOW_UNFILTERED_FALLBACK", "1")
    monkeypatch.setattr(guard, "_player_prop_combo_candidates", lambda _: [])
    bot = SimpleNamespace(log=lambda *_: None,
                          generate_multi_combo_bets=lambda rows, num_tips: (
                              {"tips": rows} if len(rows) >= num_tips else None))
    guard._install_multi_combo_guard(bot)
    return bot.generate_multi_combo_bets


def test_missing_proof_cannot_displace_supported_exact_duplicate(select, monkeypatch):
    clock = datetime.now(timezone.utc)
    good = [_row(i, clock) for i in (1, 2, 3)]
    naked_pinnacle = dict(good[0], odds=3.10, probability=96, quote_observed=None)
    stale = _row(4, clock, probability=99, quote_observed_at=clock - timedelta(minutes=721))
    wrong_day = dict(_row(9, clock), kickoff=clock + timedelta(days=1, minutes=10), probability=98)
    fixture_day = good[0]["kickoff"].astimezone(ZoneInfo("Europe/Zurich")).date()
    result = select([naked_pinnacle, stale, wrong_day, *good], target_date=fixture_day)
    assert result and publishable_combo(result)
    assert {(x["quote_id"], x["odds"]) for x in result["tips"]} == {
        ("Q1", 2.05), ("Q2", 2.05), ("Q3", 2.05)
    }
    date = good[0]["kickoff"].astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()

    def badge(team):
        im = crest((255, 40, 58, 255) if "Home" in team else (31, 202, 244, 255))
        buf = BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    states = []
    mock_ledger = SimpleNamespace(
        reserve=lambda state: states.append(("reserve", state)) is None,
        confirm=lambda state: states.append(("confirm", state)) is None,
    )
    monkeypatch.setattr(dispatch, "Ledger", lambda _: mock_ledger)
    cards = SimpleNamespace(_badge_bytes=badge, _telegram_card_caption=lambda x: x)
    uploads = []
    def post(url, *, data, files, timeout):
        assert url == "https://api.telegram.org/botfake/sendPhoto"
        assert data["chat_id"] == "123"
        with Image.open(BytesIO(files["photo"][1])) as output:
            assert output.format == "PNG"
            output.verify()
        uploads.append(files["photo"][1])
        return SimpleNamespace(ok=True, json=lambda: {"ok": True,
                               "result": {"chat": {"id": 123}, "message_id": 17}})

    monkeypatch.setattr(dispatch.requests, "post", post)
    events = []
    assert dispatch.send_combo(cards, "fake", "123", result, "SANDBOX-KEY",
                               date, events.append) == 17, events
    assert len(uploads) == 1
    assert [kind for kind, _ in states] == ["reserve", "confirm"]
    assert states[-1][1]["message_id"] == 17
    original = states[0][1]["original"]
    assert original["formula_only"] and not original["combined_odds_observed"]
    assert {x["quote_id"] for x in original["legs"]} == {"Q1", "Q2", "Q3"}


def test_no_fallback_with_fewer_than_three_proven_rows(select):
    clock = datetime.now(timezone.utc)
    inputs = [_row(1, clock), _row(2, clock),
              _row(3, clock, quote_id=None), _row(4, clock, price_estimated=True),
              _row(5, clock, bookmaker="ESPN"), _row(6, clock, kickoff=clock)]
    assert select(inputs) is None

def test_wrong_swiss_fixture_day_filtered_before_combo_ranking(select, monkeypatch):
    import netrattler_apif_match_quotes as quotes
    monkeypatch.setattr(quotes, "attach_receipt", lambda row, **_: row)
    # Keep all prices fresh, but choose the fixture day explicitly.
    clock = datetime.now(timezone.utc)
    future = clock + timedelta(days=1, minutes=10)
    wrong = dict(_row(1, clock), kickoff=future, probability=98)
    good = [_row(i, clock) for i in (2, 3, 4)]
    target = good[0]["kickoff"].astimezone(ZoneInfo("Europe/Zurich")).date()
    result = select([wrong, *good], target_date=target)
    assert result and {tip["quote_id"] for tip in result["tips"]} == {"Q2", "Q3", "Q4"}

def test_anytime_supplement_retains_only_exact_observed_receipts(monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    clock = datetime.now(timezone.utc)
    valid = dict(_row(1, clock), player="Verified Player", player_id="P1",
                 player_team_id="H1", team="Sandbox Home 1", category="score",
                 market="Anytime Goalscorer", line=0.5, source="pinnacle")
    alternatives = [
        {"category": "first_scorer", "market": "First Goalscorer"},
        {"category": "last_scorer", "market": "Last Goalscorer"},
        {"market": "Anytime Goalscorer in First Half"},
        {"market": "To Score 2+"}, {"line": 1.5}, {"direction": "under"},
        {"quote_id": ""}, {"quote_observed": False}, {"price_estimated": True},
        {"player_id": ""}, {"player_team_id": "unrelated"},
        {"category": "shots", "market": "Shots Over 0.5"},
    ]
    bot = SimpleNamespace(_NTR_BUILDER_PROP_POOL=[valid] + [dict(valid, **x) for x in alternatives])
    result = guard._player_prop_combo_candidates(bot)
    assert len(result) == 1
    selected = result[0]
    assert selected["market"] == "scorer" and selected["team"] == valid["team"]
    for field in dispatch.RECEIPT_FIELDS:
        if field in valid:
            assert selected[field] == valid[field]
    assert dispatch.combo_leg_has_source_proof(selected, now=clock)
