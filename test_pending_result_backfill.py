import unittest, netrattler_pending_result_backfill as m

class T(unittest.TestCase):
    def test_pair_and_day(self):
        row = {"tip_id": "over25_2026-10-10_94443", "message_text": "💎 <b>Burapha United vs Customs United</b>\n📍"}
        self.assertEqual(m.tip_pair(row), ("Burapha United", "Customs United"))
        self.assertEqual(m.tip_day(row), "2026-10-10")

    def test_bookmaker_builder_fixture_variants(self):
        for match in ("Arsenal v Leeds United", "Arsenal vs. Leeds United", "Arsenal - Leeds United", "Arsenal – Leeds United"):
            with self.subTest(match=match):
                self.assertEqual(m.tip_pair({"fixture": match}), ("Arsenal", "Leeds United"))
        self.assertIsNone(m.tip_pair({"match": "Paris-Saint Germain"}))

    def test_team_match(self):
        self.assertTrue(m.team_match("Arsenal", "Arsenal FC"))
        self.assertTrue(m.team_match("Wolverhampton", "Wolverhampton Wanderers"))
        self.assertTrue(m.team_match("Wolves", "Wolverhampton Wanderers"))
        self.assertTrue(m.team_match("Sao Luiz", "São Luiz"))
        self.assertFalse(m.team_match("Manchester United", "Manchester City"))
        # Do not confuse different clubs, their reserve/youth teams, or
        # generic one-word suffixes while backfilling real bookmaker tips.
        self.assertFalse(m.team_match("Paris FC", "Paris Saint-Germain"))
        self.assertFalse(m.team_match("United", "Manchester United"))
        self.assertFalse(m.team_match("Madrid", "Atletico Madrid"))
        self.assertFalse(m.team_match("Boca Juniors", "Boca Juniors de Cali"))
        self.assertFalse(m.team_match("Manchester United", "Manchester United U21"))
        self.assertFalse(m.team_match("Arsenal Women", "Arsenal"))
        self.assertTrue(m.team_match("Boca Juniors de Cali", "Boca Juniors Cali"))
        self.assertTrue(m.team_match("Real Madrid", "Real Madrid Club"))

    def test_result_backfill_ambiguous_event_ids_never_assign_wrong_score(self):
        wanted = [("Arsenal", "Leeds United", True)]
        match = {"home_team": "Arsenal FC", "away_team": "Leeds United",
                 "match_date": "2026-11-21", "status": "finished"}
        # Two different events with identical names: no reliable identity.
        rows = [dict(match, event_id="123", home_score=1, away_score=0),
                dict(match, event_id="456", home_score=0, away_score=1)]
        self.assertEqual(m.select_rows(rows, wanted), [])
        # Even one event ID cannot override contradictory scored fixtures.
        bad = [dict(match, event_id="123", home_score=1, away_score=0),
               dict(match, event_id="123", home_score=3, away_score=0)]
        self.assertEqual(m.select_rows(bad, wanted), [])
        # Identical duplicate payload rows must count as one observation,
        # preserving the half-time requirement of either pending tip.
        correct = dict(match, event_id="123", home_score=1, away_score=0)
        self.assertEqual(m.select_rows([correct, dict(correct)], wanted),
                         [(correct, True)])
        # Missing source event IDs cannot disambiguate duplicate score rows.
        self.assertEqual(m.select_rows([
            dict(match, home_score=1, away_score=0),
            dict(match, home_score=1, away_score=0)], wanted), [])

    def test_plan_and_select(self):
        tips = [{"tip_id": "over15_ht_2026-10-10_1", "market": "over15_ht", "message_text": "<b>Arsenal vs Leeds United</b>"}]
        p = m.plan(tips)
        self.assertEqual(set(p), {"2026-10-09", "2026-10-10", "2026-10-11"})
        rows = [{"home_team": "Arsenal", "away_team": "Leeds United"}, {"home_team": "Chelsea", "away_team": "Leeds United"}]
        sel = m.select_rows(rows, p["2026-10-10"])
        self.assertEqual(len(sel), 1)
        self.assertTrue(sel[0][1])

if __name__ == "__main__":
    unittest.main()


class QuotaTests(unittest.TestCase):
    def test_402_retries_then_throttled(self):
        class R:
            status_code = 402
            def raise_for_status(self):
                raise AssertionError("must not raise")
        calls = []
        orig_get, orig_sleep = m.requests.get, m.time.sleep
        m.requests.get = lambda *a, **k: calls.append(1) or R()
        m.time.sleep = lambda s: None
        try:
            with self.assertRaises(m.QuotaThrottled):
                m._get_retry("https://x/rest/v1/tips", {})
        finally:
            m.requests.get, m.time.sleep = orig_get, orig_sleep
        self.assertEqual(len(calls), 3)
