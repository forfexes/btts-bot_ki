import unittest
from unittest.mock import patch
import btts_bot as b


# Synthetic native source envelope. The previous decimal/name-only test was
# not the real Arcadia American format and had no source identity evidence.
PARENT = 987654


class _R:
    def __init__(self, js):
        self._js, self.ok = js, True
    def json(self):
        return self._js


def child(mid, desc):
    return {"id": mid, "parentId": PARENT, "special": {"description": desc},
            "participants": [{"id":mid*10+1, "name":"Yes"}, {"id":mid*10+2, "name":"No"}]}


def outcome(mid, period, price):
    return {"matchupId":mid, "type":"moneyline", "period":period,
            "prices":[{"designation": "yes", "participantId":mid*10+1, "price":price}]}


def fake_get(url, **kw):
    if url.endswith("/markets/related/straight"):
        return _R([{"matchupId":PARENT, "type":"total", "period":0,
                    "prices":[{"designation":"over", "points":2.5, "price":-110}]}])
    if url.endswith("/related"):
        return _R([
            child(11, "Both Teams To Score & Match Result"),
            child(12, "Both Teams To Score"),
            child(13, "Both Teams To Score & Over 3.5"),
            child(14, "Both Teams To Score - 1st Half"),
        ])
    if url.endswith("/11/markets/straight"):
        return _R([outcome(11,0,500)])
    if url.endswith("/12/markets/straight"):
        return _R([outcome(12,0,-120)])
    if url.endswith("/13/markets/straight"):
        return _R([outcome(13,0,340)])
    if url.endswith("/14/markets/straight"):
        return _R([outcome(14,1,260)])
    return _R([])


class PlainBtts(unittest.TestCase):
    def setUp(self):
        b._PIN_ODDS_CACHE.clear()

    def test_only_plain_btts_market_sets_btts_yes(self):
        with patch.object(b.requests, "get", side_effect=fake_get) as get:
            r = b.fetch_pinnacle_match_odds(PARENT)
        self.assertEqual(r["btts_yes"], 1.8333) # exact native -120 American conversion
        self.assertEqual(r["btts_yes_ht"], 3.6) # period-1 market stays the half-time quote
        self.assertEqual(r["over_25"], 1.9091)
        self.assertNotIn("btts_over25_yes", r)
        self.assertNotIn("_correlated_market_observation", r)
        self.assertNotIn("quote_id", r)
        self.assertEqual(get.call_count, 4) # native base + related + exact two children only

    def test_explicit_half_label_cannot_set_full_time_if_wrong_period(self):
        def wrong_period(url, **kw):
            if url.endswith("/14/markets/straight"):
                return _R([outcome(14,0,260)])
            return fake_get(url, **kw)
        with patch.object(b.requests,"get",side_effect=wrong_period):
            r = b.fetch_pinnacle_match_odds(PARENT)
        self.assertEqual(r["btts_yes"], 1.8333)
        self.assertNotIn("btts_yes_ht", r)
        self.assertNotIn("btts_over25_yes", r)


if __name__ == "__main__":
    unittest.main()
