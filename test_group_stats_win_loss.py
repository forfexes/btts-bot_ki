"""Gruppen-Auswertung: Settlement V25 schreibt win/loss, nicht won/lost.

Frueher fragte _ntr_group_stats nur won/lost ab -> Tagesbilanz je Gruppe immer 0,
die Gruppen-Auswertung wurde nie gesendet. Builder ohne echte Quote duerfen
weder 'Profit n/a' noch einen 0.0%-ROI zeigen.
"""
import ast

SRC = open("btts_bot.py", encoding="utf-8").read()
TREE = ast.parse(SRC)
NAMES = {"_ntr_group_stats", "_ntr_calc_stats_from_rows", "_ntr_real_odds",
         "_ntr_profit_units", "_ntr_profit_roi_lines"}


class _Resp:
    ok = True

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return self._rows


def _load(rows, captured):
    nodes = [n for n in TREE.body if (isinstance(n, ast.FunctionDef) and n.name in NAMES)
             or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in {"_NTR_STATUS_NORM", "NTR_MIN_ROI_BASE"} for t in n.targets))]

    class _Req:
        @staticmethod
        def get(url, headers=None, params=None, timeout=None):
            captured.update(params or {})
            return _Resp(rows)

    g = {"SUPABASE_URL": "https://x", "SUPABASE_KEY": "k", "requests": _Req,
         "_ntr_group_key": lambda r: r.get("group_key")}
    exec(compile(ast.Module(nodes, []), "grp", "exec"), g)
    return g


def test_win_loss_statuses_are_counted_and_queried():
    rows = [
        {"status": "win", "odds": "2.0", "group_key": "btts"},
        {"status": "loss", "odds": "1.8", "group_key": "btts"},
        {"status": "void", "odds": "1.9", "group_key": "btts"},
        {"status": "win", "odds": "2.0", "group_key": "over25"},
    ]
    params = {}
    g = _load(rows, params)
    st = g["_ntr_group_stats"]("btts", "2026-12-03")
    assert "win" in params["status"] and "loss" in params["status"]
    assert (st["w"], st["l"], st["v"]) == (1, 1, 1)
    assert st["profit"] == 0.0 and st["priced"] == 2 and st["winrate"] == 50.0


def test_legacy_won_lost_still_counted():
    g = _load([{"status": "won", "odds": "2.5", "group_key": "btts"}], {})
    st = g["_ntr_group_stats"]("btts")
    assert st["w"] == 1 and st["profit"] == 1.5


def test_builder_without_real_odds_has_no_profit_na_line():
    g = _load([{"status": "win", "odds": None, "group_key": "builder"},
               {"status": "loss", "odds": None, "group_key": "builder"}], {})
    st = g["_ntr_group_stats"]("builder")
    text = g["_ntr_profit_roi_lines"](st)
    assert st["w"] == 1 and st["l"] == 1 and st["priced"] == 0
    assert "n/a" not in text and "ROI: " not in text and "Nicht im ROI" in text


def test_partial_priced_base_is_labelled():
    g = _load([{"status": "win", "odds": "2.0", "group_key": "combo"},
               {"status": "loss", "odds": None, "group_key": "combo"}], {})
    text = g["_ntr_profit_roi_lines"](g["_ntr_group_stats"]("combo"))
    assert "Basis 1/2" in text and "+1.00" in text


def test_thin_priced_base_shows_no_roi_percent():
    g = _load([{"status": "loss", "odds": "3.0", "group_key": "builder"}]
              + [{"status": "loss", "odds": None, "group_key": "builder"}] * 4, {})
    text = g["_ntr_profit_roi_lines"](g["_ntr_group_stats"]("builder"))
    assert "-100.0%" not in text and "ROI n/a (nur 1 mit echter Quote)" in text and "Basis 1/5" in text


def test_format_settlement_never_prints_profit_na_for_any_group():
    import netrattler_settlement_v16_final as s
    for group in ("btts", "over25", "builder", "combo"):
        txt = s.format_settlement({"market_group": group, "result_label": "✅", "profit": None,
                                   "tip_payload": {"match": "A vs B", "market": "btts"}, "reason": "x"})
        assert "n/a" not in txt
        assert "Nicht im ROI" in txt
