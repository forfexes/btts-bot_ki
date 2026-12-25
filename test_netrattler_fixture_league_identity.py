"""Exercise the production API-Football adapter without running the bot."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def adapter():
    source = Path(__file__).with_name("btts_bot.py")
    tree = ast.parse(source.read_text())
    mapping = next(n for n in tree.body if isinstance(n, ast.Assign) and
                   any(isinstance(k, ast.Name) and k.id == "API_FOOTBALL_LEAGUES" for k in n.targets))
    identities = next(n for n in tree.body if isinstance(n, ast.Assign) and
                      any(isinstance(k, ast.Name) and k.id == "API_FOOTBALL_LEAGUE_IDENTITIES" for k in n.targets))
    countries = next(n for n in tree.body if isinstance(n, ast.Assign) and
                     any(isinstance(k, ast.Name) and k.id == "API_FOOTBALL_LEAGUE_COUNTRIES" for k in n.targets))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fetch_api_football")
    response = Mock(ok=True, status_code=200)
    get = Mock(return_value=response)
    ns = {"datetime": datetime, "timezone": timezone, "API_FOOTBALL_KEYS": ["offline"],
          "APIFOOTBALL_KEY_OFFSET": 0, "APIFOOTBALL_DEAD_KEYS": set(),
          "requests": SimpleNamespace(get=get), "get_dynamic_season": lambda *_: 2026,
          "get_local_time": lambda kickoff: kickoff, "log": Mock()}
    exec(compile(ast.Module(body=[mapping, identities, countries, func], type_ignores=[]), str(source), "exec"), ns)
    return ns["fetch_api_football"], response, get


def fixture(league):
    return {"fixture": {"id": 1612306, "date": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
            "league": league, "teams": {"home": {"id": 10, "name": "El Mokawloon"},
                                        "away": {"id": 20, "name": "Future FC"}}}


def test_egypt_fixture_cannot_enter_italian_u19_and_stays_available_for_egypt(adapter):
    fetch, response, get = adapter
    response.json.return_value = {"response": [fixture({"id": 233, "country": "Egypt", "name": "Premier League"})]}
    today = datetime.now(timezone.utc).date()
    assert fetch("Serie A U19", today) == []
    get.assert_not_called()
    [match] = fetch("Egypt Premier", today)
    assert match["match_id"] == 1612306 and match["away"] == "Future FC"
    assert get.call_args.kwargs["params"]["league"] == 233


@pytest.mark.parametrize("competition", [{"id": 135}, {}, None])
def test_foreign_or_unidentified_fixture_is_not_relabelled(adapter, competition):
    fetch, response, _ = adapter
    response.json.return_value = {"response": [fixture(competition)]}
    assert fetch("Egypt Premier", datetime.now(timezone.utc).date()) == []


def test_corrected_competition_ids_are_unique(adapter):
    fetch, response, get = adapter
    ids = fetch.__globals__["API_FOOTBALL_LEAGUES"]
    assert len(ids) == len(set(ids.values()))
    assert ids["Turkish 1. Lig"] == 204 and ids["Morocco Botola"] == 200
    assert ids["Israeli Premier"] == 383
    assert ids["Qatar Stars League"] == 305
    assert ids["Belgium Challenger"] == 145
    assert "La Liga U19" not in ids
    assert ids["Honduras Liga"] == 234
    assert ids["Swiss Challenge"] == 208
    assert ids["UEFA Youth League"] == 14
    assert ids["Israeli Liga Leumit"] == 382
    assert "Tajikistan League" not in ids


def test_turkey_and_morocco_do_not_cross_assign(adapter):
    fetch, response, get = adapter
    morocco = fixture({"id": 200, "country": "Morocco", "name": "Botola Pro"})
    turkish = fixture({"id": 204, "country": "Turkey", "name": "1. Lig"})
    wrong_country = fixture({"id": 204, "country": "Morocco", "name": "1. Lig"})
    wrong_name = fixture({"id": 204, "country": "Turkey", "name": "Süper Lig"})
    response.json.return_value = {"response": [morocco, wrong_country, wrong_name, turkish]}
    assert len(fetch("Turkish 1. Lig", datetime.now(timezone.utc).date())) == 1
    assert get.call_args.kwargs["params"]["league"] == 204
    assert len(fetch("Morocco Botola", datetime.now(timezone.utc).date())) == 1
    assert get.call_args.kwargs["params"]["league"] == 200


def test_missing_competition_metadata_rejected(adapter):
    fetch, response, get = adapter
    response.json.return_value = {"response": [fixture({"id": 204})]}
    assert fetch("Turkish 1. Lig", datetime.now(timezone.utc).date()) == []
    get.reset_mock()
    assert fetch("La Liga U19", datetime.now(timezone.utc).date()) == []
    get.assert_not_called()


def test_correct_score_provider_metadata_regression(adapter):
    fetch, response, get = adapter
    now = datetime.now(timezone.utc).date()
    for label, league_id, country, name in (
        ("Swiss Challenge", 208, "Switzerland", "Challenge League"),
        ("Honduras Liga", 234, "Honduras", "Liga Nacional"),
        ("UEFA Youth League", 14, "World", "UEFA Youth League"),
        ("Israeli Liga Leumit", 382, "Israel", "Liga Leumit"),
    ):
        response.json.return_value = {"response": [fixture({"id": league_id, "country": country, "name": name})]}
        assert len(fetch(label, now)) == 1
        assert get.call_args.kwargs["params"]["league"] == league_id


def test_country_guard_for_unverified_legacy_competition(adapter):
    fetch, response, get = adapter
    today = datetime.now(timezone.utc).date()
    response.json.return_value = {"response": [fixture({"id": 120, "country": "Morocco", "name": "Botola Pro"}),
                                               fixture({"id": 120, "country": "Denmark", "name": "1. Division"})]}
    assert len(fetch("Danish 1. Division", today)) == 1
    assert fetch.__globals__["log"].call_count == 1


def test_actual_dynamic_season_copa_and_uefa_youth():
    class January(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 10, tzinfo=tz)
    source = Path(__file__).with_name("btts_bot.py")
    tree = ast.parse(source.read_text())
    ids = next(n for n in tree.body if isinstance(n, ast.Assign) and
              any(isinstance(k, ast.Name) and k.id == "CALENDAR_YEAR_LEAGUE_IDS" for k in n.targets))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "get_dynamic_season")
    ns = {"datetime": January, "timezone": timezone}
    exec(compile(ast.Module(body=[ids, func], type_ignores=[]), str(source), "exec"), ns)
    season = ns["get_dynamic_season"]
    assert season(11, "Copa Sudamericana") == 2027
    assert season(14, "UEFA Youth League") == 2026
    assert 254 not in ns["CALENDAR_YEAR_LEAGUE_IDS"] and 293 not in ns["CALENDAR_YEAR_LEAGUE_IDS"]
