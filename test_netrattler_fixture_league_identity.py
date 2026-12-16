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
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fetch_api_football")
    response = Mock(ok=True, status_code=200)
    get = Mock(return_value=response)
    ns = {"datetime": datetime, "timezone": timezone, "API_FOOTBALL_KEYS": ["offline"],
          "APIFOOTBALL_KEY_OFFSET": 0, "APIFOOTBALL_DEAD_KEYS": set(),
          "requests": SimpleNamespace(get=get), "get_dynamic_season": lambda *_: 2026,
          "get_local_time": lambda kickoff: kickoff}
    exec(compile(ast.Module(body=[mapping, func], type_ignores=[]), str(source), "exec"), ns)
    return ns["fetch_api_football"], response, get


def fixture(league):
    return {"fixture": {"id": 1612306, "date": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
            "league": league, "teams": {"home": {"id": 10, "name": "El Mokawloon"},
                                        "away": {"id": 20, "name": "Future FC"}}}


def test_egypt_fixture_cannot_enter_italian_u19_and_stays_available_for_egypt(adapter):
    fetch, response, get = adapter
    response.json.return_value = {"response": [fixture({"id": 233, "country": "Egypt"})]}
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
