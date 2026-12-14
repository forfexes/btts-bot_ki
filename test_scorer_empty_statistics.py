"""An empty "statistics" list from API-Football must not abort a league's scorer tips."""
import btts_bot as b


def test_empty_statistics_list(monkeypatch):
    b.SCORER_CACHE.clear()
    monkeypatch.setattr(b, "_af_request", lambda *a, **k: [{"player": {"id": 1, "name": "X"}, "statistics": []}])
    rows = b.get_top_scorers(999, 2026)
    assert rows[0]["name"] == "X" and rows[0]["goals_total"] == 0
    b.SCORER_CACHE.clear()
