"""Observed quotes from a named sportsbook must reach the strict original-card guard;
aggregator/feed labels must keep failing closed (no invented bookmaker)."""
import os
import unittest
os.environ.setdefault("NETRATTLER_MATCHUP", "0")
import btts_bot as b
from netrattler_premium_live_bridge import _book_price


class T(unittest.TestCase):
    def test_named_sources_map_to_sportsbooks(self):
        self.assertEqual(b.named_bookmaker_from_source("pinnacle"), "Pinnacle")
        self.assertEqual(b.named_bookmaker_from_source("bet365:odds_data"), "bet365")
        self.assertEqual(b.named_bookmaker_from_source("betfair_ex_eu:odds_data"), "Betfair Exchange")
        self.assertEqual(b.named_bookmaker_from_source("pinnacle:related"), "Pinnacle")

    def test_feeds_and_aggregators_are_not_bookmakers(self):
        for src in ("odds_api", "oddspapi", "odds_history", "observed", "tip_observed", "espn",
                    "apifootball", "bookmaker:odds_data", "", None):
            self.assertEqual(b.named_bookmaker_from_source(src), "", src)

    def test_apply_sets_bookmaker_and_passes_guard(self):
        tip = {"odds": 2.1, "oddsYes": 2.1, "_source": "pinnacle", "_quote_bookmaker": "Pinnacle"}
        with self.assertRaises(ValueError):
            _book_price({k: v for k, v in tip.items() if k != "_quote_bookmaker"})
        b._apply_quote_bookmaker(tip)
        self.assertNotIn("_quote_bookmaker", tip)
        self.assertEqual(_book_price(tip), (2.1, "Pinnacle"))

    def test_apply_never_overwrites_adapter_bookmaker_or_invents_one(self):
        tip = {"bookmaker": "Unibet", "_quote_bookmaker": "Pinnacle"}
        b._apply_quote_bookmaker(tip)
        self.assertEqual(tip["bookmaker"], "Unibet")
        tip = {"odds": 2.0, "_source": "oddspapi", "_quote_bookmaker": ""}
        b._apply_quote_bookmaker(tip)
        self.assertNotIn("bookmaker", tip)
        with self.assertRaises(ValueError):
            _book_price(tip)


if __name__ == "__main__":
    unittest.main()


class LegacySafeFilterE2E(unittest.TestCase):
    def test_kept_tip_carries_named_bookmaker_from_fresh_quote(self):
        orig = b.get_bet365_quote_any_source
        try:
            b.get_bet365_quote_any_source = lambda tip, odds_data=None: (2.0, "pinnacle")
            tips = [{"match": "Arsenal vs Chelsea", "market": "btts", "tip": "Yes", "league": "Premier League",
                     "probability": 70.0}]
            out = b.filter_tips_legacy_safe(tips, market="btts")
        finally:
            b.get_bet365_quote_any_source = orig
        self.assertEqual(len(out), 1)
        if out:
            self.assertEqual(out[0].get("bookmaker"), "Pinnacle")
            self.assertEqual(_book_price(out[0])[1], "Pinnacle")
