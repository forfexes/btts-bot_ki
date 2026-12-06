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

    def test_same_day_final_only_without_adjacent_day_reuse(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        class Now(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 6, 23, 20, tzinfo=timezone.utc)
        today = '2026-12-06'
        tips = [
            {'match': 'Genoa vs Torino', 'date': today, 'market': 'btts'},
            {'match': 'Osasuna vs Elche', 'date': today, 'market': 'btts'},
            {'match': 'Arsenal vs Leeds United', 'date': '2026-12-05', 'market': 'btts'},
            {'match': 'Chelsea vs Fulham', 'date': '2026-12-07', 'market': 'btts'},
            {'match': 'Mainz vs Bayern', 'date': today, 'market': 'btts'},
        ]
        def row(eid, home, away, finished, h=2, a=2):
            return {'id': eid, 'home': {'name': home, 'score': h},
                    'away': {'name': away, 'score': a}, 'status': {'finished': finished}}
        fixtures = [row(1, 'Genoa', 'Torino', True), row(2, 'Osasuna', 'Elche', True, 2, 0),
                    row(3, 'Arsenal', 'Leeds United', True), row(4, 'Chelsea', 'Fulham', True),
                    row(5, 'Mainz', 'Bayern', False)]
        fetched, saved = [], []
        def feed(url, params):
            fetched.append(params['date'])
            return {'matches': fixtures} if params['date'] == '20261206' else {}
        with patch.multiple(m, SB='https://x', SK='k', datetime=Now, APIF_MAX_DAYS=0,
                            RAPID_MAX_DAYS=0, ESPN_FALLBACK=False,
                            pending_tips=lambda *args: [] if args else tips), \
             patch.object(m.fr, '_fetch_json', side_effect=feed), \
             patch.object(m.fr, 'persist', side_effect=lambda rows: saved.extend(rows) or len(rows)), \
             patch.object(m.time, 'sleep'), patch.object(m.requests, 'post'):
            stats = m.run()
        self.assertEqual([(r['event_id'], r['home_score'], r['away_score']) for r in saved],
                         [('1', 2, 2), ('2', 2, 0)])
        self.assertEqual(stats['saved'], 2)
        self.assertNotIn('20261207', fetched)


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


class DeepWindowAndEspnTests(unittest.TestCase):
    def test_rotation_slot_advances_between_runs_on_the_same_day(self):
        from datetime import datetime, timezone
        days = [f"2026-09-{d:02d}" for d in range(1, 31)]
        a = m.rotation_slot(datetime(2026, 12, 4, 11, 32, tzinfo=timezone.utc))
        b = m.rotation_slot(datetime(2026, 12, 4, 13, 20, tzinfo=timezone.utc))
        self.assertNotEqual(m.rotate_days(days, 20, a), m.rotate_days(days, 20, b))

    def test_rotate_days_covers_all_without_starvation(self):
        days = [f"2026-09-{d:02d}" for d in range(1, 14)]
        seen = set()
        for ordinal in range(5):
            part = m.rotate_days(days, 4, ordinal)
            self.assertEqual(len(part), 4)
            seen.update(part)
        self.assertEqual(seen, set(days))
        self.assertEqual(m.rotate_days(days[:2], 8, 3), days[:2])
        self.assertEqual(m.rotate_days(days, 0, 1), [])

    def test_parse_espn_payload_only_completed_with_ids(self):
        def ev(eid, done, hs="2", as_="1"):
            return {"id": eid, "season": {"slug": "pol.1"}, "competitions": [{
                "id": eid, "status": {"type": {"completed": done}},
                "competitors": [
                    {"homeAway": "home", "score": hs, "team": {"displayName": "Pogoń Szczecin"}},
                    {"homeAway": "away", "score": as_, "team": {"displayName": "Wisła Płock"}}]}]}
        rows = m.parse_espn_payload({"events": [ev("1", True), ev("2", False), ev("3", True, hs=None)]}, "2026-09-07")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["source"], r["event_id"], r["home_score"], r["away_score"]), ("espn", "1", 2, 1))
        self.assertNotIn("ht_home", r)  # ESPN scoreboard has no reliable HT: never invent one
        self.assertEqual(len(m.select_rows(rows, [("Pogon Szczecin", "Wisla Plock", False)])), 1)

    def test_halftime_only_fetched_for_fotmob_ids(self):
        """A foreign event id must never be looked up as a FotMob match id."""
        calls = []
        saved = []
        apif_row = {"source": "apifootball", "event_id": "999", "match_date": "2026-09-07",
                    "home_team": "Arsenal", "away_team": "Leeds United", "home_score": 1,
                    "away_score": 0, "ht_home": 1, "ht_away": 0, "status": "finished"}
        espn_row = {"source": "espn", "event_id": "777", "match_date": "2026-09-08",
                    "home_team": "Chelsea", "away_team": "Fulham", "home_score": 2,
                    "away_score": 2, "status": "finished"}
        tips = [{"tip_id": "over15_ht_2026-09-07_1", "market": "over15_ht", "match": "Arsenal vs Leeds United", "date": "2026-09-07"},
                {"tip_id": "btts_ht_2026-09-08_2", "market": "btts_ht", "match": "Chelsea vs Fulham", "date": "2026-09-08"}]
        patches = {
            (m, "SB"): "https://x", (m, "SK"): "k",
            (m, "pending_tips"): lambda *a, **k: tips if not a else [],
            (m.fr, "_fetch_json"): lambda *a, **k: None,
            (m.fr, "fetch_halftime"): lambda eid: calls.append(eid) or (0, 0),
            (m.fr, "persist"): lambda rows: saved.extend(rows) or len(rows),
            (m.apif, "fetch_day"): lambda day: [apif_row] if day == "2026-09-07" else [],
            (m, "espn_day"): lambda day: [espn_row] if day == "2026-09-08" else [],
            (m.time, "sleep"): lambda s: None,
            (m.requests, "post"): lambda *a, **k: None,
            (m, "APIF_LOOKBACK_DAYS"): 10000, (m, "RAPID_MAX_DAYS"): 0,
        }
        orig = {k: getattr(*k) for k in patches}
        try:
            for (mod, name), val in patches.items():
                setattr(mod, name, val)
            stats = m.run()
        finally:
            for (mod, name), val in orig.items():
                setattr(mod, name, val)
        self.assertEqual(calls, [])
        by_src = {r["source"]: r for r in saved}
        self.assertEqual((by_src["apifootball"]["ht_home"], by_src["apifootball"]["ht_away"]), (1, 0))
        self.assertNotIn("ht_home", by_src["espn"])
        self.assertGreaterEqual(stats.get("espn", 0), 1)


if __name__ == "__main__":
    unittest.main()

