"""Offline production-parser -> exact candidate observation contract."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import ast
import pytest

import netrattler_builder_guard as guard
from netrattler_correlated_observation import OBSERVATION, attach_candidate_observation, validate_correlated_combo_receipt, trusted_correlated_receipt


class Reply:
    def __init__(self, data, ok=True):
        self.data, self.ok = data, ok

    def json(self):
        return self.data


class Feed:
    def __init__(self):
        self.sub = {"id": 12, "parentId": 55,
                    "special": {"description": "Both Teams To Score and Total Goals"},
                    "participants": [{"id": 201, "name": "Yes & Over 2.5"},
                                     {"id": 202, "name": "Yes & Under 2.5"}]}
        self.market = {"matchupId":12,"type":"moneyline","period": 0, "prices": [{"designation": None, "participantId": 201, "price": 150},
                                                 {"designation": None, "participantId": 202, "price": 900}]}
        self.extra_market = []
        self.extra_sub = []
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        if url.endswith("/55/markets/related/straight"):
            return Reply([{"matchupId":55,"type":"total","period":0,"prices":[{"designation":"over","points":2.5,"price":-110}]}])
        if url.endswith("/55/related"):
            return Reply([self.sub, *self.extra_sub])
        if url.endswith("/12/markets/straight"):
            return Reply([self.market, *self.extra_market])
        raise AssertionError("unexpected external/request path")


def actual_guard(feed):
    fake = SimpleNamespace(_PIN_ODDS_CACHE={}, _cache_get=lambda c,k:c.get(k),
                           _cache_set=lambda c,k,v:c.__setitem__(k,v),
                           requests=feed, PINNACLE_BASE="https://offline.test",
                           PINNACLE_HEADERS={}, filter_tips_legacy_safe=lambda *a,**k:[])
    guard._install_pinnacle_guard(fake)
    return fake.fetch_pinnacle_match_odds(55)


def candidate():
    start = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    fixture = {"match_id": 55, "home": "Alpha", "away": "Beta", "starts": start}
    tip = {"match": "Alpha vs Beta", "market": "combo", "tip": "BTTS + Over 2.5",
           "_source": "pinnacle:related", "odds": 2.5, "oddsYes": 2.5, "_kickoff": start}
    return tip, fixture


def test_actual_guard_end_to_end_and_no_granted_receipt():
    feed = Feed()
    result = actual_guard(feed)
    assert result["btts_over25_yes"] == 2.5
    assert len(feed.calls) == 3
    proof = result[OBSERVATION]
    assert proof["native_parent_matchup_id"] == 55
    assert proof["native_market_matchup_id"] == 12
    assert proof["native_outcome_participant_id"] == 201
    assert proof["line"] == 2.5 and proof["period"] == 0
    assert proof["status"] == "observed_source_evidence_only_not_public_quote_receipt"
    assert datetime.fromisoformat(proof["received_at_utc"]).utcoffset() == timedelta(0)
    tip, fixture = candidate()
    attached = attach_candidate_observation(tip, result, fixture)
    assert attached[OBSERVATION]["ordered_home"] == "Alpha"
    assert attached[OBSERVATION]["ordered_away"] == "Beta"
    assert attached[OBSERVATION]["kickoff_utc"] == fixture["starts"]
    assert OBSERVATION not in tip
    assert not ({"quote_id", "combined_quote_id", "combined_odds_observed",
                 "odds_observed", "tip_eligible"} & set(attached))


@pytest.mark.parametrize("mutation", [
    lambda f: f.sub["special"].update(description="Both Teams To Score & Home Win"),
    lambda f: f.sub["participants"][0].update(name="Yes & Over 3.5"),
    lambda f: f.sub["participants"][0].update(name="Yes & Under 2.5"),
    lambda f: f.market.update(period=1),
    lambda f: f.market.pop("period"),
    lambda f: f.market["prices"][0].update(points=3.5),
    lambda f: f.market["prices"][0].pop("participantId"),
    lambda f: f.sub.update(parentId=56),
    lambda f: f.sub["participants"].append(deepcopy(f.sub["participants"][0])),
    lambda f: f.extra_market.append(deepcopy(f.market)),
])
def test_wrong_or_ambiguous_market_has_no_source_proof(mutation):
    feed = Feed()
    mutation(feed)
    result = actual_guard(feed)
    assert OBSERVATION not in result


@pytest.mark.parametrize("mutate", [
    lambda tip, odds, fixture: fixture.update(match_id=56),
    lambda tip, odds, fixture: fixture.update(home="Alpha Town"),
    lambda tip, odds, fixture: tip.update(odds=3.0),
    lambda tip, odds, fixture: odds.update(_combo_source="history"),
    lambda tip, odds, fixture: fixture.update(starts="2026-12-26T10:00:00"),
    lambda tip, odds, fixture: tip.update(_kickoff="2026-12-26T13:00:00Z"),
])
def test_source_observation_cannot_be_attached_to_wrong_candidate(mutate):
    odds = actual_guard(Feed())
    tip, fixture = candidate()
    mutate(tip, odds, fixture)
    assert OBSERVATION not in attach_candidate_observation(tip, odds, fixture)


def test_actual_main_candidate_calls_provenance_adapter():
    tree = ast.parse((Path(__file__).parent / "btts_bot.py").read_text())
    assignments = [x for x in ast.walk(tree) if isinstance(x, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "tip_combo" for t in x.targets)
                   and isinstance(x.value, ast.Call) and isinstance(x.value.func, ast.Name)
                   and x.value.func.id == "attach_candidate_observation"]
    assert len(assignments) == 1
    assert [x.id for x in assignments[0].value.args] == ["tip_combo", "ro", "pm"]


def verified_receipt():
    now = datetime.now(timezone.utc)
    tip = {"market": "combo", "tip": "BTTS + Over 2.5", "selection": "YES",
           "fixture_id": 55, "fixture_provider": "test", "home_id": 1, "away_id": 2,
           "quote_fixture_id": 55, "quote_market": "btts_over_2_5", "quote_selection": "yes",
           "quote_period": 0, "quote_line": 2.5, "odds_observed": True,
           "combined_odds_observed": True, "quote_id": "test-numeric-native-id",
           "combined_quote_id": "test-numeric-native-id", "combined_odds": 2.5,
           "odds": 2.5, "oddsYes": 2.5, "bookmaker": "TEST_BOOK",
           "quote_observed_at": (now-timedelta(minutes=2)).isoformat(),
           "_kickoff": (now+timedelta(hours=1)).isoformat()}
    return tip, now


def test_verified_correlated_receipt_accepted_live_and_historical():
    tip, now = verified_receipt()
    assert validate_correlated_combo_receipt(tip, now=now) == (2.5, "TEST_BOOK")
    assert validate_correlated_combo_receipt(tip, now=now+timedelta(days=1), historical=True) == (2.5, "TEST_BOOK")


@pytest.mark.parametrize("change", [
    {"combined_odds_observed": False}, {"quote_id": ""}, {"combined_quote_id": "other"},
    {"quote_fixture_id": 56}, {"quote_market": "btts"}, {"quote_line": 3.5},
    {"quote_period": 1}, {"quote_selection": "no"}, {"odds": 2.75},
    {"combined_quote_calculated": True}, {"features": {"builder_odds_estimated_from_legs": True}},
    {"bookmaker": "model"}, {"away_id": 1},
])
def test_reject_conflicted_verified_receipt(change):
    tip, now = verified_receipt()
    tip.update(change)
    with pytest.raises(ValueError):
        validate_correlated_combo_receipt(tip, now=now)


def test_diagnostic_only_from_actual_parser_is_not_publishable_receipt():
    tip, fixture = candidate()
    observed = attach_candidate_observation(tip, actual_guard(Feed()), fixture)
    assert OBSERVATION in observed
    with pytest.raises(ValueError):
        validate_correlated_combo_receipt(observed)


def _actual_delivery_blocks():
    """Locate actual strict dispatch + immediate receipt guard + sent marker."""
    tree = ast.parse((Path(__file__).parent / "btts_bot.py").read_text())
    blocks = []
    for parent in ast.walk(tree):
        for body in (getattr(parent, "body", None), getattr(parent, "orelse", None)):
            if not isinstance(body, list):
                continue
            for n, stmt in enumerate(body[:-2]):
                if not isinstance(stmt, ast.If):
                    continue
                has_correlated = any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                                     and x.func.id == "send_correlated_combo" for x in ast.walk(stmt))
                guard_node, marker = body[n+1:n+3]
                if (has_correlated and isinstance(guard_node, ast.If)
                        and isinstance(marker, ast.Expr) and isinstance(marker.value, ast.Call)
                        and isinstance(marker.value.func, ast.Name) and marker.value.func.id == "mark_tip_sent"):
                    blocks.append([stmt, guard_node, marker])
    return blocks


@pytest.mark.parametrize("original_only", [True, False])
@pytest.mark.parametrize("receipt,should_mark", [(None, False), (False, False), (True, False),
                                                  (0, False), (-9, False), (45, True)])
def test_actual_strict_main_callers_route_and_mark_only_positive_receipt(monkeypatch, receipt, should_mark, original_only):
    import sys
    import types
    blocks = _actual_delivery_blocks()
    assert len(blocks) == 2
    for block in blocks:
        actual_calls, marks = [], []
        fake = types.ModuleType("netrattler_strict_delivery")
        fake.send_regular = lambda *a: (_ for _ in ()).throw(AssertionError("wrong regular route"))
        fake.send_correlated_combo = lambda *a: actual_calls.append(a) or receipt
        monkeypatch.setitem(sys.modules, "netrattler_strict_delivery", fake)
        cards = types.ModuleType("netrattler_stats_match_cards")
        monkeypatch.setitem(sys.modules, "netrattler_stats_match_cards", cards)
        body = ast.For(target=ast.Name(id="_loop", ctx=ast.Store()), iter=ast.Tuple(elts=[ast.Constant(0)], ctx=ast.Load()),
                       body=block, orelse=[])
        actual_code = compile(ast.fix_missing_locations(ast.Module(body=[body], type_ignores=[])),
                              "<actual_main_dispatch>", "exec")
        tip = {"market": "combo", "tip": "BTTS + Over 2.5"}
        ctx = {"market_id": "combo", "r": tip, "target_date": "2026-12-26",
               "tip_day": "2026-12-26", "match_name": "Alpha vs Beta",
               "TELEGRAM_TOKEN": "fake", "target_chat": "fake", "env": lambda *a:"1" if original_only else "0",
               "original_only": original_only, "log": lambda *a:None,
               "mark_tip_sent": lambda *a: marks.append(a),
               "send_telegram": lambda *a: (_ for _ in ()).throw(AssertionError("text fallback"))}
        exec(actual_code, ctx)
        assert len(actual_calls) == 1 and actual_calls[0][3] == tip
        assert bool(marks) is should_mark


def test_arbitrary_verified_looking_fields_do_not_grant_source_authority():
    tip, now = verified_receipt()
    assert validate_correlated_combo_receipt(tip, now=now) == (2.5, "TEST_BOOK")
    assert trusted_correlated_receipt(tip) is False
