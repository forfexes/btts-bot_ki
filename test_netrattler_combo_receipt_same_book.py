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


# --- Review of a5ad8fe5: book identity, identity rebinding, stale metrics ---

def test_book_labels_are_exact_canonical_not_substrings(market):
    market(101, bet365=1.60, pinnacle=1.80, unibet=1.95)
    for label in ("pin", "un", "pinnacle_direct", "pinnacle sports", "", "bookmaker"):
        row = attach_receipt(leg(1, source=label), now=CLOCK)
        assert (row["bookmaker"], row["odds"], row["receipt_same_book"]) == ("Bet365", 1.6, False), label
    for label in ("pinnacle", " Pinnacle ", "PINNACLE"):
        row = attach_receipt(leg(1, source=label), now=CLOCK)
        assert (row["bookmaker"], row["odds"], row["receipt_same_book"]) == ("Pinnacle", 1.8, True), label


def test_conflicting_bookmaker_and_source_labels_are_not_the_same_book(market):
    market(101, bet365=1.60, pinnacle=1.80)
    row = attach_receipt(dict(leg(1), bookmaker="Unibet"), now=CLOCK)
    assert row["receipt_same_book"] is False and row["bookmaker"] == "Bet365"


def test_pinnacle_name_with_foreign_book_id_is_not_canonical(market, monkeypatch):
    market(101, bet365=1.60)
    apif._ODDS_CACHE[101][0]["bookmakers"].append(_book(99, "Pinnacle", 1.80))
    row = attach_receipt(leg(1), now=CLOCK)
    assert (row["bookmaker"], row["receipt_same_book"]) == ("Bet365", False)


def test_existing_apif_identity_is_never_rebound(market):
    market(101, pinnacle=1.80)
    stated = dict(leg(1), fixture_id="999", home_id="9", away_id="8", fixture_provider="api-football",
                  kickoff=(KO + timedelta(hours=1)).isoformat())
    assert attach_receipt(stated, now=CLOCK) == stated
    for key, value in (("fixture_id", "999"), ("home_id", "9"), ("away_id", "8"),
                       ("kickoff", (KO + timedelta(hours=1)).isoformat())):
        conflict = dict(leg(1), fixture_provider="api-football", **{key: value})
        assert attach_receipt(conflict, now=CLOCK) == conflict, key


def test_foreign_or_unstated_namespace_is_not_compared_or_rebound(market):
    market(101, pinnacle=1.80)
    for provider in ("espn", "fotmob", None):
        row = dict(leg(1), fixture_id="101", home_id="10", away_id="11")
        if provider:
            row["fixture_provider"] = provider
        assert attach_receipt(row, now=CLOCK) == row, provider


def test_matching_apif_identity_receives_receipt(market):
    market(101, pinnacle=1.80)
    row = dict(leg(1), fixture_id="101", home_id="10", away_id="11",
               fixture_provider="api-football", kickoff=KO.isoformat())
    out = attach_receipt(row, now=CLOCK)
    assert out["quote_id"] and (out["fixture_id"], out["home_id"], out["away_id"]) == ("101", "10", "11")


@pytest.mark.parametrize("new_price", [1.6, 1.9])
def test_price_dependent_metrics_follow_the_receipted_quote(market, new_price):
    market(101, bet365=new_price)
    stale = dict(leg(1, p=60, q=1.80), edge=0.04444, edge_pct=4.444, ev=0.08, ev_pct=8.0)
    out = attach_receipt(stale, now=CLOCK)
    assert out["odds"] == new_price and out["probability"] == 60
    assert out["edge_pct"] == round((0.60 - 1 / new_price) * 100, 2)
    assert out["edge"] == round(0.60 - 1 / new_price, 6)
    assert "ev" not in out and "ev_pct" not in out


def test_unparseable_probability_drops_stale_metrics(market):
    market(101, bet365=1.6)
    stale = dict(leg(1), probability="n/a", edge_pct=4.444, edge=0.04444)
    out = attach_receipt(stale, now=CLOCK)
    assert "edge_pct" not in out and "edge" not in out


def test_rebinding_conflict_blocks_the_leg_from_combos(market, combos):
    select, logs = combos
    for i in (1, 2, 3):
        market(100 + i, pinnacle=1.80)
    rows = [leg(1), leg(2), dict(leg(3), fixture_id="999", fixture_provider="api-football")]
    assert select(rows, 3, target_date=DAY) is None
    assert any("COMBO_SOURCE_PROOF: 1 excluded" in line for line in logs), logs


# --- Review of 36e69af0: kickoff without ids, strict provider ids ---

@pytest.mark.parametrize("stated", [
    (KO + timedelta(hours=1)).isoformat(), "invalid", "2026-13-40T99:00:00+00:00",
    KO.replace(tzinfo=None).isoformat(),  # naive: not an absolute time
])
def test_any_stated_conflicting_or_malformed_kickoff_gets_no_receipt(market, stated):
    market(101, pinnacle=1.80)
    row = dict(leg(1), kickoff=stated)  # no provider, no ids
    assert attach_receipt(row, now=CLOCK) == row


def test_same_instant_with_other_offset_is_accepted(market):
    market(101, pinnacle=1.80)
    plus_two = KO.astimezone(timezone(timedelta(hours=2))).isoformat()
    out = attach_receipt(dict(leg(1), kickoff=plus_two), now=CLOCK)
    assert out["quote_id"] and out["kickoff"] == KO.isoformat()
    out = attach_receipt(dict(leg(1), kickoff=KO), now=CLOCK)  # aware datetime object
    assert out["quote_id"]


@pytest.mark.parametrize("value,expected", [
    (4, 4), ("4", 4), (4.0, None), (4.5, None), (True, None), (0, None), (-4, None),
    ("-4", None), ("+4", None), ("4.0", None), ("", None), (None, None),
    (float("inf"), None), (float("nan"), None), ("４", None), ([4], None)])
def test_provider_id_is_strict(value, expected):
    from netrattler_apif_match_quotes import provider_id, _is_canonical
    assert provider_id(value) == expected
    assert _is_canonical(value, "Pinnacle", "pinnacle") is (expected == 4)


@pytest.mark.parametrize("bad", [4.5, float("inf"), True, 0, "x", None])
def test_malformed_book_id_never_becomes_a_receipt_even_in_fallback(market, bad):
    market(101)
    apif._ODDS_CACHE[101][0]["bookmakers"] = [_book(bad, "Pinnacle", 1.80), _book(bad, "Bet365", 1.60)]
    row = leg(1)
    assert attach_receipt(row, now=CLOCK) == row


@pytest.mark.parametrize("bad", [4.5, float("inf"), True, 0, "x"])
def test_malformed_market_id_never_becomes_a_receipt(market, bad):
    market(101, pinnacle=1.80)
    for bet in apif._ODDS_CACHE[101][0]["bookmakers"][0]["bets"]:
        bet["id"] = bad
    row = leg(1)
    assert attach_receipt(row, now=CLOCK) == row


@pytest.mark.parametrize("field,bad", [("fixture", 101.5), ("fixture", True), ("home", 10.0),
                                       ("away", float("inf")), ("away", 0)])
def test_malformed_fixture_or_team_id_finds_no_match(market, monkeypatch, field, bad):
    fixture = {"fixture": {"id": 101, "date": KO.isoformat(), "status": {"short": "NS"}},
               "teams": {"home": {"id": 10, "name": "Alpha1 FC"}, "away": {"id": 11, "name": "Beta1 FC"}}}
    if field == "fixture":
        fixture["fixture"]["id"] = bad
    else:
        fixture["teams"][field]["id"] = bad
    monkeypatch.setattr(apif, "_fixtures", lambda day: [fixture])
    market(101, pinnacle=1.80)
    row = leg(1)
    assert attach_receipt(row, now=CLOCK) == row


def test_valid_three_independent_fixtures_still_form_a_ticket(market, combos):
    select, logs = combos
    for i in (1, 2, 3):
        market(100 + i, bet365=1.60, pinnacle=1.80)
    rows = [dict(leg(i), kickoff=KO.isoformat()) for i in (1, 2, 3)]
    result = select(rows, 3, target_date=DAY)
    assert result and len({t["fixture_id"] for t in result["tips"]}) == 3
    assert all(t["quote_id"].split(":")[1] == "4" for t in result["tips"])
