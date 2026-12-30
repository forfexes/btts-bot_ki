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
            (m.apif, "fetch_day"): lambda day, transport: [apif_row] if day == "2026-09-07" else [],
            (m, "espn_day"): lambda day: [espn_row] if day == "2026-09-08" else [],
            (m, "espn_ht_detail"): lambda r: None,
            (m, "stored_day"): lambda table, day: [],  # no Supabase requests in this offline test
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


class FreeBeforeReserveTests(unittest.TestCase):
    def _run(self, wanted, espn_rows, rapid_rows, paid_rows, stopped=False, summary_ht=None, ht_budget=400):
        from datetime import datetime, timezone, timedelta
        from types import SimpleNamespace
        from unittest.mock import patch
        from contextlib import ExitStack

        day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        events, saved = [], []
        def row(source, data):
            h, a, key = data[:3]
            return dict(source=source, event_id=key, match_date=day, home_team=h,
                        away_team=a, home_score=data[5][0] if len(data) > 5 else 2,
                        away_score=data[5][1] if len(data) > 5 else 1, status="finished",
                        **({"ht_home": data[4][0], "ht_away": data[4][1]} if len(data) > 4
                           else {"ht_home": 0, "ht_away": 0} if len(data) > 3 else {}))
        def provider(name, data):
            events.append(name)
            return [row(name, d) for d in data]
        transport = SimpleNamespace(guard=SimpleNamespace(stopped=stopped))
        def make(cap):
            events.append("reserve-transport")
            return transport
        replacements = [
            (m, "SB", "https://offline.invalid"), (m, "SK", "offline"),
            (m, "pending_tips", lambda *a, **k: []),
            (m, "plan", lambda *a, **k: {day: wanted}),
            (m, "own_day_pairs", lambda *a: {day: {(h, a) for h, a, _ in wanted}}),
            (m, "DEEP_MAX_DAYS", 0), (m, "ESPN_FALLBACK", True), (m, "MAX_HT", ht_budget),
            (m, "APIF_MAX_DAYS", 10), (m, "APIF_LOOKBACK_DAYS", 1),
            (m, "RAPID_MAX_DAYS", 1),
            (m.fr, "_fetch_json", lambda *a: None),
            (m, "stored_day", lambda *a: []),
            (m, "espn_day", lambda d: provider("espn", espn_rows)),
            (m, "espn_ht_detail", lambda r: events.append("espn-summary") or summary_ht),
            (m.rapid, "fetch_day", lambda d: provider("rapidapi", rapid_rows)),
            (m.apif, "make_transport", make),
            (m.apif, "fetch_day", lambda d, t: provider("apifootball", paid_rows)),
            (m.fr, "persist", lambda rows: saved.extend(rows) or len(rows)),
            (m.time, "sleep", lambda s: None),
            (m.requests, "post", lambda *a, **k: None),
        ]
        with ExitStack() as stack:
            for module, name, value in replacements:
                stack.enter_context(patch.object(module, name, value))
            stats = m.run()
        return events, saved, stats

    def test_espn_complete_avoids_even_opening_reserve_transport(self):
        events, saved, stats = self._run(
            [("A Town", "B City", False)], [("A Town", "B City", "e1")], [], [])
        self.assertEqual(events, ["espn"])
        self.assertEqual([r["event_id"] for r in saved], ["e1"])
        self.assertEqual(stats["unmatched"], [])

    def test_rapid_complete_avoids_reserve_and_does_not_rewrite_espn(self):
        events, saved, stats = self._run(
            [("A Town", "B City", False), ("C Town", "D City", False)],
            [("A Town", "B City", "e1")],
            [("A Town", "B City", "r1"), ("C Town", "D City", "r2")], [])
        self.assertEqual(events, ["espn", "rapidapi"])
        self.assertEqual([r["event_id"] for r in saved], ["e1", "r2"])
        self.assertEqual(stats["unmatched"], [])

    def test_paid_only_for_remaining_exact_fixture(self):
        events, saved, stats = self._run(
            [("A Town", "B City", False), ("C Town", "D City", False),
             ("E Town", "F City", True)],
            [("A Town", "B City", "e1")], [("C Town", "D City", "r2")],
            [("A Town", "B City", "p1"), ("C Town", "D City", "p2"),
             ("E Town", "F City", "p3", True)])
        self.assertEqual(events, ["espn", "rapidapi", "reserve-transport", "apifootball"])
        self.assertEqual([r["event_id"] for r in saved], ["e1", "r2", "p3"])
        self.assertEqual((saved[-1]["ht_home"], saved[-1]["ht_away"]), (0, 0))
        self.assertEqual(stats["unmatched"], [])

    def test_ht_only_rapid_cannot_suppress_paid(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [],
            [("A Town", "B City", "r1")], [("A Town", "B City", "p1", True)])
        self.assertEqual(events, ["espn", "reserve-transport", "apifootball"])
        self.assertEqual([r["event_id"] for r in saved], ["p1"])

    def test_stopped_reserve_stays_stopped(self):
        events, saved, stats = self._run(
            [("A Town", "B City", False)], [], [], [], stopped=True)
        self.assertEqual(events, ["espn", "rapidapi", "reserve-transport"])
        self.assertEqual(saved, [])
        self.assertEqual(len(stats["unmatched"]), 1)

    def test_adjacent_day_does_not_open_paid_transport_for_resolved_actual_day(self):
        wanted = [("A Town", "B City", False)]
        actual = {"2026-12-28": wanted}
        rows = [{"home_team": "A Town", "away_team": "B City",
                 "event_id": "e", "home_score": 1, "away_score": 0}]
        self.assertEqual(m.reserve_wanted("2026-12-29", wanted, actual,
                         {"2026-12-28": rows}, "2026-12-30"), [])
        self.assertEqual(m.reserve_wanted("2026-12-29", wanted, actual,
                         {}, "2026-12-30"), wanted)
        # A separate tip for the same pair on another real date still needs proof.
        actual["2026-12-29"] = wanted
        self.assertEqual(m.reserve_wanted("2026-12-29", wanted, actual,
                         {"2026-12-28": rows}, "2026-12-30"), wanted)


    def test_espn_explicit_ht_needs_no_summary_or_paid_calls(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [("A Town", "B City", "e1", True)], [], [])
        self.assertEqual(events, ["espn"])
        self.assertEqual(saved[0]["ht_home"], 0)

    def test_espn_free_summary_precedes_paid_ht_and_zero_is_evidence(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [("A Town", "B City", "e1")], [],
            [("A Town", "B City", "p1", True)], summary_ht=(0, 0))
        self.assertEqual(events, ["espn", "espn-summary"])
        self.assertEqual((saved[0]["ht_home"], saved[0]["ht_away"]), (0, 0))

    def test_missing_espn_ht_can_use_agreeing_paid_fixture_after_summary(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [("A Town", "B City", "e1")], [],
            [("A Town", "B City", "p1", True)])
        self.assertEqual(events, ["espn", "espn-summary", "reserve-transport", "apifootball"])
        self.assertEqual([r["event_id"] for r in saved], ["p1"])
        self.assertEqual(stats["apif_ht"], 1)

    def test_missing_espn_ht_does_not_spend_before_free_summary_budget_allows(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [("A Town", "B City", "e1")], [],
            [("A Town", "B City", "p1", True)], ht_budget=0)
        self.assertEqual(events, ["espn"])
        self.assertNotIn("ht_home", saved[0])

    def test_conflicting_espn_ht_holds_even_if_paid_available(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)],
            [("A Town", "B City", "e1", True, (0, 0)),
             ("A Town", "B City", "e1", True, (1, 0))], [],
            [("A Town", "B City", "p1", True)])
        self.assertEqual(events, ["espn"])
        self.assertEqual(stats["ht_conflicts_held"], 1)
        self.assertNotIn("ht_home", saved[0])
        self.assertNotIn("_conflicting_ht", saved[0])

    def test_conflicting_paid_fulltime_holds_both_even_with_rapid_other_fixture(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True), ("C Town", "D City", False)],
            [("A Town", "B City", "e1")],
            [("A Town", "B City", "r1"), ("C Town", "D City", "r2")],
            [("A Town", "B City", "p1", True, (0, 0), (3, 1))])
        self.assertEqual(events, ["espn", "espn-summary", "rapidapi", "reserve-transport", "apifootball"])
        self.assertEqual([r["event_id"] for r in saved], ["r2"])
        self.assertEqual(stats["espn_apif_conflict_held"], 1)
        self.assertNotIn("apif_ht", stats)

    def test_no_duplicate_paid_ft_without_actual_ht(self):
        events, saved, stats = self._run(
            [("A Town", "B City", True)], [("A Town", "B City", "e1")], [],
            [("A Town", "B City", "p1")])
        self.assertEqual([r["event_id"] for r in saved], ["e1"])
        self.assertNotIn("apif_ht", stats)


class ESPNHalfTimeEvidenceTests(unittest.TestCase):
    def _event(self, home=1, away=0):
        return {"id": "123", "competitions": [{
            "id": "123", "status": {"type": {"completed": True}},
            "competitors": [
                {"homeAway": "home", "team": {"displayName": "A Town"}, "score": "2",
                 "linescores": [{"period": 1, "value": home, "displayValue": str(home)},
                                {"period": 2, "value": 1}]},
                {"homeAway": "away", "team": {"displayName": "B City"}, "score": "1",
                 "linescores": [{"period": 1, "value": away, "displayValue": str(away)},
                                {"period": 2, "value": 1}]}]}]}

    def test_scoreboard_ht_requires_explicit_valid_pair(self):
        day = "2026-12-28"
        event = self._event()
        row, = m.parse_espn_payload({"events": [event]}, day)
        self.assertEqual((row["ht_home"], row["ht_away"]), (1, 0))
        for invalid in (-1, 3, 0.5, True):
            ev = self._event(home=invalid)
            row, = m.parse_espn_payload({"events": [ev]}, day)
            self.assertNotIn("ht_home", row)
        ev = self._event()
        ev["competitions"][0]["competitors"][0]["linescores"][0]["displayValue"] = "0"
        row, = m.parse_espn_payload({"events": [ev]}, day)
        self.assertNotIn("ht_home", row)
        ev = self._event()
        ev["competitions"][0]["competitors"][0]["linescores"][0]["period"] = 2
        row, = m.parse_espn_payload({"events": [ev]}, day)
        self.assertNotIn("ht_home", row)

    def test_summary_requires_native_event_team_and_ft_identity(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        row, = m.parse_espn_payload({"events": [self._event()]}, "2026-12-28")
        for bad in ("id", "team", "score"):
            ev = self._event()
            comp = ev["competitions"][0]
            if bad == "id":
                comp["id"] = "999"
            elif bad == "team":
                comp["competitors"][0]["team"]["displayName"] = "Other"
            else:
                comp["competitors"][0]["score"] = "3"
            with patch.object(m.requests, "get", return_value=SimpleNamespace(ok=True, json=lambda: {"header": ev})):
                self.assertIsNone(m.espn_ht_detail(row))
        with patch.object(m.requests, "get", return_value=SimpleNamespace(ok=True, json=lambda: {"header": self._event()})):
            self.assertEqual(m.espn_ht_detail(row), (1, 0))

    def test_paid_ht_rejects_disagreeing_score_date_or_invalid_ht(self):
        row, = m.parse_espn_payload({"events": [self._event()]}, "2026-12-28")
        paid = dict(row, source="apifootball", event_id="paid")
        self.assertTrue(m.paid_ht_match(paid, [row]))
        for changes in ({"home_score": 3}, {"match_date": "2026-12-29"}, {"ht_home": 3}, {"ht_away": None}):
            self.assertFalse(m.paid_ht_match(dict(paid, **changes), [row]))

    def test_conflicting_native_ht_is_not_collapsed_to_an_arbitrary_score(self):
        row, = m.parse_espn_payload({"events": [self._event()]}, "2026-12-28")
        (chosen, _), = m.select_rows([row, dict(row, ht_home=0)], [("A Town", "B City", True)])
        self.assertNotIn("ht_home", chosen)
        self.assertEqual(chosen["home_score"], 2)
        self.assertTrue(chosen["_conflicting_ht"])

if __name__ == "__main__":
    unittest.main()
