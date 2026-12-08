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
