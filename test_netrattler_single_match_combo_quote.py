"""Offline regression: a correlated single-game market is not a multi-ticket."""
from unittest.mock import patch

import pytest
import btts_bot as bot


def quote(outcomes, key="btts_and_totals", direct=None, market="combo"):
    tip = {"match": "TEST HOME vs TEST AWAY", "market": market,
           "tip": "BTTS + Over 2.5" if market == "combo" else "YES"}
    games = [{"home_team": "TEST HOME", "away_team": "TEST AWAY",
              "bookmakers": [{"key": "OFFLINE_BOOK",
                              "markets": [{"key": key, "outcomes": outcomes}]}]}]
    with patch.object(bot, "get_pinnacle_quote_for_market", return_value=direct) as lookup:
        selected = bot.get_bet365_quote_any_source(tip, games)
    lookup.assert_called_once_with("TEST HOME", "TEST AWAY", market)
    return selected


@pytest.mark.parametrize("outcome", [
    {"name": "Yes & Over 2.5"},
    {"name": " YES & OVER ", "point": 2.5},
    {"name": "yes and over 2.50", "point": "2.5"},
    {"name": "BTTS + Over 2.5"},
])
@pytest.mark.parametrize("key", [
    "btts_and_totals", "btts_over25", "both_teams_to_score_and_over_2_5",
])
def test_exact_outcome_is_retained(outcome, key):
    assert quote([dict(outcome, price=2.4)], key) == (2.4, "offline_book:odds_data")


@pytest.mark.parametrize("outcome", [
    {"name": "Yes & Over 3.5"},
    {"name": "Yes & Over 1.5"},
    {"name": "Yes & Over 25"},
    {"name": "Yes & Over"},
    {"name": "Yes & Over", "point": 3.5},
    {"name": "Yes & Over 2.5", "point": 3.5},
    {"name": "Yes & Over 3.5", "point": 2.5},
    {"name": "Yes & Over 2.5", "point": "unknown"},
    {"name": "Yes & Over 2.5", "point": float("nan")},
    {"name": "Yes & Under 2.5"},
    {"name": "No & Over 2.5"},
    {"name": "Yes 2.5"},
    {"name": "Yes & Over 2.5 first half"},
    {"name": "BTTS + Over 2.5 + Home Win"},
    {"name": "Not Yes & Over 2.5"},
    {"name": "Yes & Over 2.5 / Yes & Over 3.5"},
])
def test_wrong_or_ambiguous_outcome_never_outbids_exact_quote(outcome):
    offered = dict(outcome, price=8.0)
    assert quote([offered]) == (None, "none")
    assert quote([{"name": "Yes & Over 2.5", "price": 2.4}, offered]) == (
        2.4, "offline_book:odds_data")
    assert quote([offered], direct=2.1) == (2.1, "pinnacle")


def test_plain_legs_are_not_a_combined_quote_and_plain_paths_are_unchanged():
    assert quote([{"name": "Yes", "price": 1.9}], key="btts") == (None, "none")
    assert quote([{"name": "Over", "point": 2.5, "price": 1.8}], key="totals") == (None, "none")
    assert quote([{"name": "Yes", "price": 1.9}], key="btts", market="btts") == (
        1.9, "offline_book:odds_data")
    assert quote([{"name": "Over", "point": 2.5, "price": 1.8}], key="totals", market="over25") == (
        1.8, "offline_book:odds_data")
