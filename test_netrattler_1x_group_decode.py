"""Offline regression: V2 player-log 404 must not break the read-only group decoder."""
import requests
from unittest.mock import patch
from netrattler_1x_group_decode import load_player_logs


def test_v2_success_does_not_query_main():
    with patch("netrattler_1x_group_decode.fetch", return_value=[{"player_name": "A"}]) as fetch:
        assert load_player_logs("v2", "v2key", "main", "mainkey", {"select": "player_name"}) == [{"player_name": "A"}]
        fetch.assert_called_once_with("v2", "v2key", "player_game_log", {"select": "player_name"})


def test_v2_404_uses_main():
    response = requests.Response()
    response.status_code = 404
    missing = requests.HTTPError("Not Found", response=response)
    expected = [{"player_name": "B"}]
    with patch("netrattler_1x_group_decode.fetch", side_effect=[missing, expected]) as fetch:
        assert load_player_logs("v2", "v2key", "main", "mainkey", {"select": "player_name"}) == expected
        assert fetch.call_count == 2
        fetch.assert_any_call("main", "mainkey", "player_game_log", {"select": "player_name"})


def test_v2_non_404_is_not_silenced():
    response = requests.Response()
    response.status_code = 401
    with patch("netrattler_1x_group_decode.fetch", side_effect=requests.HTTPError("Unauthorized", response=response)) as fetch:
        try:
            load_player_logs("v2", "v2key", "main", "mainkey", {"select": "player_name"})
        except requests.HTTPError:
            pass
        else:
            raise AssertionError("HTTP 401 must remain a failure")
        fetch.assert_called_once()

import netrattler_1x_group_decode as decoder
from unittest.mock import Mock


def _snapshot(**changes):
    return {"captured_at":"2026-12-20T09:00:00Z","match_name":"Alpha Beta",
            "g":"117","line":0.5,"odds":2.0,"player":"Player Name","side":1,**changes}


def _run(snapshots,noline,history):
    def fetch(url,key,table,params):
        assert table == "x1_player_snapshots"
        return snapshots if params["line"] == "not.is.null" else noline if params.get("g")=="eq.117" else []
    env={"MAIN_URL":"main","MAIN_KEY":"m","V2_URL":"v2","V2_KEY":"v"}
    with patch.dict(decoder.os.environ,env), patch.object(decoder,"fetch",side_effect=fetch), patch.object(decoder,"load_player_logs",return_value=history) as load, patch.object(decoder.requests,"post",return_value=Mock(status_code=201)) as post:
        decoder.main()
    return load,post.call_args.kwargs["json"]["info"]


def test_actual_empty_snapshot_run_never_loads_history():
    load,diag = _run([],[],[])
    load.assert_not_called()
    assert diag["history_skipped"] is True
    assert (diag["snaps"],diag["logs"],diag["matched"]) == (0,0,0)


def test_invalid_snapshots_cannot_trigger_history():
    invalid = [_snapshot(odds=x) for x in (None,0,1,True,"nan","inf","invalid")]
    invalid += [_snapshot(line=x) for x in (None,True,"nan",-1)]
    invalid += [_snapshot(captured_at="bad"),_snapshot(captured_at="2026-10-01"),_snapshot(player="")]
    load,diag = _run(invalid,[_snapshot(line=None,odds=0)],[])
    load.assert_not_called()
    assert diag["raw_snaps"] == len(invalid) and diag["matched"] == 0


def test_valid_snapshot_bounded_history_and_matching_preserved():
    history=[{"player_name":"Player Name","home_team":"Alpha","away_team":"Beta","match_date":"2026-12-21","shots":1,"minutes":90,"player_id":"P1","event_id":"E1","source":"official"}]
    load,diag = _run([_snapshot()],[],history)
    assert load.call_count == 1
    assert load.call_args.args[-1]["and"] == "(match_date.gte.2026-12-20,match_date.lte.2026-12-24)"
    assert diag["matched"] == 1 and not diag["history_skipped"]


def test_valid_noline_alone_still_loads_history():
    load,diag = _run([],[_snapshot(line=None)],[])
    assert load.call_count == 1 and diag["eligible_noline"] == 1


def test_all_non404_failures_remain_visible():
    for status in (402,403,429):
        response = requests.Response()
        response.status_code = status
        with patch.object(decoder,"fetch",side_effect=requests.HTTPError("failed",response=response)) as fetch:
            try: decoder.load_player_logs("v2","v","main","m",{})
            except requests.HTTPError: pass
            else: raise AssertionError("non404 must be visible")
            fetch.assert_called_once()

def _log(**changes):
    return {"player_name":"Player Name","home_team":"Alpha","away_team":"Beta","match_date":"2026-12-21","minutes":90,"player_id":"P1","event_id":"E1","source":"official",**changes}


def test_unknown_stats_never_turn_into_zero_hypotheses():
    for value in (None,False,True,"nan","inf",-1,"bad"):
        row = _log(goals=value,assists=value,shots=value)
        assert decoder.threshold(row,"goals") is None
        assert decoder.goals_assists(row) is None
        _,diag = _run([_snapshot()],[],[row])
        assert diag["matched"] == 0
    assert decoder.threshold(_log(goals=0),"goals") is False
    assert decoder.goals_assists(_log(goals=0,assists=0)) is False
    assert decoder.goals_assists(_log(goals=2,assists=None)) is None
    _,diag = _run([_snapshot()],[],[_log(shots=0)])
    assert diag["matched"] == 1
    assert diag["winners"] == {} and diag["hypothesis_only"] is True


def test_ambiguous_or_unplayed_candidate_never_matches():
    good = _log(shots=1)
    for history in ([good,good],[good,_log(event_id="E2",shots=1)],
                    [_log(home_team="",shots=1)],[_log(away_team="Alpha",shots=1)],
                    [_log(home_team="Al",shots=1)],[_log(match_date="2026-12-21junk",shots=1)],[_log(minutes=0,shots=1)],
                    [_log(minutes=None,shots=1)],[_log(player_id=None,shots=1)]):
        _,diag = _run([_snapshot()],[],history)
        assert diag["matched"] == 0
    assert decoder.hypothesis_key(_snapshot(side=1)) != decoder.hypothesis_key(_snapshot(side=2))


def test_page_failure_and_duplicate_identity_abort():
    response = Mock()
    response.raise_for_status.return_value = None
    for bad in ({"id":1}, [{"id":1},{"id":1}], [{"id":1},{"id":"1"}], [{"id":None}]):
        response.json.return_value = bad
        with patch.object(decoder.requests,"get",return_value=response):
            try: decoder.fetch("main","k","x1_player_snapshots",{})
            except ValueError: pass
            else: raise AssertionError("invalid page accepted")
    response.json.return_value = [{"player_key":"P","event_id":"E"},{"player_key":"P","event_id":"E"}]
    with patch.object(decoder.requests,"get",return_value=response):
        try: decoder.fetch("main","k","player_game_log",{})
        except ValueError: pass
        else: raise AssertionError("duplicate composite PK accepted")

def test_noline_measured_zero_counts_but_missing_does_not():
    snaps,idx = [],{}
    for i in range(32):
        name = f"Player {i}"
        snap = _snapshot(player=name,line=None)
        snaps.append(snap)
        row = _log(player_name=name,player_id=f"P{i}",goals=(i % 2 if i < 30 else None))
        idx[decoder.norm(name)] = [row]
    result = decoder.decode_noline(snaps,idx)
    assert result["117:side=1"]
    assert result["117:side=1"][0]["n"] == 30

def test_actual_transport_noline_keeps_pk_order_and_reaches_history():
    calls = []
    def get(url,params,headers,timeout):
        calls.append((url,params))
        response = Mock()
        response.raise_for_status.return_value = None
        if url.endswith("/x1_player_snapshots"):
            assert params["select"].split(",")[0] == "id"
            assert params["order"] == "id.asc"
            data = [dict(_snapshot(line=None),id=19)] if params.get("g")=="eq.117" else []
        elif url.endswith("/player_game_log"):
            assert params["order"] == "player_key.asc,event_id.asc"
            data = [dict(_log(goals=0),player_key="P1")]
        else:
            raise AssertionError(url)
        response.json.return_value = data
        return response
    env={"MAIN_URL":"main","MAIN_KEY":"m","V2_URL":"v2","V2_KEY":"v"}
    with patch.dict(decoder.os.environ,env), patch.object(decoder.requests,"get",side_effect=get), patch.object(decoder.requests,"post",return_value=Mock(status_code=201)) as post:
        decoder.main()
    assert len(calls) == 10
    diag = post.call_args.kwargs["json"]["info"]
    assert diag["eligible_noline"] == 1 and diag["logs"] == 1
    assert not diag["history_skipped"] and diag["winners"] == {}
