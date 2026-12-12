"""Daily Report: keine erfundene 1.5-Fallback-Quote, gleiche Basis fuer 7 Tage und 30 Tage.

Frueher: Tipps ohne profit_units/odds bekamen odds=1.5 -> erfundener Profit; "Monat" war der
Kalendermonat und am Monatsanfang kleiner als die 7-Tage-Basis (ROI 7 Tage vs Monat inkonsistent).
"""
import ast
import unittest

SRC = open("btts_bot.py", encoding="utf-8").read()
TREE = ast.parse(SRC)
NAMES = {"_daily_report_line", "_ntr_calc_stats_from_rows", "_ntr_real_odds", "_ntr_profit_units"}


def _ns():
    nodes = [n for n in TREE.body if (isinstance(n, ast.FunctionDef) and n.name in NAMES)
             or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "_NTR_STATUS_NORM" for t in n.targets))]
    g = {}
    exec(compile(ast.Module(nodes, []), "dr", "exec"), g)
    return g


class DailyReportBasis(unittest.TestCase):
    def test_no_invented_odds(self):
        g = _ns()
        rows = [{"status": "win", "market": "builder", "odds": None, "units": 1},
                {"status": "loss", "market": "builder", "odds": None, "units": 1}]
        line = g["_daily_report_line"](rows, "7 Tage")
        self.assertIn("1/2", line)
        self.assertNotIn("U ", line)  # kein Profit ohne echte Quote
        self.assertNotIn("n/a", line)

    def test_profit_only_priced_with_basis(self):
        g = _ns()
        rows = [{"status": "win", "market": "btts", "odds": "2.0", "units": 1, "profit_units": 1.0},
                {"status": "loss", "market": "builder", "odds": None, "units": 1}]
        line = g["_daily_report_line"](rows, "30 Tage")
        self.assertIn("+1.0U", line)
        self.assertIn("Profit-Basis 1/2", line)

    def test_rolling_window_used(self):
        body = SRC[SRC.index("def send_daily_report"):SRC.index("def send_daily_report") + 4000]
        self.assertIn("timedelta(days=29)", body)  # 30 Tage inkl. heute, wie Footer und Settlement
        self.assertIn("timedelta(days=6)", body)
        self.assertNotIn("odds\", 1.5", body)
        self.assertNotIn("m_won", body)


class DailyReportDue(unittest.TestCase):
    def _g(self):
        nodes = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_daily_report_due"]
        g = {"DAILY_REPORT_HOUR_UTC": 8, "_daily_report_sent_today": lambda now: None}
        exec(compile(ast.Module(nodes, []), "due", "exec"), g)
        return g["_daily_report_due"]

    def test_late_run_still_sends_once(self):
        from datetime import datetime, timezone
        due = self._g()
        t = datetime(2026, 12, 5, 9, 47, tzinfo=timezone.utc)
        self.assertTrue(due(t, sent_today=False))
        self.assertFalse(due(t, sent_today=True))

    def test_not_before_hour(self):
        from datetime import datetime, timezone
        self.assertFalse(self._g()(datetime(2026, 12, 5, 6, 17, tzinfo=timezone.utc), sent_today=False))

    def test_unknown_marker_only_in_window(self):
        from datetime import datetime, timezone
        due = self._g()
        self.assertTrue(due(datetime(2026, 12, 5, 8, 5, tzinfo=timezone.utc)))
        self.assertFalse(due(datetime(2026, 12, 5, 13, 5, tzinfo=timezone.utc)))

    def test_main_uses_due_check(self):
        self.assertIn("if _daily_report_due(now_utc):", SRC)
        self.assertNotIn("if now_utc.hour == 8:\n        send_daily_report()", SRC)


if __name__ == "__main__":
    unittest.main()
