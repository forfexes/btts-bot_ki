"""Unbound native evidence must never modify or bind merged legacy fixtures."""
import ast
import copy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock


def _runtime(*names):
    tree = ast.parse(Path(__file__).with_name("btts_bot.py").read_text())
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    scope = {"datetime": datetime, "timezone": timezone, "log": Mock()}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "btts_bot.py", "exec"), scope)
    return scope


def _fixture(source, native=11, home_id=21, away_id=31, kickoff="2026-12-27T09:00:00+00:00",
             home="Alpha FC", away="Beta", **extra):
    return dict(source=source, match_id=native, home_id=home_id, away_id=away_id,
                time_utc=kickoff, home=home, away=away, **extra)


def test_merge_returns_exact_legacy_objects_and_unbound_distinct_provider_candidates():
    merge = _runtime("merge_fixtures")["merge_fixtures"]
    fd = _fixture("football-data", native=900)
    af = _fixture("api-football")
    espn = _fixture("espn", native="11", home_id="21", away_id="31")
    duplicate = dict(af, time_utc="2026-12-27T10:00:00+01:00")
    other = _fixture("api-football", native=12, home="Other", away="Third")
    sources = ([fd], [af, duplicate, other], [espn])
    original = copy.deepcopy(sources)
    baseline = merge(*sources)
    evidence = {}
    result = merge(*sources, unbound_evidence=evidence)
    assert result == baseline == [fd, other] and result[0] is fd and result[1] is other
    assert sources == original
    [ambiguous] = [v for v in evidence.values() if v["ambiguous"]]
    assert ambiguous["unbound_candidates"] == [
        ("api-football", "11", "21", "31", "2026-12-27T09:00:00+00:00", "Alpha FC", "Beta"),
        ("espn", "11", "21", "31", "2026-12-27T09:00:00+00:00", "Alpha FC", "Beta"),
    ]
    assert all("unbound_candidates" not in f and "ambiguous" not in f for f in result)
    assert sum(len(v["unbound_candidates"]) for v in evidence.values()) == 3


def test_same_native_fixture_conflicting_order_team_and_kickoff_is_ambiguous_across_clusters():
    merge = _runtime("merge_fixtures")["merge_fixtures"]
    first = _fixture("api-football")
    reverse = _fixture("api-football", home="Beta", away="Alpha FC", home_id=31, away_id=21)
    wrong_team = _fixture("api-football", home="Different", home_id=41)
    tomorrow = _fixture("api-football", kickoff="2026-12-28T09:00:00Z")
    second = _fixture("api-football", native=22)
    evidence = {}
    assert merge([first, reverse, wrong_team, tomorrow, second], unbound_evidence=evidence) == [first, wrong_team]
    assert len(evidence) == 2 and all(v["ambiguous"] is True for v in evidence.values())
    rows = [r for v in evidence.values() for r in v["unbound_candidates"]]
    assert len(rows) == 5 and len({r for r in rows}) == 5


def test_reject_unproven_native_components_without_changing_legacy_eligibility():
    merge = _runtime("merge_fixtures")["merge_fixtures"]
    rows = [_fixture("api-football", native=None), _fixture("api-football", native=True),
            _fixture("espn", home_id="not-native"), _fixture("espn", away_id="0"),
            _fixture("api-football", home_id=31), _fixture("api-football", kickoff="2026-12-27T09:00:00"),
            _fixture("espn", kickoff="not-a-date"), _fixture("other")]
    evidence = {("stale", "bucket"): object()}
    assert merge(rows, unbound_evidence=evidence) == merge(rows) == [rows[0]]
    assert evidence == {}


def test_actual_league_fetch_keeps_same_source_requests_and_return_shape():
    scope = _runtime("merge_fixtures", "fetch_league_data_once")
    one, two = _fixture("football-data"), _fixture("api-football")
    def mock_sources():
        names = ("fetch_odds_api fetch_football_data fetch_api_football fetch_football_json "
                 "fetch_openligadb fetch_bsd_fixtures fetch_sportmonks_fixtures get_sportdb_fixtures "
                 "fetch_espn_fixtures fetch_allsports_fixtures fetch_flashscore_fixtures "
                 "fetch_livescore_fixtures fetch_api_ninjas_fixtures fetch_thesportsdb_fixtures "
                 "scrape_soccerway fetch_github_football_data scrape_fussballdaten fetch_fussball_de "
                 "pw_get_sofascore_fixtures pw_get_worldfootballdb fetch_fotmob_fixtures "
                 "fetch_sportsrc_fixtures fetch_promiedos_fixtures").split()
        mocks = {n: Mock(return_value=[]) for n in names}
        mocks["fetch_football_data"].return_value = [one]
        mocks["fetch_api_football"].return_value = [two]
        scope.update(mocks)
        return mocks
    mocks = mock_sources()
    d = datetime(2026, 12, 26, tzinfo=timezone.utc).date()
    baseline = scope["fetch_league_data_once"]("Test League", d)
    baseline_calls = {n: m.call_args_list for n, m in mocks.items()}
    mocks = mock_sources()
    evidence = {}
    result = scope["fetch_league_data_once"]("Test League", d, unbound_evidence=evidence)
    assert result == baseline == ([], [one])
    assert {n: m.call_args_list for n, m in mocks.items()} == baseline_calls
    assert len(evidence) == 1 and not next(iter(evidence.values()))["ambiguous"]
    assert next(iter(evidence.values()))["unbound_candidates"][0][0] == "api-football"

def test_observational_sidecar_rejects_malformed_values_without_interrupting_merge():
    class UnhashableName(str):
        __hash__ = None

    class MisleadingTimestamp(str):
        def replace(self, *_args):
            raise RuntimeError("must not call subclass override")

    class FixtureWithBrokenObservation(dict):
        def get(self, key, default=None):
            if key == "match_id":
                raise RuntimeError("must not break legacy output")
            return super().get(key, default)

    merge = _runtime("merge_fixtures")["merge_fixtures"]
    rows = [
        _fixture("api-football", kickoff="9999-12-31T23:59:59-01:00"),
        _fixture("api-football", kickoff="0001-01-01T00:00:00+01:00", home="A"),
        _fixture("api-football", home=UnhashableName("B")),
        _fixture("api-football", kickoff=MisleadingTimestamp("2026-12-27T09:00:00Z"), home="C"),
        _fixture("api-football", native=10**100, home="D"),
        FixtureWithBrokenObservation(_fixture("espn", home="E")),
        _fixture("api-football", home="F"),
    ]
    evidence = {}
    legacy = merge(rows)
    enhanced = merge(rows, unbound_evidence=evidence)
    assert all(a is b for a, b in zip(legacy, enhanced)) and len(legacy) == len(enhanced) == 7
    assert len(evidence) == 1 and next(iter(evidence.values()))["unbound_candidates"][0][-2] == "F"
