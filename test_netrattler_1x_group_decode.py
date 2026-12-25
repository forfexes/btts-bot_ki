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
            "g":"117","line":0.5,"odds":2.0,"player":"Player Name","side":"over",**changes}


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
    history=[{"player_name":"Player Name","home_team":"Alpha","away_team":"Beta","match_date":"2026-12-21","shots":1}]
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
