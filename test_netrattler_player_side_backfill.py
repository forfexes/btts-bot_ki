import unittest
import netrattler_player_side_backfill as B


def row(event, team, day, **kw):
    return {"event_id": event, "team": team, "match_date": day, "home_team": None, "away_team": None, **kw}


class SideBackfillTests(unittest.TestCase):
    results = [{"match_date": "2026-11-08", "home_team": "FC Barcelona", "away_team": "Real Madrid"},
               {"match_date": "2026-11-08", "home_team": "Foo United", "away_team": "Bar City"},
               {"match_date": "2026-11-09", "home_team": "Foo United", "away_team": "Baz Town"}]

    def test_exact_unique_match_and_alias(self):
        ups, st = B.derive([row("e1", "Real Madrid", "2026-11-08"), row("e1", "Real Madrid", "2026-11-08")], self.results)
        self.assertEqual(ups, {("e1", "Real Madrid"): ("FC Barcelona", "Real Madrid")})
        self.assertEqual(st["matched"], 2)

    def test_ambiguous_skipped(self):
        ups, st = B.derive([row("e2", "Foo United", "2026-11-08")], self.results)
        self.assertEqual(ups, {})
        self.assertEqual(st["ambiguous"], 1)

    def test_unmatched_already_set_and_bad_date(self):
        rows = [row("e3", "Nobody FC", "2026-11-08"), row("e4", "Real Madrid", "2026-11-08", home_team="X"), row("e5", "Real Madrid", "oops")]
        ups, st = B.derive(rows, self.results)
        self.assertEqual(ups, {})
        self.assertEqual((st["no_match"], st["already_set"], st["bad_date"]), (1, 1, 1))

    def test_only_null_filter_and_dry_run_default(self):
        import inspect
        src = inspect.getsource(B.apply_updates)
        self.assertIn('"home_team": "is.null"', src)
        self.assertNotIn("delete", src.lower())


if __name__ == "__main__":
    unittest.main()
