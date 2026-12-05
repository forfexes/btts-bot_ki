"""odds_history: identische Kambi-Markenpreise nur einmal speichern (Speicherbudget), abweichende behalten."""
import os
import unittest

import netrattler_odds_harvester as h


def _r(book, odds, sel="Over", market="totals_2_5", source="kambi"):
    return {"source": source, "match_id": "m1", "market": market, "selection": sel, "bookmaker": book,
            "captured_date": "2026-12-05", "odds": odds, "raw": {"line": 2.5}}


class KambiCollapse(unittest.TestCase):
    def test_identical_prices_collapse_deterministically(self):
        rows = [_r("kambi_ub", 1.9), _r("kambi_888", 1.9), _r("kambi_leo", 1.9)]
        out = h._collapse_kambi_brands(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["bookmaker"], "kambi_888")
        self.assertEqual(out[0]["raw"]["same_price_brands"], ["kambi_leo", "kambi_ub"])
        self.assertEqual(out[0]["odds"], 1.9)

    def test_different_price_kept(self):
        rows = [_r("kambi_ub", 1.9), _r("kambi_888", 1.95)]
        out = h._collapse_kambi_brands(rows)
        self.assertEqual(sorted(x["odds"] for x in out), [1.9, 1.95])

    def test_other_sources_and_selections_untouched(self):
        rows = [_r("pinnacle", 1.9, source="pinnacle"), _r("bet365", 1.9, source="pinnacle"),
                _r("kambi_ub", 1.9, sel="Under"), _r("kambi_ub", 1.9, sel="Over")]
        out = h._collapse_kambi_brands(rows)
        self.assertEqual(len(out), 4)

    def test_opt_out(self):
        os.environ["NETRATTLER_KAMBI_KEEP_ALL_BRANDS"] = "1"
        try:
            self.assertEqual(len(h._collapse_kambi_brands([_r("a", 1.9), _r("b", 1.9)])), 2)
        finally:
            del os.environ["NETRATTLER_KAMBI_KEEP_ALL_BRANDS"]


if __name__ == "__main__":
    unittest.main()
