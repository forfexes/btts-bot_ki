"""Results stored on the day next to a tip day must be loaded (DB only)."""
import netrattler_settlement_v16_final as m

TIP = {"match": "China vs Palestine", "date": "2026-10-01", "market": "over25", "tip": "YES",
       "league": "International - Friendlies"}
ROWS = {
    "2026-10-01": [{"match_date": "2026-10-01", "home_team": "X", "away_team": "Y", "home_score": 1, "away_score": 1}],
    "2026-10-02": [{"match_date": "2026-10-02", "home_team": "China", "away_team": "Palestine",
                    "home_score": 0, "away_score": 5, "league": "Friendlies"}],
}


def _fake(monkeypatch):
    asked, public = [], []

    def paged(table, params, **kwargs):
        if table != "match_results":
            return []
        day = params["match_date"][3:]
        asked.append(day)
        return [dict(r) for r in ROWS.get(day, [])]

    monkeypatch.setattr(m, "sb_get_paged", paged)
    monkeypatch.setattr(m, "public_results", lambda day: public.append(day) or [])
    monkeypatch.setenv("RESULT_PUBLIC_FALLBACK_IF_DB_ROWS_LT", "1")
    return asked, public


def test_next_day_result_is_loaded_and_settles(monkeypatch):
    asked, public = _fake(monkeypatch)
    results = m.load_results(["2026-10-01"], [TIP])
    assert {"2026-09-30", "2026-10-02"} <= set(asked)
    assert m.settle_tip(TIP, results, [])["status"] == "win"
    assert "2026-10-02" not in public and "2026-09-30" not in public


def test_without_open_tips_no_extra_days(monkeypatch):
    asked, _ = _fake(monkeypatch)
    m.load_results(["2026-10-01"])
    assert asked == ["2026-10-01"]

from datetime import date, datetime, timedelta, timezone


def test_public_fallback_rotation_entire_110_day_horizon():
    days = [(date(2026, 12, 29) - timedelta(days=i)).isoformat() for i in range(110)]
    start = datetime(2026, 12, 30, 13, 20, tzinfo=timezone.utc)
    # Actual scheduled hours: 13:20 and 23:20, alternating by day.
    seen = set()
    for i in range(14):
        now = start + timedelta(days=i // 2, hours=10 * (i % 2))
        chosen = m._select_uncovered_public_days(days + [days[-1]], 10, now)
        assert len(chosen) == len(set(chosen)) == 10
        assert set(sorted(days)[-2:]) <= set(chosen)
        assert set(chosen) <= set(days)
        assert m._select_uncovered_public_days(list(reversed(days)), 10, now) == chosen
        seen.update(chosen)
    assert seen == set(days)
    assert m._select_uncovered_public_days(days, 0, start) == []
    assert m._select_uncovered_public_days([], 10, start) == []
    assert m._select_uncovered_public_days(days[:2], 10, start) == sorted(days[:2])
    # Even a one-day cap must rotate rather than permanently choose newest.
    assert m._select_uncovered_public_days(days, 1, start) != m._select_uncovered_public_days(days, 1, start + timedelta(hours=10))


def test_covered_dates_do_not_consume_budget_and_low_rows_unchanged(monkeypatch):
    dates = [(date(2026, 10, 10) + timedelta(days=i)).isoformat() for i in range(8)]
    uncovered = set(dates[:4])
    covered = set(dates[4:7])
    low = dates[-1]
    tips = [{"match": "China vs Palestine", "date": day, "market": "over25", "tip": "YES",
             "league": "International - Friendlies"} for day in dates]
    public_calls = []
    def result(day, home, away, hs, aws):
        return {"match_date": day, "home_team": home, "away_team": away,
                "home_score": hs, "away_score": aws, "league": "Friendlies"}
    def paged(table, params, **kwargs):
        if table != "match_results":
            return []
        day = params["match_date"][3:]
        if day in uncovered:
            return [result(day, "X", "Y", 1, 1)]
        if day in covered:
            return [result(day, "China", "Palestine", 0, 5)]
        return []
    def public(day):
        public_calls.append(day)
        # Return an unrelated fixture, not an inferred result for the wanted game.
        return [result(day, "Other Home", "Other Away", 1, 0)]
    monkeypatch.setattr(m, "sb_get_paged", paged)
    monkeypatch.setattr(m, "public_results", public)
    monkeypatch.setattr(m, "NOW", datetime(2026, 12, 30, 13, 20, tzinfo=timezone.utc))
    monkeypatch.setenv("RESULT_PUBLIC_FALLBACK_IF_DB_ROWS_LT", "1")
    monkeypatch.setenv("RESULT_PUBLIC_FALLBACK_UNCOVERED_MAX_DAYS", "2")
    output = m.load_results(dates, tips)
    assert len(public_calls) == 3
    assert low in public_calls
    assert len(uncovered & set(public_calls)) == 2
    assert not (covered & set(public_calls))
    assert m.settle_tip(tips[4], output, [])["status"] == "win"
    # No exact result was supplied by the selected additional sources.
    assert m.settle_tip(tips[0], output, [])["status"] not in {"win", "loss"}
    # No-tip call: original low-DB behavior only; no adjacent/public older calls.
    public_calls.clear()
    m.load_results(dates)
    assert public_calls == [low]
    # Zero capped budget still preserves legacy low-DB behavior.
    public_calls.clear()
    monkeypatch.setenv("RESULT_PUBLIC_FALLBACK_UNCOVERED_MAX_DAYS", "0")
    m.load_results(dates, tips)
    assert public_calls == [low]
