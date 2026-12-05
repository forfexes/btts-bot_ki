"""Legacy-Marktstatistik: win/won + loss/lost erkannt, ROI nur aus echten Quoten (keine 1.5-Ersatzquote)."""
import btts_bot as b


def test_unit_profit_ignores_rows_without_real_odds():
    rows = [
        {"status": "win", "odds": "2.0", "units": 1},
        {"status": "won", "odds": "1,5", "units": 2},
        {"status": "loss", "odds": 1.8},
        {"status": "lost", "odds": None},   # ohne Quote: nicht im ROI
        {"status": "win", "odds": "n/a"},   # ungueltig: nicht im ROI
        {"status": "win", "odds": 1.0},     # 1.0 ist keine echte Quote
    ]
    prof, priced = b._ntr_legacy_unit_profit(rows)
    assert priced == 3
    assert abs(prof - (1.0 + 1.0 - 1.0)) < 1e-9


def test_unit_profit_empty():
    assert b._ntr_legacy_unit_profit([]) == (0.0, 0)


def test_legacy_market_stats_accepts_win_loss_statuses(monkeypatch):
    class R:
        ok = True
        def json(self):
            return [
                {"status": "win", "odds": "2.0", "units": 1, "date": "2099-01-02", "league": "L"},
                {"status": "loss", "odds": "1.9", "units": 1, "date": "2099-01-02", "league": "L"},
                {"status": "win", "odds": None, "units": 1, "date": "2099-01-02", "league": "L"},
            ]
    monkeypatch.setattr(b, "SUPABASE_URL", "https://x", raising=False)
    monkeypatch.setattr(b, "SUPABASE_KEY", "k", raising=False)
    monkeypatch.setattr(b, "_ntr_market_stats_from_settlements", lambda m: None)
    monkeypatch.setattr(b.requests, "get", lambda *a, **k: R())
    st = b._get_market_stats_from_supabase("btts")
    assert st["won"] == 2 and st["lost"] == 1 and st["total"] == 3
    assert st["priced"] == 2 and st["roi"] == 0.0
    assert st["top_leagues"] and st["top_leagues"][0][2] == 3
