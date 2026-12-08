"""A refusing source is asked once per run, never retried through a browser."""
from datetime import date

import btts_bot as b


class _Resp:
    def __init__(self, status):
        self.status_code, self.ok, self.text = status, status < 400, ""


def _fake(monkeypatch, status):
    calls = []
    monkeypatch.setattr(b.requests, "get", lambda url, **kw: calls.append(url) or _Resp(status))
    monkeypatch.setattr(b, "scrape_with_playwright", lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser retry")))
    return calls


def test_worldfootball_403_pauses_source(monkeypatch):
    calls = _fake(monkeypatch, 403)
    monkeypatch.setattr(b, "WORLDFOOTBALL_BLOCKED", False)
    monkeypatch.setattr(b, "_WORLDFOOTBALL_PAGES", {})
    for home, league in (("A", "Bundesliga"), ("B", "Bundesliga"), ("C", "Serie A")):
        assert b.get_worldfootball_referee(home, "Z", league, date(2026, 12, 8)) is None
    assert len(calls) == 1


def test_scoutingstats_refusal_pauses_source(monkeypatch):
    calls = _fake(monkeypatch, 404)
    monkeypatch.setattr(b, "SCOUTINGSTATS_BLOCKED", False)
    monkeypatch.setattr(b, "SCOUTINGSTATS_CACHE", {})
    for home in ("A", "B", "C"):
        assert b.get_scoutingstats_prediction(home, "Z", date(2026, 12, 8)) is None
    assert len(calls) == 2  # API once, page once


def test_group_line_without_real_quote_has_no_profit(monkeypatch):
    monkeypatch.setattr(b, "_ntr_group_stats", lambda *a: {"w": 1, "l": 2, "winrate": 33.3, "priced": 0,
                                                           "settled": 3, "profit": 0.0, "roi": 0.0})
    line = b._ntr_group_summary_text("builder")
    assert "0.00u" not in line and "ROI 0.0%" not in line and "nicht im ROI" in line
