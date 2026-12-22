"""Regression for live runs #1860/#1848 through the real Combo entrypoints (offline).

#1860: every Pinnacle-valued leg had a real API-Football receipt, but the
receipt switched to Bet365's lower price, so the unchanged value gate dropped
all of them (0 eligible). #1848: four eligible legs from only two fixtures must
stay blocked as fixture_identity_conflict.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import netrattler_apif_corner_quotes as apif
import netrattler_builder_guard as guard
from netrattler_apif_match_quotes import attach_receipt
from netrattler_candidate_dispatch import combo_leg_has_source_proof

CLOCK = datetime.now(timezone.utc)
KO = CLOCK + timedelta(hours=3)
DAY = KO.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()


def _book(bid, name, price):
    return {"id": bid, "name": name, "bets": [
        {"id": 8, "name": "Both Teams Score", "values": [{"value": "Yes", "odd": str(price)}]},
        {"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": str(price)}]}]}


@pytest.fixture
def market(monkeypatch):
    fixtures = [{"fixture": {"id": 100 + i, "date": KO.isoformat(), "status": {"short": "NS"}},
                 "teams": {"home": {"id": 10 * i, "name": f"Alpha{i} FC"},
                           "away": {"id": 10 * i + 1, "name": f"Beta{i} FC"}}} for i in (1, 2, 3)]
    monkeypatch.setattr(apif, "_fixtures", lambda day: fixtures)
    cache = {}
    monkeypatch.setattr(apif, "_ODDS_CACHE", cache)
    monkeypatch.setattr(apif, "_get", lambda *a, **k: pytest.fail("no network in tests"))

    def prices(fid, **books):
        ids = {"bet365": (8, "Bet365"), "pinnacle": (4, "Pinnacle"), "unibet": (16, "Unibet")}
        cache[fid] = [{"fixture": {"id": fid}, "update": (CLOCK - timedelta(minutes=5)).isoformat(),
                       "bookmakers": [_book(*ids[k], v) for k, v in books.items()]}]
    return prices


def leg(i, kind="btts", p=60, q=1.80, source="pinnacle"):
    return {"match": f"Alpha{i} FC vs Beta{i} FC", "market": kind, "tip": "YES", "selection": "YES",
            "probability": p, "odds": q, "oddsYes": q, "_source": source, "date": DAY,
            "_combo_leg_only": True}


@pytest.fixture
def combos(monkeypatch):
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.delenv("NETRATTLER_COMBO_ALLOW_UNFILTERED_FALLBACK", raising=False)
    monkeypatch.setattr(guard, "_player_prop_combo_candidates", lambda bot: [])
    logs = []
    bot = SimpleNamespace(log=logs.append,
                          _multi_combo_allowed_markets=lambda: {"1x2", "over25", "corners", "btts"},
                          generate_multi_combo_bets=lambda rows, num_tips: (
                              {"tips": list(rows)} if len(rows) >= num_tips else None))
    guard._install_multi_combo_guard(bot)
    return bot.generate_multi_combo_bets, logs


def test_receipt_keeps_the_ranked_bookmakers_observed_price(market):
    market(101, bet365=1.60, pinnacle=1.80)
    row = attach_receipt(leg(1), now=CLOCK)
    assert (row["bookmaker"], row["odds"], row["oddsYes"]) == ("Pinnacle", 1.8, 1.8)
    assert row["fixture_id"] == "101" and row["quote_id"].startswith("101:4:8:")
    assert combo_leg_has_source_proof(row, now=CLOCK, target_date=DAY)


def test_without_the_origin_book_preference_order_and_real_price_still_apply(market):
    market(101, bet365=1.60, unibet=1.95)
    row = attach_receipt(leg(1), now=CLOCK)
    assert (row["bookmaker"], row["odds"]) == ("Bet365", 1.6)  # no price shopping


def test_three_independent_proven_legs_form_a_ticket(market, combos):
    select, logs = combos
    for i in (1, 2, 3):
        market(100 + i, bet365=1.60, pinnacle=1.80)
    result = select([leg(i) for i in (1, 2, 3)], 3, target_date=DAY)
    assert result, logs
    tips = result["tips"]
    assert len({t["fixture_id"] for t in tips}) == 3
    assert all(t["bookmaker"] == "Pinnacle" and t["odds"] == 1.8 and t["quote_id"] for t in tips)
    assert any("independent_fixtures=3" in line for line in logs)


def test_value_gate_unchanged_when_the_only_real_price_has_no_value(market, combos):
    select, logs = combos
    for i in (1, 2, 3):
        market(100 + i, bet365=1.60)  # origin book absent: real Bet365 price, p=0.60 < 1/1.60
    assert select([leg(i) for i in (1, 2, 3)], 3, target_date=DAY) is None
    assert any("probability_not_above_implied=3" in line for line in logs), logs
    assert "COMBO_RANKING: 0 eligible selections for 3 legs" in logs


def test_two_fixtures_stay_blocked_as_identity_conflict(market, combos):
    select, logs = combos
    for i in (1, 2):
        market(100 + i, pinnacle=1.80)
    rows = [leg(1, "btts", 62), leg(1, "over25", 62), leg(2, "btts", 62), leg(2, "over25", 62)]
    assert select(rows, 3, target_date=DAY) is None
    assert any("eligible=4 independent_fixtures=2" in line for line in logs)
    assert any("fixture_identity_conflict=4" in line for line in logs), logs


def test_unproven_leg_never_fills_the_third_slot(market, combos):
    select, logs = combos
    for i in (1, 2):
        market(100 + i, pinnacle=1.80)
    apif._ODDS_CACHE[103] = []  # fixture exists, but no observed quote -> no receipt
    rows = [leg(1), leg(2), leg(3)]
    assert select(rows, 3, target_date=DAY) is None
    assert any("COMBO_SOURCE_PROOF: 1 excluded" in line for line in logs), logs
