"""Offline production-parser -> exact candidate observation contract."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import ast
import pytest

import netrattler_builder_guard as guard
from netrattler_correlated_observation import OBSERVATION, attach_candidate_observation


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
        self.market = {"period": 0, "prices": [{"designation": None, "participantId": 201, "price": 150},
                                                 {"designation": None, "participantId": 202, "price": 900}]}
        self.extra_market = []
        self.extra_sub = []
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        if url.endswith("/55/markets/related/straight"):
            return Reply([])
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
