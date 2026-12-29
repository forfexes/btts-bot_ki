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


# Actual report/sender functions; do not import the production bot module or
# trigger settings, DB, Telegram or startup behavior during this offline test.
def _daily_report_test_scope(responses, *, stats_chat="-100111"):
    import ast
    from datetime import datetime, timezone, timedelta
    from pathlib import Path
    from types import SimpleNamespace
    import os, re
    tree = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    funcs = [node for node in tree.body if isinstance(node, ast.FunctionDef)
             and node.name in ("_ntr_send_telegram_impl", "send_daily_report")]
    assert len(funcs) == 2
    post = Mock(side_effect=responses)
    read = Mock(return_value=SimpleNamespace(ok=True, json=lambda: [{"status":"win","league":"test"}]))
    scope = dict(
        os=os, json=json, re=re, datetime=datetime, timezone=timezone, timedelta=timedelta,
        requests=SimpleNamespace(post=post, get=read), TELEGRAM_TOKEN="fake-test-token",
        TELEGRAM_CHAT_ID="-100999", SUPABASE_URL="https://mock-db.invalid",
        SUPABASE_KEY="test-key", log=Mock(), _LAST_TELEGRAM_SEND={"message_id":12},
        _ntr_telegram_rate_wait=Mock(), _TELEGRAM_CHAT_LAST_SENT_AT={},
        _ntr_enhance_message_with_stats=lambda text, chat: text,
        _ntr_strip_duplicate_group_footer=lambda text: text,
        _daily_report_line=lambda *a: "", _ntr_calc_stats_from_rows=lambda *a: {"w":1,"settled":1},
        _auto_void_old_pending=Mock(), _ntr_explicit_stats_group_chat=lambda:stats_chat,
    )
    exec(compile(ast.Module(body=funcs,type_ignores=[]),"btts_bot.py","exec"),scope)
    return scope, post, read


def _daily_report_response(status=200, *, api_ok=True, receipt_chat=-100111, message_id=12):
    from types import SimpleNamespace
    return SimpleNamespace(ok=status==200, status_code=status, text="mock error",
                           json=lambda:{"ok":api_ok,"result":{"chat":{"id":receipt_chat},
                                                            "message_id":message_id}})


def test_daily_report_exact_target_and_positive_id():
    response = _daily_report_response()
    scope, post, read = _daily_report_test_scope([response])
    assert scope["send_daily_report"]() is True
    post.assert_called_once()
    read.assert_called_once()
    assert post.call_args.kwargs["json"]["chat_id"] == "-100111"
    assert scope["_LAST_TELEGRAM_SEND"]["receipt_chat_id"] == "-100111"
    assert scope["_LAST_TELEGRAM_SEND"]["message_id"] == 12


def test_daily_report_ambiguous_or_failed_receipt_never_redirects_or_retries():
    variants = [
        _daily_report_response(receipt_chat=-100999), _daily_report_response(receipt_chat=None),
        _daily_report_response(api_ok=False), _daily_report_response(message_id=0),
        _daily_report_response(message_id=True), _daily_report_response(message_id="12"),
        *[_daily_report_response(status) for status in (400,403,422,429,500)],
        RuntimeError("simulated unknown transport outcome"),
    ]
    for response in variants:
        scope, post, read = _daily_report_test_scope([response])
        assert scope["send_daily_report"]() is False
        post.assert_called_once()
        assert post.call_args.kwargs["json"]["chat_id"] == "-100111"
        assert not scope["_LAST_TELEGRAM_SEND"]
        assert not any("Daily Report von Telegram bestätigt" in str(call.args)
                       for call in scope["log"].call_args_list)
    scope, post, _ = _daily_report_test_scope([], stats_chat="")
    assert scope["send_daily_report"]() is None
    post.assert_not_called()


def test_daily_report_change_preserves_legacy_sender_fallback():
    scope, post, _ = _daily_report_test_scope([
        _daily_report_response(400), _daily_report_response(receipt_chat=-100999)])
    assert scope["_ntr_send_telegram_impl"]("legacy", "-100111") == 12
    assert post.call_count == 2
    assert post.call_args.kwargs["json"]["chat_id"] == "-100999"


def test_group_performance_report_never_claims_unverified_fixture_pause():
    """Reports historical performance; existing tips or date are not a schedule."""
    import ast
    from datetime import datetime, timezone
    from pathlib import Path
    from unittest.mock import patch
    tree = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name == "_send_daily_auswertung_to_all_groups"]
    assert len(funcs) == 1
    code = compile(ast.Module(body=funcs, type_ignores=[]), "<group report>", "exec")

    # December run #1924 had three confirmed new corner cards immediately
    # before the historical-performance report. No schedule evidence enters
    # this report, in December or during the former June/July notices.
    for month, day in ((12, 26), (6, 8), (6, 26), (7, 26)):
        for has_history in (True, False):
            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls(2026,month,day,14,47,tzinfo=timezone.utc)
            receipt = {}
            delivered = []
            def sender(msg, chat, *, exact_target):
                assert exact_target is True
                delivered.append((msg, chat))
                receipt.update(message_id=7, receipt_chat_id=chat)
                return 7
            stats = {"total":3, "pct":67, "won":2, "lost":1,
                     "roi":1.25, "priced":3, "month_total":0,
                     "top_leagues":[]}
            read = Mock(return_value=stats if has_history else None)
            logger = Mock()
            scope = {
                "TELEGRAM_GROUPS":{"corners":"corner-test"},
                "_get_market_stats_from_supabase":read,
                "_LAST_TELEGRAM_SEND":receipt,
                "_ntr_send_telegram_impl":sender, "log":logger,
                "env":lambda key, default="":"true" if key=="SEND_EMPTY_PERFORMANCE_CARDS" else default,
            }
            with patch("datetime.datetime",Clock):
                exec(code, scope)
                scope["_send_daily_auswertung_to_all_groups"]({"corners":3})
            read.assert_called_once_with("corners")
            assert len(delivered)==1
            msg, chat = delivered[0]
            assert chat=="corner-test"
            assert "spielfrei" not in msg.lower() and "morgen wieder" not in msg.lower()
            assert "WM 2026" not in msg and "täglich Tipps" not in msg
            assert "Corner Sniper" in msg
            if has_history:
                assert "67%" in msg and "+1.25 Units" in msg and "3 ausgewertete Tipps" in msg
            else:
                assert "Mindestens 3 ausgewertete Tipps nötig." in msg
            logger.assert_any_call("Gruppen-Auswertung route=corners status=confirmed", "INFO")
            assert logger.call_args.args == ("Gruppen-Auswertung bestätigt: 1/1 Gruppen", "INFO")
