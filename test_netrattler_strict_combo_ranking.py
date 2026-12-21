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


def test_strict_combo_checks_alternative_with_same_final_ev_gate(monkeypatch):
    # Execute the effective (last) original function from btts_bot.py, without
    # importing its unrelated production startup or contacting any provider.
    import ast
    import os
    from pathlib import Path
    import netrattler_apif_match_quotes as quotes

    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setenv("NETRATTLER_COMBO_ALLOW_UNFILTERED_FALLBACK", "0")
    monkeypatch.setenv("NETRATTLER_MULTI_COMBO_MARKETS", "btts,over25,corners")
    monkeypatch.setenv("NETRATTLER_COMBO_LEG_SHRINK_PP", "8")
    monkeypatch.setenv("NETRATTLER_COMBO_MIN_EV", "1.08")
    monkeypatch.setenv("NETRATTLER_MULTI_COMBO_MAX_TOTAL_ODDS", "40")
    monkeypatch.setenv("NETRATTLER_COMBO_BLOCK_GROUPS", "")
    monkeypatch.setattr(guard, "_player_prop_combo_candidates", lambda _: [])
    monkeypatch.setattr(quotes, "attach_receipt", lambda row, **_: row)
    file = Path(__file__).with_name("btts_bot.py")
    tree = ast.parse(file.read_text())
    names = {"generate_multi_combo_bets", "_is_combo_prop_leg", "_multi_combo_allowed_markets"}
    definitions = {node.name: node for node in tree.body
                   if isinstance(node, ast.FunctionDef) and node.name in names}
    assert names == definitions.keys()
    namespace = {"env": os.environ.get, "normalize_team_name": str.casefold,
                 "_COMBO_MAIN_MARKETS": {"btts", "over25", "corners"}}
    exec(compile(ast.Module(body=list(definitions.values()), type_ignores=[]),
                 str(file), "exec"), namespace)
    original = namespace["generate_multi_combo_bets"]
    log = []
    bot = SimpleNamespace(log=log.append, generate_multi_combo_bets=original,
                          _multi_combo_allowed_markets=namespace["_multi_combo_allowed_markets"])
    guard._install_multi_combo_guard(bot)
    clock = datetime.now(timezone.utc)
    base = [dict(_row(1, clock), odds=1.50, probability=75),
            dict(_row(2, clock), odds=1.45, probability=77),
            dict(_row(3, clock), market="corners", odds=1.45, probability=76)]
    alternative = dict(_row(4, clock), market="btts", odds=2.15, probability=63)
    no_receipt = dict(_row(5, clock), odds=4.0, probability=94, quote_id="")
    wrong_day = dict(_row(6, clock), odds=4.0, probability=95,
                     kickoff=clock + timedelta(days=1, minutes=10))
    duplicate_fixture = dict(_row(7, clock), fixture_id="F4", odds=3.0, probability=59)
    target = base[0]["kickoff"].astimezone(ZoneInfo("Europe/Zurich")).date()
    assert original(base) is None  # The probability shrink is material.
    assert bot.generate_multi_combo_bets(base, target_date=target) is None
    assert "model_ev_after_shrink=" in log[-1]
    assert "exhaustive search" in log[-1]
    assert "Sandbox " not in log[-1] and "Q1" not in log[-1]
    seven = [dict(_row(i, clock), odds=1.50, probability=72) for i in range(10, 17)]
    assert bot.generate_multi_combo_bets(seven, target_date=target) is None
    import re
    diagnostic = log[-1]
    assert "7 eligible selections" in diagnostic and "exhaustive search" in diagnostic
    counts = re.search(r"attempts=(\d+); reject_reasons=\[model_ev_after_shrink=(\d+)\]", diagnostic)
    assert counts and int(counts[1]) == int(counts[2]) >= 35
    assert "Sandbox" not in diagnostic and "Q10" not in diagnostic
    result = bot.generate_multi_combo_bets(
        [*base, alternative, no_receipt, wrong_day], target_date=target,
    )
    assert result and publishable_combo(result)
    assert {row["quote_id"] for row in result["tips"]} == {"Q1", "Q2", "Q4"}
    assert not result["combined_odds_observed"]
    assert result["total_odds"] <= 40
    with_alias = bot.generate_multi_combo_bets(
        [*base, alternative, duplicate_fixture], target_date=target,
    )
    assert with_alias and len({row["fixture_id"] for row in with_alias["tips"]}) == 3
    assert any("verified alternative accepted" in msg for msg in log)

    # Every old greedy order misses the only feasible ticket here. The cheap
    # pair looks attractive before probability shrink; the high-priced corner
    # crowds the middle-priced legs out under the combined-odds cap.
    monkeypatch.setenv("NETRATTLER_MULTI_COMBO_MAX_TOTAL_ODDS", "25")
    cheap = [dict(_row(1, clock), odds=1.45, probability=70),
             dict(_row(2, clock), odds=1.45, probability=70)]
    corner = dict(_row(3, clock), market="corners", selection="Over 8.5",
                  line=8.5, odds=6.0, probability=29.5)
    middle = [dict(_row(i, clock), odds=2.90, probability=52) for i in (4, 5, 6)]
    assert original([*cheap, corner]) is None
    assert original(middle) and publishable_combo(original(middle))
    result = bot.generate_multi_combo_bets([*cheap, corner, *middle], target_date=target)
    assert result and publishable_combo(result)
    assert {row["quote_id"] for row in result["tips"]} == {"Q4", "Q5", "Q6"}
    assert any("verified small-pool alternative accepted" in msg for msg in log)
    assert bot.generate_multi_combo_bets([*cheap, corner, *middle[:1]], target_date=target) is None
    assert "exhaustive search" in log[-1]
    assert "model_ev_after_shrink=" in log[-1]
    assert "wrapper_total_odds_cap=" in log[-1]
    assert "Sandbox " not in log[-1] and "Q1" not in log[-1]

