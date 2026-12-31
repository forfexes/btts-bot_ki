from datetime import datetime, timezone, timedelta
import netrattler_coverage_watchdog as w

NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)

def iso(h):
    return (NOW - timedelta(hours=h)).isoformat()

def test_fresh_sources_ok():
    latest = {s: iso(1) for s in w.EXPECTED_SOURCES}
    assert w.stale_sources(latest, NOW) == []

def test_missing_and_stale_reported():
    latest = {s: iso(1) for s in w.EXPECTED_SOURCES}
    latest["bwin"] = iso(30)
    del latest["kambi"]
    bad = w.stale_sources(latest, NOW)
    assert any(b.startswith("bwin") for b in bad) and any(b.startswith("kambi") for b in bad)

def test_missing_markets():
    assert w.missing_markets({"1x2": 5, "btts": 0, "totals_2_5": 3}) == ["btts"]


def test_unverified_counts_not_reported_as_zero():
    assert w.missing_markets({"1x2": None, "btts": 0}) == ["btts"]


def test_coverage_watchdog_distinguishes_http_empty_and_missing_count():
    from unittest.mock import patch
    from types import SimpleNamespace

    def response(status, rows=None, count=None):
        return SimpleNamespace(ok=200 <= status < 300, status_code=status,
                               json=lambda: rows, headers={} if count is None else {"content-range": count})

    def get(*args, **kwargs):
        params = kwargs["params"]
        if "source" in params:
            source = params["source"].split(".", 1)[1]
            if source == "kambi":
                return response(403)
            if source == "bwin":
                return response(200, [])
            if source == "1xbet_platform":
                return response(200, [{}])
            return response(200, [{"imported_at": datetime.now(timezone.utc).isoformat()}])
        market = params["market"].split(".", 1)[1]
        return {"1x2": response(402), "btts": response(200, count="*/0"),
                "totals_2_5": response(200)}[market]

    with patch.object(w.requests, "get", side_effect=get), \
            patch.object(w.requests, "post") as post, \
            patch.dict(w.os.environ, {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_GROUP_ALERTS": ""}):
        result = w.run()
    assert result["market_rows_today"] == {"1x2": None, "btts": 0, "totals_2_5": None}
    assert result["source_read_errors"] == {"kambi": "http_403", "1xbet_platform": "missing_timestamp"}
    assert result["market_read_errors"] == {"1x2": "http_402", "totals_2_5": "count_unavailable"}
    assert "kambi: no rows" not in result["issues"]
    assert "bwin: no rows" in result["issues"]
    assert "market 1x2: 0 rows today" not in result["issues"]
    assert "market btts: 0 rows today" in result["issues"]
    assert "market totals_2_5: 0 rows today" not in result["issues"]
    assert post.call_count == 1
    assert post.call_args.kwargs["json"]["info"] == result


def test_market_count_header_missing_or_non_numeric_is_unknown():
    from types import SimpleNamespace
    from unittest.mock import patch
    for header in ("", "0-0/*", "0-0/not-a-count", "7", "0-0/-1"):
        response = SimpleNamespace(ok=True, headers={"content-range": header})
        with patch.object(w.requests, "get", return_value=response):
            assert w._market_count("1x2", "2026-12-31") == (None, "count_unavailable")
    response = SimpleNamespace(ok=True, headers={"content-range": "0-0/27"})
    with patch.object(w.requests, "get", return_value=response):
        assert w._market_count("1x2", "2026-12-31") == (27, None)


def test_read_exceptions_invalid_data_and_empty_are_distinct():
    from types import SimpleNamespace
    from unittest.mock import patch
    with patch.object(w.requests, "get", side_effect=w.requests.exceptions.ConnectionError("offline")):
        assert w._get("odds_history") == (None, "request_failed")
        assert w._market_count("1x2", "2026-12-31") == (None, "request_failed")
    with patch.object(w.requests, "get", return_value=SimpleNamespace(ok=True, json=lambda: {})):
        assert w._get("odds_history") == (None, "invalid_rows")
    with patch.object(w.requests, "get", return_value=SimpleNamespace(ok=True, json=lambda: [])):
        assert w._get("odds_history") == ([], None)

def test_invalid_json_is_not_empty():
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    response = SimpleNamespace(ok=True, json=Mock(side_effect=ValueError("bad json")))
    with patch.object(w.requests, "get", return_value=response):
        assert w._get("odds_history") == (None, "invalid_json")
