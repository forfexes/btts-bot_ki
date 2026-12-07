from datetime import date

import btts_bot as bot


def _row(status, odds, day="2026-12-01", **kw):
    return {"status": status, "odds": odds, "units": 1.0, "profit_units": None,
            "market": "btts", "league": "L", "date": day, **kw}


def test_current_and_legacy_status_values_count():
    st = bot._ntr_overall_stats_from_rows(
        [_row("win", "2.0"), _row("won", "1.5", "2026-05-01"), _row("loss", "1.8"), _row("pending", "1.8")],
        date(2026, 12, 7))
    assert (st["won"], st["lost"], st["pending"]) == (2, 1, 1)
    assert st["month"]["total"] == 2 and st["month"]["name"] == "Letzte 30 Tage"


def test_win_without_real_odds_adds_no_units():
    st = bot._ntr_overall_stats_from_rows([_row("win", None), _row("win", "2.0")], date(2026, 12, 7))
    assert st["won"] == 2 and st["priced"] == 1
    assert st["roi_units"] == 1.0
