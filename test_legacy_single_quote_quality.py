"""Legacy single-market quote corruption must not feed ROI or learning."""
import ast
from pathlib import Path
import unittest

from netrattler_autolearn_v36 import load_training_rows
from netrattler_learning_engine import build_learning_events


class LegacyQuoteQualityTests(unittest.TestCase):
    def test_learning_skips_bad_single_quotes_but_keeps_real_and_combo_prices(self):
        base = {"status": "won", "probability": 0.68, "date": "2026-09-12"}
        tips = [
            {**base, "tip_id": "bad", "market": market, "odds": 145.0, "profit_units": 144.0}
            for market in ("1x2", "over25", "over15_ht")
        ] + [
            {**base, "tip_id": "valid", "market": "over25", "odds": "1.45"},
            {**base, "tip_id": "builder", "market": "combo_multi", "odds": 145.0},
        ]
        self.assertEqual([e["pick_key"] for e in build_learning_events(tips, [])], ["valid", "builder"])

    def test_already_stored_corrupt_event_is_excluded_from_training(self):
        class StubDB:
            enabled = True

            def get(self, *args, **kwargs):
                base = {"outcome": 1, "probability": 0.68, "tip_date": "2026-09-12"}
                return [
                    {**base, "market": "over15 ht", "odds": 145.0},
                    {**base, "market": "over25", "odds": 1.45},
                    {**base, "market": "combo_multi", "odds": 145.0},
                ]

        self.assertEqual({r["market"] for r in load_training_rows(db=StubDB())}, {"over25", "combo_multi"})

    def test_league_roi_not_poisoned_by_legacy_wins_or_losses(self):
        p = Path(__file__).with_name("btts_bot.py")
        tree = ast.parse(p.read_text(encoding="utf-8"))
        definitions = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                       and n.name == "calculate_league_performance"]
        self.assertTrue(definitions)
        base = {"league": "League", "date": "2026-09-12"}
        for definition in definitions:
            namespace = {}
            exec(compile(ast.Module(body=[definition], type_ignores=[]), str(p), "exec"), namespace)
            stats = namespace["calculate_league_performance"]([
                {**base, "status": "won", "market": "1x2", "odds": "145,0"},
                {**base, "status": "lost", "market": "over15_ht", "odds": 215},
                {**base, "status": "won", "market": "over25", "odds": 1.45},
                {**base, "status": "won", "market": "combo_multi", "odds": 120},
            ])["League"]
            self.assertEqual((stats["won"], stats["lost"], stats["roi"]), (3, 1, 119.45))
            self.assertEqual(stats["recent"]["roi"], 119.45)


if __name__ == "__main__":
    unittest.main()
