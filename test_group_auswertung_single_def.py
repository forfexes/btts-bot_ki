"""Gruppen-Auswertung im Tipps-Modus.

Ein Legacy-Duplikat von _get_market_stats_from_supabase/_send_daily_auswertung_to_all_groups
weiter unten in btts_bot.py ueberschrieb die moderne Settlement-basierte Version: es zaehlte
nur won/lost (Settlement schreibt win/loss), rechnete Altquoten wie 189 in den ROI und liess
Builder/Over1.5HT/Props aus. Builder ohne echte Gesamtquote duerfen keinen Profit zeigen.
"""
import ast
import unittest

SRC = open("btts_bot.py", encoding="utf-8").read()
TREE = ast.parse(SRC)


def _defs(name):
    return [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name]


def _load(stats_by_market, sent):
    names = {"_send_daily_auswertung_to_all_groups"}
    nodes = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name in names]
    receipt = {}
    def exact_sender(msg, chat, *, exact_target):
        assert exact_target is True
        sent.append((chat, msg))
        receipt.update(message_id=1, receipt_chat_id=str(chat))
        return 1
    g = {
        "TELEGRAM_GROUPS": {"over25": "c_o25", "builder": "c_b", "btts": "c_btts"},
        "_get_market_stats_from_supabase": lambda m: stats_by_market.get(m),
        "_ntr_send_telegram_impl": exact_sender,
        "log": lambda *a, **k: None,
        "env": lambda k, d=None: d,
        "_LAST_TELEGRAM_SEND": receipt,
    }
    exec(compile(ast.Module(nodes, []), "grp", "exec"), g)
    return g


def _ms(**kw):
    base = {"won": 6, "lost": 4, "total": 10, "pct": 60, "roi": 2.5, "month_name": "Dezember",
            "month_won": 3, "month_lost": 1, "month_total": 4, "month_pct": 75, "month_roi": 1.2,
            "top_leagues": []}
    base.update(kw)
    return base


class GroupAuswertungTests(unittest.TestCase):
    def test_single_definitions(self):
        self.assertEqual(len(_defs("_get_market_stats_from_supabase")), 1)
        self.assertEqual(len(_defs("_send_daily_auswertung_to_all_groups")), 1)

    def test_effective_stats_use_settlement_source(self):
        fn = _defs("_get_market_stats_from_supabase")[0]
        self.assertIn("_ntr_market_stats_from_settlements", ast.unparse(fn))

    def test_builder_group_is_covered(self):
        fn = _defs("_send_daily_auswertung_to_all_groups")[0]
        body = ast.unparse(fn)
        for grp in ("builder", "over15_ht", "props"):
            self.assertIn(f"'{grp}'", body)

    def test_unpriced_builder_has_no_profit_line(self):
        sent = []
        g = _load({"builder": _ms(priced=0, month_priced=0, roi=0.0, month_roi=0.0)}, sent)
        g["_send_daily_auswertung_to_all_groups"]()
        msg = dict(sent)["c_b"]
        self.assertIn("Nicht im ROI", msg)
        self.assertNotIn("Profit", msg)
        self.assertNotIn("n/a", msg)
        self.assertNotIn("+0.0U", msg)

    def test_priced_group_shows_profit(self):
        sent = []
        g = _load({"over25": _ms(priced=10, month_priced=4)}, sent)
        g["_send_daily_auswertung_to_all_groups"]()
        msg = dict(sent)["c_o25"]
        self.assertIn("Profit: <b>+2.5 Units</b>", msg)
        self.assertIn("+1.2U", msg)
        self.assertNotIn("Nicht im ROI", msg)

    def test_partial_quote_coverage_names_its_basis(self):
        sent = []
        g = _load({"builder": _ms(total=95, priced=12, month_total=95, month_priced=12)}, sent)
        g["_send_daily_auswertung_to_all_groups"]()
        msg = dict(sent)["c_b"]
        self.assertIn("Basis 12/95 mit echter Quote", msg)
        self.assertIn("(Basis 12/95)", msg)

    def test_rolling_window_is_not_labelled_as_calendar_month(self):
        nodes = _defs("_ntr_market_stats_from_settlements")
        row = {"bets": 10, "wins": 6, "losses": 4, "profit": 1.0, "priced": 10}
        g = {"_ntr_get_group_perf": lambda m: {"year": row, "month": row},
             "_ntr_float": lambda v, d=0.0: float(v if v is not None else d)}
        exec(compile(ast.Module(nodes, []), "ms", "exec"), g)
        self.assertEqual(g["_ntr_market_stats_from_settlements"]("builder")["month_name"], "Letzte 30 Tage")


if __name__ == "__main__":
    unittest.main()
