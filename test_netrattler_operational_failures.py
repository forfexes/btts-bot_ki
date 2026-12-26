import json
import urllib.error
import urllib.request
from unittest.mock import Mock, patch
import pytest
import netrattler_post_run_check as monitor
from netrattler_apif_response import checked_response
import netrattler_pending_result_backfill as backfill


def test_provider_error_is_not_empty_success():
    response = Mock(ok=True)
    response.json.return_value = {"errors": {"access": "suspended"}, "response": []}
    with pytest.raises(RuntimeError, match="provider error"):
        checked_response(response)
    response.json.return_value = {"errors": [], "response": []}
    assert checked_response(response) == []


def test_signed_log_redirect_removes_only_cross_host_authorization():
    handler = monitor.LogRedirectHandler()
    req = urllib.request.Request("https://api.github.com/jobs/1/logs", headers={"Authorization": "Bearer fake"})
    redirect = handler.redirect_request(req, None, 302, "Found", {}, "https://logs.example/signed")
    assert redirect.get_header("Authorization") is None
    redirect = handler.redirect_request(req, None, 302, "Found", {}, "https://api.github.com/next")
    assert redirect.get_header("Authorization") == "Bearer fake"


@pytest.mark.parametrize("logs", ["Coverage: btts=no_candidates", None])
def test_monitor_fails_when_coverage_missing_or_unreadable(tmp_path, monkeypatch, logs):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": {"name": "NETRATTLER AI Tipp Bot", "status": "completed", "conclusion": "success"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    with patch.object(monitor, "notify"), patch.object(monitor, "fetch_job_logs") as fetch:
        if logs is None:
            fetch.side_effect = urllib.error.HTTPError("https://example", 403, "Forbidden", {}, None)
        else:
            fetch.return_value = logs
        assert monitor.main() == 1


def test_backfill_uses_explicit_date_and_cross_match_builder_legs():
    tips = [{"tip_id": "builder_without_date", "match_date": "2026-10-24", "created_at": "2026-10-23", "legs": [
        {"match": "A vs B", "market": "shots"}, {"match": "C vs D", "date": "2026-10-25", "market": "over15_ht"}]}]
    plan = backfill.plan(tips)
    assert ("A", "B", False) in plan["2026-10-24"]
    assert ("C", "D", True) in plan["2026-10-25"]


@pytest.mark.parametrize("provider_error, max_req, expected_players, expected_sleeps", [
    ("rateLimit", 8, [1, 1], [65]),  # one existing same-key minute-limit retry, then stop
    ("rateLimit", 2, [1], []),       # exhausted local budget: no retry
    ("HTTP429", 8, [1, 1], [65]),    # a bare throttled response also stops
    ("requests", 8, [1], []),       # daily quota: no wait or retry
])
def test_players_rate_limit_stops_gracefully(monkeypatch, capsys, provider_error,
                                             max_req, expected_players, expected_sleeps):
    import netrattler_apifootball_players as pl
    from types import SimpleNamespace

    def response(body, status=200, headers=None):
        return SimpleNamespace(ok=status == 200, status_code=status,
                               headers=headers or {}, json=lambda: body)

    def fixture(fid, day):
        return {
            "fixture": {"id": fid, "date": f"{day}T16:30:00Z", "status": {"short": "FT"}},
            "league": {"id": 39},
            "teams": {"home": {"id": 100 + fid, "name": f"Home {fid}"},
                      "away": {"id": 200 + fid, "name": f"Away {fid}"}},
        }

    calls, sleeps, list_calls, marker_calls = [], [], [], []
    def get(url, *, headers, params, timeout):
        if url == pl.B + "/fixtures":
            assert params["timezone"] == "UTC"
            assert headers["x-apisports-key"] == "test-key-1"
            list_calls.append(params)
            day = params["date"]
            return response({"errors": [], "response": [fixture(1, day), fixture(2, day)]})
        if url == pl.SB + "/rest/v1/apif_player_match":
            assert params["select"] == "fixture_id,player_id"
            assert params["fixture_id"] == "in.(1,2)"
            assert params["order"] == "fixture_id.asc,player_id.asc"
            assert params["offset"] == 0
            marker_calls.append(params)
            return response([], headers={"Content-Range": "*/0"})
        if url == pl.B + "/fixtures/players":
            assert headers["x-apisports-key"] == "test-key-1"  # no key rotation
            calls.append(params["fixture"])
            if provider_error == "HTTP429":
                return response({}, status=429)
            return response({"errors": {provider_error: "simulated exhausted limit"}, "response": []})
        raise AssertionError(f"unexpected GET: {url}")

    def capacity(url, *, headers, json, timeout):
        assert url == pl.SB + "/rest/v1/rpc/db_size_mb"  # no player/diagnostic write
        assert json == {}
        return response({"mb": 12.0})

    monkeypatch.setattr(pl, "KEYS", ["test-key-1", "test-key-2"])
    monkeypatch.setattr(pl, "SB", "http://mock-db")
    monkeypatch.setattr(pl, "SK", "test-db-key")
    monkeypatch.setattr(pl, "MAX_REQ", max_req)
    monkeypatch.setenv("APIF_REPAIR_RECENT_SHOTS", "1")

    writes = Mock(side_effect=AssertionError("no data write expected"))
    repair = Mock(side_effect=AssertionError("no repair after provider limit"))
    post = Mock(side_effect=capacity)
    monkeypatch.setattr(pl.requests, "get", get)
    monkeypatch.setattr(pl.requests, "post", post)
    monkeypatch.setattr(pl.requests, "patch", writes)
    monkeypatch.setattr(pl, "repair_recent_shots", repair)
    monkeypatch.setattr(pl.time, "sleep", sleeps.append)

    # Real run, fixture verification, marker discovery, player request and limit
    # handling: transport only is mocked.
    assert pl.run() == 0
    assert len(list_calls) == len(marker_calls) == 1
    assert calls == expected_players
    assert sleeps == expected_sleeps
    assert len(list_calls) + len(calls) <= max_req
    post.assert_called_once()
    writes.assert_not_called()
    repair.assert_not_called()

    log = capsys.readouterr().out
    assert f"daily eligible fixtures=2 selected={min(2, max_req - 1)} existing_markers=0" in log
    assert ("stop early with rows=0" in log)
