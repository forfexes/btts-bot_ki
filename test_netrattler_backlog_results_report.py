import unittest
import netrattler_backlog_results_report as R


def fx(day, h, a, ft, ht, status="FT"):
    return {"fixture": {"date": day + "T15:00:00+00:00", "status": {"short": status}}, "teams": {"home": {"name": h}, "away": {"name": a}},
            "score": {"fulltime": {"home": ft[0], "away": ft[1]}, "halftime": {"home": ht[0], "away": ht[1]}}}


class BacklogTests(unittest.TestCase):
    idx = R.build_index([fx("2026-11-08", "Farense", "Benfica II", (2, 1), (1, 1)), fx("2026-11-08", "Café FC", "Ünion", (0, 0), (0, 0)),
                         fx("2026-11-08", "Live", "Game", (1, 0), (0, 0), status="1H")])

    def test_exact_match_and_markets(self):
        tip = {"match": "Farense vs Benfica II", "date": "2026-11-08"}
        hit, _ = R.resolve(tip, self.idx)
        self.assertEqual(R.evaluate("1x2", "1", hit[1], hit[2])[0], "won")
        self.assertEqual(R.evaluate("over25", "YES", hit[1], hit[2])[0], "won")
        self.assertEqual(R.evaluate("btts", "NO", hit[1], hit[2])[0], "lost")
        self.assertEqual(R.evaluate("over15_ht", "Over 1.5 Tore HT", hit[1], hit[2])[0], "won")

    def test_accents_and_unfinished_and_unknown(self):
        self.assertIsNotNone(R.resolve({"match": "Cafe FC vs Union", "date": "2026-11-09"}, self.idx)[0])
        self.assertIsNone(R.resolve({"match": "Live vs Game", "date": "2026-11-08"}, self.idx)[0])
        self.assertIsNone(R.resolve({"match": "Farense vs Benfica", "date": "2026-11-08"}, self.idx)[0])
        self.assertIsNone(R.resolve({"match": "Farense vs Benfica II", "date": "2026-11-20"}, self.idx)[0])
        self.assertIsNone(R.evaluate("1x2", "maybe", (1, 0), None)[0])

    def test_ambiguous(self):
        idx = R.build_index([fx("2026-11-08", "A", "B", (1, 1), (0, 0)), fx("2026-11-09", "A", "B", (2, 2), (1, 1))])
        self.assertEqual(R.resolve({"match": "A vs B", "date": "2026-11-08"}, idx)[1], "ambiguous fixture match")


class SofaShape(unittest.TestCase):
    def test_sofascore_shape(self):
        import unittest.mock as m
        ev = {"status": {"type": "finished"}, "startTimestamp": 1794000000, "homeTeam": {"name": "A"}, "awayTeam": {"name": "B"},
              "homeScore": {"normal": 2, "period1": 1}, "awayScore": {"normal": 1, "period1": 0}}
        resp = m.Mock(); resp.json.return_value = {"events": [ev, {"status": {"type": "notstarted"}}]}; resp.raise_for_status = lambda: None
        with m.patch.object(R.requests, "get", return_value=resp):
            fx_ = R.sofascore_fixtures("2026-11-08")
        self.assertEqual(len(fx_), 1)
        idx = R.build_index(fx_)
        self.assertEqual(list(idx.values())[0][0][1:], ((2, 1), (1, 0)))


if __name__ == "__main__":
    unittest.main()
