"""Execute the production cap block with an offline Supabase double."""
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock

import pytest

from netrattler_coverage_watchdog_v37 import build_report


def run_cap(status=200, total="0-0/2", generated=0, error=None):
    src = Path(__file__).with_name("btts_bot.py").read_text()
    start = src.rindex('        _combo_daily_max =')
    end = src.index('            combo = generate_multi_combo_bets', start)
    code = dedent(src[start:end]) + '    attempted.append(n)\n    generated += 1\n'
    api = Mock()
    api.get.side_effect = error
    api.get.return_value = Mock(ok=status == 200, status_code=status,
                                headers={"Content-Range": total}, json=lambda: [{"id": 1}])
    state = dict(_combo_sizes=[3, 4, 5], requests=api, SUPABASE_URL="https://example.invalid",
                 SUPABASE_KEY="offline", target_date="2026-12-29", log=Mock(), generated=generated,
                 env=lambda _, default: default, attempted=[], _combo_cap={})
    exec(code, state)
    return state


def test_full_cap_is_not_an_empty_pool():
    state = run_cap()
    assert state["attempted"] == []
    report = build_report(stage_diag={"combo_cap": state["_combo_cap"]})
    assert report["problems"]["combo_multi"] == "daily_limit_reached"
    assert report["problems"]["builder"] == "no_candidates"
    assert report["before_filter"]["combo_multi"] == 0


def test_one_remaining_delivery_stops_the_same_run():
    state = run_cap(total="0-0/1")
    assert state["attempted"] == [3]
    assert state["requests"].get.call_args.kwargs["headers"]["Prefer"] == "count=exact"


@pytest.mark.parametrize("kwargs", [dict(status=503), dict(total="0-0/*"), dict(total=""),
                                     dict(total="0-0/0"), dict(error=TimeoutError())])
def test_unknown_cap_fails_closed(kwargs):
    assert run_cap(**kwargs)["attempted"] == []


def test_unknown_or_partial_evidence_never_explains_away_missing_tickets():
    for diag in ({}, {"used": 1, "limit": 2}, {"used": None, "limit": 2}, {"used": 0, "limit": 0}):
        report = build_report(stage_diag={"combo_cap": diag})
        assert report["problems"]["combo_multi"] == "no_candidates"


def test_empty_day_and_partial_response():
    from netrattler_combo_cap import daily_count
    http = Mock()
    http.get.return_value = Mock(status_code=200, headers={"Content-Range": "*/0"}, json=lambda: [])
    assert daily_count(http, "url", "key", "day") == 0
    http.get.return_value = Mock(status_code=206, headers={"Content-Range": "0-0/51"},
                                 json=lambda: [{"id": 7}])
    assert daily_count(http, "url", "key", "day") == 51
