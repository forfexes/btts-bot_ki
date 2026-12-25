"""Offline replay of the actual Odds API soccer adapter (documented response shape)."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


SOURCE = Path(__file__).with_name("btts_bot.py")


def adapter():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    assignments = {"_ODDS_API_PLAYER_PROPS_MARKETS", "_ODDS_API_SOCCER_PROP_SPORTS"}
    funcs = {"_odds_api_parse_soccer_props", "fetch_odds_api_player_props", "get_odds_api_player_prop_candidates"}
    nodes = [n for n in tree.body if
             isinstance(n, ast.Assign) and any(isinstance(k, ast.Name) and k.id in assignments for k in n.targets)
             or isinstance(n, ast.FunctionDef) and n.name in funcs]
    get = Mock()
    ns = {"datetime": datetime, "timezone": timezone, "requests": SimpleNamespace(get=get),
          "log": Mock(), "LEAGUE_KEYS": {"Premier League":"soccer_epl","Other":"soccer_other"},
          "ODDS_API_KEYS": ["offline-key-a", "offline-key-b"], "_ODDS_API_PROPS_CACHE": {}}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), ns)
    return ns, get


def event(event_id="event-1"):
    return {"id":event_id,"home_team":"Club H","away_team":"Club A","commence_time":"2099-11-26T18:00:00Z"}


def outcome(name="Over", point=0.5, price=2.0, player="Test Player"):
    row = {"name":name,"price":price,"description":player}
    if point is not None:
        row["point"] = point
    return row


def market(key, rows):
    return {"key":key,"last_update":"2099-11-26T16:59:01Z","outcomes":rows}


def book(key, markets):
    return {"key":key,"title":"Offline Test Source","last_update":"2099-11-26T16:59:00Z",
            "markets":markets}


def payload(event_data, books):
    return {**event_data,"bookmakers":books}


def reply(data, ok=True, status=200):
    return Mock(ok=ok,status_code=status,headers={"x-requests-remaining":"500"},json=Mock(return_value=data))


def test_exact_event_book_market_player_and_line_preserved():
    ns, _ = adapter()
    e = event()
    r = payload(e,[book("fake-a",[market("player_shots_on_target",[outcome(),outcome(point=1.5,price=3.2)]),
                                  market("player_to_receive_card",[outcome(name="Yes",point=None,price=2.8)])]),
                   book("fake-b",[market("player_shots_on_target",[outcome(price=2.2)])])])
    result = ns["_odds_api_parse_soccer_props"](e,r,"Premier League","2099-11-26T17:00:00Z")
    assert {(p["source_bookmaker_key"],p["source_market_key"],p["line"]) for p in result} == {
        ("fake-a","player_shots_on_target",0.5),("fake-a","player_shots_on_target",1.5),
        ("fake-b","player_shots_on_target",0.5),("fake-a","player_to_receive_card",None)}
    for p in result:
        assert p["source_event_id"]=="event-1"
        assert p["source_market_last_update"]=="2099-11-26T16:59:01Z"
        assert p["source_observed_at"]=="2099-11-26T17:00:00Z"
        assert p["diagnostic_only"] and p["quote_observed"] is False and p["odds_observed"] is False
        assert not any(field in p for field in ("quote_id","fixture_id","player_id","home_id","away_id","team_id"))


def test_wrong_event_invalid_values_and_conflicting_copies_rejected():
    ns, _ = adapter()
    e = event()
    parse = ns["_odds_api_parse_soccer_props"]
    observed = "2099-11-26T17:00:00Z"
    assert parse(e,payload(event("wrong-event"),[]),"Premier League",observed)==[]
    rows = [outcome(price=True),outcome(price=float("nan")),outcome(point=float("inf")),
            outcome(point=True),outcome(name="Under"),outcome(player=""),outcome(price=2.0),outcome(price=3.0)]
    r=payload(e,[book("fake-a",[market("player_shots",rows),
                              market("player_goal_scorer_anytime",[outcome(name="No",point=None)]),
                              market("player_tackles",[outcome()])])])
    assert parse(e,r,"Premier League",observed)==[]


def test_actual_fetch_supported_markets_same_region_and_existing_bounded_calls():
    ns,get=adapter()
    es=[event(f"event-{i}") for i in range(6)]
    get.side_effect=[reply(es)]+[reply(payload(e,[book("fake-a",[market("player_shots",[outcome()])])])) for e in es[:5]]
    result=ns["fetch_odds_api_player_props"]("Premier League","2099-11-26")
    assert len(result)==5 and get.call_count==6  # one catalogue + five event quotes
    for call in get.call_args_list[1:]:
        params=call.kwargs["params"]
        assert params["regions"]=="eu,uk"
        assert set(params["markets"].split(","))=={"player_goal_scorer_anytime","player_shots","player_shots_on_target",
                                                    "player_to_receive_card","player_assists"}
    assert ns["fetch_odds_api_player_props"]("Premier League","2099-11-26")==result
    assert ns["fetch_odds_api_player_props"]("Other","2099-11-26")==[]
    assert ns["get_odds_api_player_prop_candidates"]({"Premier League":[]}, "2099-11-26")==[]
    assert get.call_count==6  # cache, no extra query, anonymous rows never enter Builder


def test_http_failure_does_not_rotate_after_catalogue_success():
    ns,get=adapter()
    get.side_effect=[reply([event()]),reply({},ok=False,status=422)]
    assert ns["fetch_odds_api_player_props"]("Premier League","2099-11-26")==[]
    assert get.call_count==2
