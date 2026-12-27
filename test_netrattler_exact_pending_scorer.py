"""Offline-only original scorer recovery: strict native evidence, no status override."""
import copy
import unittest
from unittest.mock import patch

import netrattler_settlement_v16_final as settlement
import netrattler_scorer_result_receipt as receipts
import netrattler_learning_receipts as learning


class ExactPendingScorerTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-26"
        kick = self.day + "T15:00:00+00:00"
        self.fx = {"fixture": {"id": 123, "date": kick, "status": {"short": "FT"}},
                   "league": {"id": 99, "name": "Premier League", "country": "England"},
                   "teams": {"home": {"id": 11, "name": "Alpha Athletic"},
                             "away": {"id": 22, "name": "Beta Town"}},
                   "goals": {"home": 1, "away": 0}, "score": {"halftime": {"home": 0, "away": 0}}}
        self.tip = {"market": "scorer", "prop_market": "score", "prop_line": .5, "prop_side": "over",
                    "fixture_provider": "api-football", "fixture_id": 123, "home_id": 11, "away_id": 22,
                    "player_id": 1100, "player_team_id": 11, "player_name": "Actual Athlete",
                    "player_team": "Alpha Athletic", "match": "Alpha Athletic vs Beta Town",
                    "league": "Premier League", "date": self.day, "kickoff": kick, "odds": 2,
                    "quote_observed_at": self.day + "T14:00:00+00:00", "quote_id": "original-quote"}
        self.old = {"player_name": "Actual Athlete", "home_team": "Alpha Athletic", "away_team": "Beta Town",
                    "match_date": self.day, "team": "Alpha Athletic", "goals": 0, "minutes": None}
        self.new = {**self.old, "source": "apifootball_settlement", "event_id": "123",
                    "player_id": 1100, "minutes": 90, "goals": 1, "opponent": "Beta Town"}
        self.base = {"match_date": self.day, "home_team": "Alpha Athletic", "away_team": "Beta Town",
                     "home_score": 1, "away_score": 0, "home_score_ht": 0, "away_score_ht": 0, "league": "Premier League"}
        self.canonical = {**self.base, "source": "espn", "_result_table": "match_results", "event_id": "777"}
        self.assert_no_network = patch("requests.get", side_effect=AssertionError("offline network forbidden"))
        self.assert_no_network.start()
        self.addCleanup(self.assert_no_network.stop)

    def candidate(self, goals):
        # Actual production validated squad parser, not a hand-authored receipt.
        squad = [{"team": {"id": team}, "players": [
            {"player": {"id": team*100+i, "name": "Actual Athlete" if team==11 and i==0 else "Player "+str(team*100+i)},
             "statistics": [{"games": {"minutes": 90},
                             "goals": {"total": goals if team==11 and i==0 else 0}}]} for i in range(11)]}
                 for team in (11, 22)]
        observations = receipts.measurements(squad, self.fx)
        self.assertEqual(len(observations), 22)
        return {**self.base, "source": receipts.SOURCE, "_result_table": receipts.SOURCE, "event_id": "123",
                "_native_learning_result": learning.native_apif_receipt(self.fx), receipts.TRANSIENT: observations}

    def settle(self, goals=1, tip=None, results=None, raw=None, aggregate=None):
        tip = self.tip if tip is None else tip
        results = [self.canonical, self.candidate(goals)] if results is None else results
        raw = [self.old, {**self.new, "goals": goals}] if raw is None else raw
        aggregate = raw if aggregate is None else aggregate
        obs = []
        settlement.collect_scorer_observations(raw, settlement._scorer_conflict_keys([tip]), obs)
        return settlement.settle_tip(tip, results, aggregate, scorer_observations=obs)

    def test_actual_shadow_and_measured_zero(self):
        for goals, status in [(1, "win"), (0, "loss")]:
            with self.subTest(goals=goals):
                rows = [self.canonical, self.candidate(goals)]
                raw = [self.old, {**self.new, "goals": goals}]
                self.assertIs(settlement.find_player_stat(self.tip, raw), self.old)
                self.assertEqual(settlement.settle_tip(self.tip, rows, raw)["status"], "pending")
                got = self.settle(goals)
                self.assertEqual(got["status"], status)
                self.assertEqual(got["raw"][receipts.RECEIPT]["goals"], goals)
                self.assertEqual(got["match_result"]["raw"], self.canonical)
                self.assertNotIn(receipts.TRANSIENT, str(got["match_result"]))

    def test_missing_and_wrong_identity(self):
        for key in ("fixture_id","home_id","away_id","player_id","player_team_id","fixture_provider","kickoff","quote_id","quote_observed_at"):
            with self.subTest(missing=key):
                tip = self.tip.copy(); del tip[key]
                self.assertEqual(self.settle(tip=tip)["status"], "pending")
        mutations = {"fixture_id":456,"home_id":23,"away_id":24,"player_id":1101,"player_team_id":22,
                     "kickoff":self.day+"T16:00:00+00:00","quote_observed_at":self.day+"T16:00:00+00:00",
                     "player_team":"Beta Town","match":"Beta Town vs Alpha Athletic"}
        for key, value in mutations.items():
            with self.subTest(wrong=key):
                self.assertEqual(self.settle(tip={**self.tip,key:value})["status"], "pending")

    def test_duplicate_ft_ht_and_impossible_goals(self):
        rows = [self.canonical, self.candidate(1)]
        for extras in (rows+[self.candidate(1)], rows+[{**self.canonical,"home_score":2}],
                       rows+[{**self.canonical,"home_score_ht":1}], [self.canonical, self.candidate(2)]):
            with self.subTest(case=extras[-1].get("home_score")):
                self.assertEqual(self.settle(results=extras)["status"], "pending")

    def test_aggregated_zero_conflict_is_not_hidden(self):
        # Existing real aggregation erases the contradictory explicit zero.
        conflict = {**self.new, "goals":0}
        merged = settlement._aggregate_player_rows([conflict, self.new])
        self.assertEqual(len(merged),1)
        self.assertEqual(merged[0]["goals"],1)
        self.assertEqual(self.settle(raw=[self.old, conflict, self.new],
                                     aggregate=[self.old, *merged])["status"],"pending")
        # Positive observed contradictory independent-source row blocks as well.
        other = {**self.old, "source": "espn", "minutes": 90}
        self.assertEqual(self.settle(raw=[self.old,self.new,other])["status"],"pending")

    def test_load_player_stats_keeps_premerge_conflicts_without_extra_reads(self):
        conflict = {**self.new, "goals":0}
        # Actual loader executes the same bounded query with and without the
        # optional conflict projection, and preserves the legacy aggregate.
        with patch.object(settlement, "PLAYER_STATS_TABLES", {"apif_player_match":["match_date"]}), \
             patch.object(settlement, "sb_get_paged", side_effect=lambda *_a,**_k:[copy.deepcopy(conflict),copy.deepcopy(self.new)]) as get:
            ordinary = settlement.load_player_stats([self.tip])
            baseline_calls = get.call_count
            get.reset_mock()
            observed = []
            compact = settlement.load_player_stats([self.tip], scorer_observations=observed)
            self.assertEqual(get.call_count, baseline_calls)
            self.assertEqual(compact,ordinary)
            self.assertTrue(any(row["goals"] == {0} for row in observed))
            self.assertTrue(any(row["goals"] == {1} for row in observed))
            got = settlement.settle_tip(self.tip,[self.canonical,self.candidate(1)],
                                        [self.old,*compact],scorer_observations=observed)
            self.assertEqual(got["status"],"pending")

    def test_native_contradictions_and_no_legacy_override(self):
        for bad in ({**self.new,"minutes":0}, {**self.new,"goals_scored":0},
                    {**self.new,"event_id":123,"match_id":"apif:999"},
                    {**self.new,"player_id":1101}, {**self.new,"goals":0,"minutes":None},
                    {**self.new,"team":"Beta Town"}, {**self.new,"match_date":"2026-12-25"}):
            with self.subTest(row=bad):
                self.assertEqual(self.settle(raw=[self.old,self.new,bad])["status"],"pending")
        # Contradictory complete measurements cannot decide by row order.
        resolved = {**self.old,"goals":0,"minutes":90}
        for ordered in ([resolved,self.new], [self.new,resolved]):
            got = self.settle(raw=ordered,aggregate=ordered)
            self.assertEqual(got["status"],"pending")
            self.assertEqual(got["reason"],"Scorer-Quellen widersprechen sich")
            self.assertNotIn(receipts.RECEIPT, got["raw"])
        # Even an incomplete conflict view may veto; never enable recovery.
        obs=[]
        settlement.collect_scorer_observations([resolved,self.new],settlement._scorer_conflict_keys([self.tip]),obs)
        got=settlement.settle_tip(self.tip,[self.canonical,self.candidate(1)],[self.new],scorer_conflicts=obs)
        self.assertEqual(got["status"],"pending")
        self.assertNotIn(receipts.RECEIPT,got["raw"])
        # No conflict view supplied => no new eligibility.
        rows=[self.canonical,self.candidate(1)]
        self.assertEqual(settlement.settle_tip(self.tip,rows,[self.old,self.new])["status"],"pending")

    def test_no_receipt_conflict_independent_of_native_ids_or_order(self):
        legacy = {**self.old, "source": "player_game_log", "minutes": 90}
        native = {**self.new, "source": "apif", "minutes": 74}
        for tip in (self.tip, {k:v for k,v in self.tip.items() if k not in
                              ("fixture_id", "home_id", "away_id", "player_id", "player_team_id",
                               "quote_id", "fixture_provider")}):
            for ordered in ([legacy, native], [native, legacy]):
                with self.subTest(ids="player_id" in tip, first=ordered[0]["source"]):
                    # Canonical result has no independent native squad receipt.
                    obs = []
                    settlement.collect_scorer_observations(ordered, settlement._scorer_conflict_keys([tip]), obs)
                    self.assertEqual(len(obs), 2)
                    for actual, kwargs in ((ordered, {}), (ordered, {"scorer_observations": obs}),
                                           ([native], {"scorer_conflicts": obs})):
                        got = settlement.settle_tip(tip, [self.canonical], actual, **kwargs)
                        self.assertEqual(got["status"], "pending")
                        self.assertEqual(got["reason"], "Scorer-Quellen widersprechen sich")
                        self.assertNotIn(receipts.RECEIPT, got["raw"])

    def test_no_receipt_veto_ignores_unrelated_or_unmeasured_rows(self):
        native = {**self.new, "minutes": 74}
        legacy = {**self.old, "source": "player_game_log", "minutes": 90}
        changes = ({"player_name": "Different Athlete"}, {"match_date": "2026-12-24"},
                   {"away_team": "Different Team"}, {"team":"Beta Town"},
                   {"opponent":"Different Team"}, {"minutes": None}, {"minutes":0},
                   {"minutes":float("inf")}, {"goals":None}, {"goals":1},
                   {"home_team":None,"away_team":None,"opponent":None})
        for change in changes:
            with self.subTest(change=change):
                row = {**legacy, **change}
                obs = []
                settlement.collect_scorer_observations([native,row], settlement._scorer_conflict_keys([self.tip]), obs)
                self.assertFalse(settlement.scorer_measurements_conflict(self.tip, obs))
                got = settlement.settle_tip(self.tip, [self.canonical], [native], scorer_conflicts=obs)
                self.assertEqual(got["status"],"win")
        for wrong in ({**native,"player_id":1101,"goals":0}, {**native,"event_id":"999","goals":0}):
            obs = []
            settlement.collect_scorer_observations([native,wrong], settlement._scorer_conflict_keys([self.tip]),obs)
            self.assertFalse(settlement.scorer_measurements_conflict(self.tip,obs))

    def test_scorer_participation_tie_defers_both_orders(self):
        legacy_missing = self.old
        native_positive = self.new
        legacy_positive = {**self.old, "minutes": 90}
        native_impossible = {**self.new, "minutes": 0}
        for left, right, exact_grade in ((legacy_missing, native_positive, "win"),
                                         ({**legacy_missing, "goals":1}, {**native_positive, "minutes":74}, "win"),
                                         (legacy_positive, native_impossible, "pending")):
            for rows in ([left,right], [right,left]):
                obs = []
                settlement.collect_scorer_observations(rows, settlement._scorer_conflict_keys([self.tip]), obs)
                for kw in ({}, {"scorer_conflicts":obs}, {"scorer_observations":obs}):
                    with self.subTest(exact_grade=exact_grade, first=rows[0]["minutes"], kwargs=list(kw)):
                        got = settlement.settle_tip(self.tip, [self.canonical], rows, **kw)
                        self.assertEqual(got["status"],"pending")
                        self.assertNotIn(receipts.RECEIPT,got["raw"])
                # Only the independent native receipt AND complete retained observations
                # may recover a pending grade. Contradictory native 0-minute + goal stays pending.
                results = [self.canonical,self.candidate(1)]
                got = settlement.settle_tip(self.tip,results,rows,scorer_observations=obs)
                self.assertEqual(got["status"],exact_grade)
                self.assertEqual(receipts.RECEIPT in got["raw"],exact_grade=="win")
                got = settlement.settle_tip(self.tip,results,rows,scorer_conflicts=obs)
                self.assertEqual(got["status"],"pending")
                self.assertNotIn(receipts.RECEIPT,got["raw"])
                # Existing native receipt with broken tip identity cannot recover.
                for key in ("player_id","fixture_id","player_team_id"):
                    wrong = {**self.tip,key:999}
                    missing = {k:v for k,v in self.tip.items() if k != key}
                    for tip in (wrong, missing):
                        out=settlement.settle_tip(tip,results,rows,scorer_observations=obs)
                        self.assertEqual(out["status"],"pending")
                        self.assertNotIn(receipts.RECEIPT,out["raw"])

    def test_scorer_participation_tie_preserves_controls(self):
        native = self.new
        legacy = {**self.old,"minutes":90,"goals":1}
        for other in (legacy,
                      {**self.old,"player_name":"Unrelated Player"},
                      {**self.old,"match_date":"2026-12-25"},
                      {**self.old,"away_team":"Other Club"}):
            for rows in ([native,other],[other,native]):
                self.assertEqual(settlement.settle_tip(self.tip,[self.canonical],rows)["status"],"win")
        # Two tied positively measured zero-goal rows retain LOSS.
        native_zero={**native,"goals":0}
        legacy_zero={**legacy,"goals":0}
        for rows in ([native_zero,legacy_zero],[legacy_zero,native_zero]):
            self.assertEqual(settlement.settle_tip(self.tip,[self.canonical],rows)["status"],"loss")
        # Default matching semantics and non-scorer grades do not change.
        self.assertIs(settlement.find_player_stat(self.tip,[self.old,native]),self.old)
        self.assertIs(settlement.find_player_stat(self.tip,[native,self.old]),native)
        self.assertEqual(settlement.settle_player_market(self.tip,[native,self.old],self.canonical)[0],"win")
        # Adjacent-day exact name/both clubs/native event fallback unchanged.
        adjacent = {**native, "match_date":"2026-12-25"}
        for flag in (False, True):
            self.assertIs(settlement.find_player_stat(self.tip,[adjacent]),adjacent)
            self.assertEqual(settlement.settle_player_market(self.tip,[adjacent],self.canonical,standalone_scorer=flag)[0],"win")
            different_event = {**adjacent,"event_id":"456"}
            self.assertIsNone(settlement.find_player_stat(self.tip,[adjacent,different_event]))
            self.assertEqual(settlement.settle_player_market(self.tip,[adjacent,different_event],self.canonical,standalone_scorer=True)[0],"pending")

    def test_observation_retrieval_completeness(self):
        from types import SimpleNamespace
        def response(rows, content_range, status=200):
            return SimpleNamespace(status_code=status, text="json", headers={"Content-Range":content_range},
                                   json=lambda:rows)
        with patch.object(settlement,"SUPABASE_URL","https://invalid.example"), patch.object(settlement,"SUPABASE_KEY","offline"):
            cases=[
                ([response([{}],"0-0/1")],True,1),
                ([response([],"*/0")],True,1),
                ([response([],"",402)],False,1),
                ([RuntimeError("offline exception")],False,1),
                ([response([{}],"0-0/*")],False,1),
                ([response([{}],"0-0/5")],False,1),
                ([response([{},{}],"0-1/2")],False,1),
                ([response([{},{}],"0-1/*"),response([],"*/2",400)],False,2),
            ]
            for responses, expected, calls in cases:
                with self.subTest(expected=expected,responses=str(responses)):
                    state={"complete":True}
                    cap=2 if len(responses)==1 and isinstance(responses[0],SimpleNamespace) and responses[0].headers["Content-Range"]=="0-1/2" else 4
                    with patch("requests.get",side_effect=responses) as get:
                        settlement.sb_get_paged("apif_player_match",{},page_size=2,max_rows=cap,observation_read=state)
                        self.assertEqual(get.call_count,calls)
                    self.assertEqual(state["complete"],expected)

if __name__ == "__main__":
    unittest.main()
