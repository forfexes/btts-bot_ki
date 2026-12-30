"""Causal feature regressions: actual training-frame functions, no model fitting or I/O."""
import copy
import unittest
from unittest.mock import patch, Mock
import pandas as pd
import train_model as mod


def player(day, event, team="Home QA"):
    return {"source":"qa", "event_id":event, "match_date":day, "league":"qa",
            "team":team, "player_id":"1", "player_name":"Player QA",
            "minutes":90, "shots":2, "yellow_cards":0,
            "home_team":"Home QA", "away_team":"Away QA"}


def rating(team, day, elo):
    return {"team_name":team, "rating_date":day, "elo":elo}


class CausalFeatures(unittest.TestCase):
    def frame(self, players, ratings):
        with patch.object(mod, "_safe_rest_get", side_effect=lambda table, *a, **kw:
                          copy.deepcopy(players if table=="player_game_log" else ratings)) as get:
            result = mod.load_player_prop_training_frame().set_index("event_id")
        self.assertEqual([c.args[0] for c in get.call_args_list], ["player_game_log","team_elo_history"])
        return result

    def test_player_elo_strictly_before_fixture_and_neutral_without_past(self):
        players = [player("2026-06-01","first"), player("2026-06-05","same"),
                   player("2026-06-06","later")]
        ratings = [rating("Home QA","2026-06-02",1600), rating("Away QA","2026-06-02",1400),
                   rating("Home QA","2026-06-05",1800), rating("Away QA","2026-06-05",1300),
                   rating("Home QA","2027-01-01",2300), rating("Away QA","2027-01-01",1000)]
        frame = self.frame(players, ratings)
        self.assertEqual(tuple(frame["elo_diff"]), (0.0, 200.0, 500.0))
        self.assertEqual(tuple(frame["opponent_elo"]), (1500.0, 1400.0, 1300.0))
        self.assertEqual(tuple(frame["is_favorite"]), (1.0,1.0,1.0))
        reverse = self.frame(players, list(reversed(ratings)))
        pd.testing.assert_frame_equal(frame, reverse)
        past_only = self.frame(players, ratings[:4])
        pd.testing.assert_frame_equal(frame, past_only)

    def test_conflicting_prior_day_and_malformed_elo_neutral(self):
        frame = self.frame([player("2026-06-06","after")],
                           [rating("Home QA","2026-06-04",1600), rating("Home QA","2026-06-04",1800),
                            rating("Away QA","2026-06-03",1400),rating("Away QA","2026-06-05","NaN"),
                            rating("Away QA","2026-06-05",True),rating("Away QA","2026-99-05",2000)])
        self.assertEqual(frame.loc["after","elo_diff"],100.0)
        self.assertEqual(frame.loc["after","opponent_elo"],1400.0)

    def test_unknown_side_is_neutral_and_known_away_remains_away(self):
        players = [dict(player("2026-06-06","missing"), home_team=None, away_team=None),
                   dict(player("2026-06-07","partial"), away_team=None),
                   player("2026-06-08","mismatch",team="Third QA"),
                   dict(player("2026-06-09","duplicate"), away_team="Home QA"),
                   player("2026-06-10","away",team="Away QA")]
        ratings = [rating("Home QA","2026-06-01",1800),rating("Away QA","2026-06-01",1300),
                   rating("Third QA","2026-06-01",2000)]
        frame = self.frame(players, ratings)
        for key in ("missing","partial","mismatch","duplicate"):
            self.assertEqual(tuple(frame.loc[key,["elo_diff","opponent_elo","is_home","is_favorite"]]),
                             (0.0,1500.0,0.5,0.5))
        self.assertEqual(tuple(frame.loc["away",["elo_diff","opponent_elo","is_home","is_favorite"]]),
                         (-500.0,1800.0,0.0,0.0))

    def test_same_day_player_stats_never_learn_each_other(self):
        players=[dict(player("2026-06-05","a"),shots=1),
                 dict(player("2026-06-05","b"),shots=9),
                 dict(player("2026-06-06","c"),shots=99)]
        frame=self.frame(players,[])
        self.assertEqual(tuple(frame["games_prior"]),(0,0,2))
        self.assertEqual(tuple(frame["avg_shots"]),(0.0,0.0,5.0))
        reversed_frame=self.frame(list(reversed(players)),[]).sort_index()
        pd.testing.assert_frame_equal(frame.sort_index(),reversed_frame)

    def test_event_collision_neutral_and_reused_id_on_other_day_independent(self):
        players = [player("2026-06-06","reused"),
                   dict(player("2026-06-06","reused",team="Away QA"), player_id="2",
                        home_team="Away QA",away_team="Home QA"),
                   player("2026-06-07","reused")]
        ratings = [rating("Home QA","2026-06-01",1800),rating("Away QA","2026-06-01",1300)]
        actual = self.frame(players, ratings)
        first = actual[actual["match_date"] == pd.Timestamp("2026-06-06")]
        self.assertEqual(first["is_home"].tolist(), [0.5,0.5])
        later = actual[actual["match_date"] == pd.Timestamp("2026-06-07")]
        self.assertEqual(later["is_home"].tolist(), [1.0])
        reversed_frame = self.frame(list(reversed(players)), ratings)
        pd.testing.assert_frame_equal(actual.sort_values(["match_date","player_key"]),
                                      reversed_frame.sort_values(["match_date","player_key"]))

    def test_legacy_player_corners_require_explicit_observations(self):
        rows = []
        cases = {
            "unreported_zero": (0, [], False, 0),
            "unreported_positive": (4, [], False, 0),
            "measured_zero": (0, [0], True, 0),
            "measured_positive": (0, [3], True, 3),
            "duplicate": (0, [2, 2], True, 2),
            "conflict": (0, [1, 2], False, 0),
            "null": (0, [None], False, 0),
            "null_with_measurement": (0, [None, 2], False, 0),
            "negative": (0, [-1], False, 0),
            "fraction": (0, [1.5], False, 0),
            "infinite": (0, [float("inf")], False, 0),
            "boolean": (0, [True], False, 0),
            "malformed": (0, ["invalid"], False, 0),
        }
        for i, (event, (wide, observations, _, _)) in enumerate(cases.items(), 1):
            base = dict(player(f"2026-06-{i:02d}", event), source="fotmob",
                        corners=wide)
            rows.append(dict(base, stat_name="shots", stat_value=2))
            rows.extend(dict(base, stat_name="corners", stat_value=value)
                        for value in observations)
        with patch.object(mod, "_safe_rest_get", side_effect=lambda table, *a, **kw:
                          copy.deepcopy(rows) if table == "player_match_stats" else []) as get:
            frame = mod.load_player_prop_training_frame().set_index("event_id")
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ["player_game_log", "player_match_stats", "team_elo_history"])
        for event, (_, _, reported, actual) in cases.items():
            with self.subTest(event=event):
                self.assertEqual(bool(frame.loc[event, "corners__reported"]), reported)
                self.assertEqual(frame.loc[event, "corners"], actual)
                self.assertEqual(frame.loc[event, "shots"], 2)
        self.assertEqual(frame.loc["measured_positive", "avg_corners"], 0)
        self.assertEqual(frame.loc["duplicate", "avg_corners"], 1.5)

    def test_primary_player_game_log_has_no_synthetic_corners(self):
        frame = self.frame([player("2026-06-01", "a"), player("2026-06-02", "b")], [])
        self.assertFalse(frame["corners__reported"].any())
        self.assertEqual(list(frame["avg_corners"]), [0, 0])

    def test_primary_paging_failure_is_not_legacy_empty_fallback(self):
        with patch.object(mod,"_safe_rest_get", return_value=None) as get:
            self.assertTrue(mod.load_player_prop_training_frame().empty)
            get.assert_called_once()
            self.assertEqual(get.call_args.kwargs["recent_day_keys"], ("player_key","event_id"))

    def test_newest_keyset_slice_discards_incomplete_boundary_day(self):
        pages = [
            [{"match_date":"2026-12-25","player_key":"1","event_id":"a"},
             {"match_date":"2026-12-24","player_key":"2","event_id":"b"}],
            [{"match_date":"2026-12-24","player_key":"3","event_id":"c"},
             {"match_date":"2026-12-23","player_key":"4","event_id":"d"}],
        ]
        with patch.object(mod,"SUPABASE_URL","https://example.test"), patch.object(mod,"SUPABASE_KEY","qa"), \
             patch.object(mod.requests,"get",side_effect=[Mock(ok=True,json=lambda p=p:p) for p in pages]) as get:
            rows=mod._safe_rest_get("player_game_log",{"select":"player_key,event_id,match_date"},
                                   page_size=2,max_pages=2,recent_day_keys=("player_key","event_id"))
            self.assertEqual(rows,pages[0]+pages[1][:1])
            self.assertEqual(get.call_count,2)
            first,second=[c.kwargs["params"] for c in get.call_args_list]
            self.assertEqual(first["order"],"match_date.desc,player_key.asc,event_id.asc")
            self.assertNotIn("offset",second)
            self.assertEqual(second["or"],'(match_date.lt.2026-12-24,and(match_date.eq.2026-12-24,player_key.gt."2"),and(match_date.eq.2026-12-24,player_key.eq."2",event_id.gt."b"))')

    def test_failed_or_malformed_page_rejects_previous_success(self):
        row = {"match_date":"2026-12-25","id":1}
        for response in (Mock(ok=False,status_code=402,text="quota"), Mock(ok=True,json=lambda:[row]),
                         Mock(ok=True,json=lambda:{"bad":"shape"}),
                         Mock(ok=True,json=lambda:[{"match_date":"2026-12-26","id":2}])):
            with self.subTest(response=response), patch.object(mod,"SUPABASE_URL","https://example.test"), \
                 patch.object(mod,"SUPABASE_KEY","qa"), patch.object(mod.requests,"get",side_effect=[
                     Mock(ok=True,json=lambda:[row]),response]) as get:
                if response.status_code == 402:
                    with self.assertRaisesRegex(mod.TrainingReadError, "HTTP 402"):
                        mod._safe_rest_get("player_match_stats",{},page_size=1,max_pages=2,recent_day_keys=("id",))
                else:
                    self.assertIsNone(mod._safe_rest_get("player_match_stats",{},page_size=1,max_pages=2,recent_day_keys=("id",)))
                self.assertEqual(get.call_count,2)

    def test_paging_cap_one_day_and_unbounded_elo_fail_closed(self):
        row={"match_date":"2026-12-25","id":1}
        with patch.object(mod,"SUPABASE_URL","https://example.test"),patch.object(mod,"SUPABASE_KEY","qa"), \
             patch.object(mod.requests,"get",return_value=Mock(ok=True,json=lambda:[row])) as get:
            self.assertIsNone(mod._safe_rest_get("player_match_stats",{},page_size=1,max_pages=1,recent_day_keys=("id",)))
            self.assertIsNone(mod._safe_rest_get("team_elo_history",{},page_size=1,max_pages=1))
            self.assertEqual(get.call_count,2)

    def test_stat_coverage_uses_runtime_past_averages_not_current_result(self):
        p = {"avg_shots_home":[5,5], "avg_shots_away":[0,0],
             "avg_corners_home":[1,1], "avg_corners_away":[None,None],
             "avg_cards_home":[0,0], "avg_cards_away":[2,2]}
        for name in ("shots_home","shots_away","corners_home","corners_away","cards_home","cards_away"):
            p[name] = [0,None]
        df = mod.add_market_odds_features(pd.DataFrame(p))
        self.assertEqual(df["stat_coverage"].tolist(),[0.5,0.5])
        empty = mod.add_market_odds_features(pd.DataFrame({"shots_home":[5]}))
        self.assertEqual(empty["stat_coverage"].tolist(),[0.0])


class TrainingInputTransport(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(mod, "SUPABASE_URL", "https://synthetic.invalid"))
        self.enterContext(patch.object(mod, "SUPABASE_KEY", "offline"))
        self.enterContext(patch.object(mod, "OPENFOOTBALL_SOURCES", []))
        self.enterContext(patch.object(mod, "FD_CO_UK_SEASONS", []))

    @staticmethod
    def response(status=200, body=None, headers=None):
        return Mock(status_code=status, ok=status < 300,
                    json=lambda: [] if body is None else body,
                    headers=headers or {}, text="")

    def test_actual_main_aborts_at_first_quota_probe_even_when_forced(self):
        import types, sys, os
        registry = types.SimpleNamespace(training_fingerprint=Mock(), should_retrain=Mock())
        with patch.dict(sys.modules, {"netrattler_model_registry_v37": registry}), \
             patch.dict(os.environ, {"NETRATTLER_FORCE_RETRAIN":"1"}), \
             patch.object(mod.requests, "get", return_value=self.response(402)) as get, \
             patch.object(mod, "load_all_matches") as load, \
             patch.object(mod, "save_model_to_supabase") as save:
            with self.assertRaisesRegex(mod.TrainingReadError, "HTTP 402"):
                mod.main()
        get.assert_called_once()
        self.assertEqual(get.call_args.kwargs["params"]["select"], "match_date,created_at")
        load.assert_not_called()
        save.assert_not_called()
        registry.training_fingerprint.assert_not_called()

    def test_actual_main_never_promotes_partial_odds_after_quota(self):
        # External sources are synthetic; actual load_all_matches and second-page
        # REST failure are exercised. No network, feature fitting or model save.
        seen = []
        def fetch(url, **kwargs):
            t = url.split("/")[-1]; seen.append(t)
            if t == "results.csv":
                return self.response()
            if t == "ml_tips":
                self.assertEqual(kwargs["params"]["select"],
                                 "id,date,league,home_team,away_team,actual_score,result")
                self.assertEqual(kwargs["params"]["order"],"id.asc")
                return self.response(headers={"content-range":"*/0"})
            if t == "match_results":
                self.assertNotIn("raw", kwargs["params"]["select"])
                self.assertNotIn("*", kwargs["params"]["select"])
                self.assertEqual(kwargs["params"]["order"],"match_date.asc,id.asc")
                return self.response(body=[dict.fromkeys(kwargs["params"]["select"].split(",")) |
                                           {"match_date":"2026-12-01","home_team":"A","away_team":"B",
                                            "home_score":2,"away_score":1,"league":"offline"}])
            if t == "football_historical_matches":
                return self.response(404, {"code":"PGRST205"})
            if t == "odds_history":
                self.assertNotIn("raw",kwargs["params"]["select"])
                self.assertEqual(kwargs["params"]["order"],"match_date.asc,captured_date.asc,source.asc,match_id.asc,market.asc,bookmaker.asc,selection.asc")
                self.assertNotIn("offset", kwargs["params"])  # keyset paging, no OFFSET scan
                first = [dict.fromkeys(kwargs["params"]["select"].split(",")) |
                         {"match_date":"2026-12-01","captured_date":"2026-11-30","source":"s",
                          "match_id":str(i),"market":"1x2","bookmaker":"b","selection":"home"}
                         for i in range(1000)]
                return (self.response(body=first) if "or" not in kwargs["params"]
                        else self.response(402))
            self.fail("unexpected extra request")
        with patch.object(mod, "_quick_input_guard", return_value=(True,"fixture","",0)), \
             patch.object(mod.requests, "get", side_effect=fetch), \
             patch.object(mod.requests, "post") as post, \
             patch.object(mod, "_training_guard") as guard, \
             patch.object(mod, "compute_elo_ratings") as features, \
             patch.object(mod, "save_model_to_supabase") as save:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod.main()
        self.assertEqual(seen,["results.csv","ml_tips","match_results","football_historical_matches",
                               "odds_history","odds_history"])
        for action in (post, guard, features, save):
            action.assert_not_called()

    def test_odds_projection_preserves_paginated_training_input_and_fingerprint(self):
        from netrattler_model_registry_v37 import training_fingerprint
        old_select = "match_date,home_team,away_team,market,bookmaker,selection,odds,captured_date,source"
        new_select = "match_date,home_team,away_team,market,bookmaker,selection,odds"
        # Mock the actual ordered REST pages, including repeated offers and
        # an exact duplicate at the boundary. Keep server sort keys unchanged.
        odds = [{"match_date":"2026-12-01","home_team":"A","away_team":"B",
                 "market":"1x2","selection":"home","bookmaker":"pinnacle",
                 "odds":2.1,"captured_date":"2026-11-29","source":"pinnacle"}] * 999
        odds += [dict(odds[0], odds=2.2, captured_date="2026-11-30")] * 2
        odds += [dict(odds[0], market="total", selection="over_2_5", odds=1.9),
                 dict(odds[0], home_team="C", away_team="D", odds=3.1)]
        # The table primary key (source,match_id,market,bookmaker,captured_date,
        # selection) makes every row unique; repeated offers differ by match_id.
        odds = [dict(row, match_id=f"m{i:04d}") for i, row in enumerate(odds)]
        from test_train_model_odds_keyset import FakePostgrest
        server = FakePostgrest(odds)
        requests_by_path = []
        original_fetch = mod._fetch_supabase_rows
        def run(legacy):
            calls = []
            def fetch(url, **kwargs):
                table = url.split("/")[-1]
                if table == "results.csv":
                    return self.response()
                params = kwargs["params"]
                if table == "ml_tips":
                    return self.response(headers={"content-range":"*/0"})
                if table == "football_historical_matches":
                    return self.response(404, {"code":"PGRST205"})
                if table == "match_results":
                    rows = [dict.fromkeys(params["select"].split(",")) |
                            {"match_date":"2026-12-01","home_team":h,"away_team":a,
                             "home_score":2,"away_score":1,"league":"offline","source":src}
                            for h,a,src in (("A","B","apif"),("A","B","espn"),("C","D","apif"))]
                    return self.response(body=rows)
                self.assertEqual(table,"odds_history")
                calls.append(dict(params))
                return server.get(url, params=params)
            def legacy_offset_reader(limit_total):
                return original_fetch("odds_history", select=old_select, order=mod._ODDS_ORDER,
                                      limit_total=limit_total)
            with patch.object(mod.requests,"get",side_effect=fetch), \
                 patch.object(mod,"_fetch_odds_history_keyset",
                              side_effect=legacy_offset_reader if legacy else mod._fetch_odds_history_keyset):
                frame = mod.load_all_matches()
            requests_by_path.append(calls)
            return frame, training_fingerprint(rows=len(frame),columns=list(frame.columns),
                max_date=str(frame["date"].max()),extra={"stable":True})
        old, old_fp = run(True)
        new, new_fp = run(False)
        pd.testing.assert_frame_equal(old,new,check_exact=True)
        self.assertEqual(old_fp,new_fp)
        self.assertEqual(len(new),2)
        self.assertEqual(new.loc[new.home=="A","pinnacle_home"].iloc[0],2.2)
        order = "match_date.asc,captured_date.asc,source.asc,match_id.asc,market.asc,bookmaker.asc,selection.asc"
        legacy_calls, keyset_calls = requests_by_path
        self.assertEqual([p["select"] for p in legacy_calls],[old_select]*2)
        self.assertEqual([p["offset"] for p in legacy_calls],[0,1000])
        self.assertEqual([p["limit"] for p in legacy_calls],[1000,1000])
        self.assertEqual([p["order"] for p in legacy_calls],[order]*2)
        # Keyset: same order and page size, projected cursor keys, no OFFSET.
        # The short non-NULL page is proven by one limit=1 probe after its last
        # row, then one (empty) NULL match_date phase page.
        self.assertEqual([p["select"] for p in keyset_calls],[new_select + ",captured_date,source,match_id"]*4)
        self.assertEqual([p["order"] for p in keyset_calls],[order]*4)
        self.assertEqual([p["limit"] for p in keyset_calls],[1000,1000,1,1000])
        self.assertTrue(all("offset" not in p for p in keyset_calls))
        self.assertEqual([p["match_date"] for p in keyset_calls],
                         ["not.is.null","gte.2026-12-01","gte.2026-12-01","is.null"])
        self.assertEqual(["or" in p for p in keyset_calls],[False,True,True,False])

    def test_only_expressly_absent_optional_table_is_allowed(self):
        for table, body, success in (("football_historical_matches",{"code":"PGRST205"},True),
                                     ("football_historical_matches",{"code":"other"},False),
                                     ("match_results",{"code":"PGRST205"},False)):
            with self.subTest(table=table,body=body), \
                 patch.object(mod.requests,"get",return_value=self.response(404,body)) as get:
                if success:
                    self.assertEqual(mod._fetch_supabase_rows(table),[])
                    self.assertEqual(mod._supabase_count_state(table)["count"],-1)
                    self.assertEqual(get.call_count,2)
                else:
                    with self.assertRaises(mod.TrainingReadError):
                        mod._fetch_supabase_rows(table)
                    get.assert_called_once()
        with patch.object(mod.requests,"get",side_effect=[self.response(body=[{}]*1000),
                                                          self.response(404,{"code":"PGRST205"})]):
            with self.assertRaises(mod.TrainingReadError):
                mod._fetch_supabase_rows("football_historical_matches")

    def test_malformed_and_inconsistent_short_pages_fail_closed(self):
        for body, headers in (({},{}),([None],{}),([{}]*1001,{}),
                              ([{}],{"content-range":"0-0/500"})):
            with self.subTest(body_type=type(body), headers=headers), \
                 patch.object(mod.requests,"get",return_value=self.response(body=body,headers=headers)) as get:
                with self.assertRaises(mod.TrainingReadError):
                    mod._fetch_supabase_rows("match_results")
                get.assert_called_once()
        for failure in (self.response(503), TimeoutError("offline"), self.response(body={"bad":1})):
            with patch.object(mod.requests,"get",side_effect=[self.response(body=[{}]*1000),failure]) as get:
                with self.assertRaises(mod.TrainingReadError):
                    mod._fetch_supabase_rows("odds_history")
                self.assertEqual(get.call_count,2)

    def test_intentional_cap_and_count_probe_are_bounded(self):
        with patch.object(mod.requests,"get",side_effect=[self.response(body=[{}]*1000),
                                                          self.response(body=[{}])]) as get:
            self.assertEqual(len(mod._fetch_supabase_rows("odds_history",limit_total=1001)),1001)
            self.assertEqual([c.kwargs["params"]["limit"] for c in get.call_args_list],[1000,1])
            self.assertEqual([c.kwargs["params"]["offset"] for c in get.call_args_list],[0,1000])
        with patch.object(mod.requests,"get",return_value=self.response(headers={"content-range":"*/0"})) as get:
            self.assertEqual(mod._supabase_count_state("player_game_log")["count"],0)
            self.assertEqual(get.call_args.kwargs["params"]["select"],"match_date")
        with patch.object(mod.requests,"get",return_value=self.response(body=[{"match_date":"2026-12-01","created_at":None}])):
            with self.assertRaisesRegex(mod.TrainingReadError,"exact count"):
                mod._supabase_count_state("match_results")

    def test_player_and_elo_quota_never_becomes_neutral_context(self):
        with patch.object(mod.requests,"get",return_value=self.response(402)) as get:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod._safe_rest_get("player_game_log",{})
            get.assert_called_once()
        with patch.object(mod,"_safe_rest_get",side_effect=[[player("2026-06-01","first")],
                                                           mod.TrainingReadError("HTTP 402")]) as get:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod.load_player_prop_training_frame()
            self.assertEqual(get.call_count,2)

    @staticmethod
    def settled_rows(start, end):
        return [dict.fromkeys(mod._SETTLED_TIP_SELECT.split(",")) | {"id": i}
                for i in range(start, end + 1)]

    def test_settled_tips_one_page_now_and_paged_later(self):
        for total in (255, 1000, 1001, 2503):
            replies = []
            for offset in range(0, total, 1000):
                count = min(1000, total - offset)
                replies.append(self.response(body=self.settled_rows(offset+1, offset+count),
                    headers={"content-range":f"{offset}-{offset+count-1}/{total if offset == 0 else '*'}"}))
            with self.subTest(total=total), patch.object(mod.requests,"get",side_effect=replies) as get:
                self.assertEqual(len(mod._load_settled_tip_rows()), total)
                self.assertEqual(get.call_count,len(replies))
                calls = get.call_args_list
                self.assertEqual(calls[0].kwargs["headers"]["Prefer"],"count=exact")
                self.assertTrue(all("Prefer" not in call.kwargs["headers"] for call in calls[1:]))
                self.assertEqual([int(call.kwargs["params"]["offset"]) for call in calls],
                                 list(range(0,total,1000)))
                self.assertTrue(all(call.kwargs["params"]["order"] == "id.asc" for call in calls))

    def test_settled_cohort_intentional_cap_not_lowered_or_scanned_beyond(self):
        with patch.object(mod.requests,"get",side_effect=[
                self.response(body=self.settled_rows(1,1000),headers={"content-range":"0-999/5000"}),
                self.response(body=self.settled_rows(1001,1001),headers={"content-range":"1000-1000/*"})]) as get:
            self.assertEqual(len(mod._load_settled_tip_rows(limit_total=1001)),1001)
            self.assertEqual([call.kwargs["params"]["limit"] for call in get.call_args_list],["1000","1"])
            self.assertEqual(get.call_count,2)

    def test_settled_midpage_denial_or_bad_range_never_returns_partial(self):
        first=self.response(body=self.settled_rows(1,1000),headers={"content-range":"0-999/1002"})
        failures=[
            self.response(402),
            self.response(body=self.settled_rows(1001,1002),headers={"content-range":"1001-1002/*"}),
            self.response(body=self.settled_rows(1001,1001),headers={"content-range":"1000-1000/*"}),
            self.response(body=self.settled_rows(1001,1002),headers={"content-range":"1000-1001/1003"}),
            self.response(body=self.settled_rows(1000,1001),headers={"content-range":"1000-1001/*"}),
            self.response(body=self.settled_rows(1001,1002),headers={"content-range":"invalid"}),
        ]
        for failure in failures:
            with self.subTest(failure=failure), patch.object(mod.requests,"get",side_effect=[first,failure]) as get:
                with self.assertRaises(mod.TrainingReadError):
                    mod._load_settled_tip_rows()
                self.assertEqual(get.call_count,2)

    def test_settled_duplicate_id_and_invalid_bigint_are_rejected(self):
        for invalid in (None, True, -1, 0, 2**63, "001", "1.0", "abc", 1.0):
            with self.subTest(invalid=invalid), patch.object(mod.requests,"get",return_value=
                self.response(body=[self.settled_rows(1,1)[0] | {"id":invalid}],
                              headers={"content-range":"0-0/1"})):
                with self.assertRaisesRegex(mod.TrainingReadError,"invalid native ID"):
                    mod._load_settled_tip_rows()
        with patch.object(mod.requests,"get",return_value=self.response(
            body=[self.settled_rows(1,1)[0],self.settled_rows(1,1)[0] | {"id":"1"}],
            headers={"content-range":"0-1/2"})):
            with self.assertRaisesRegex(mod.TrainingReadError,"duplicate or unordered"):
                mod._load_settled_tip_rows()

    def test_actual_main_settled_midpage_denial_aborts_before_match_reads(self):
        with patch.object(mod, "_quick_input_guard", return_value=(True,"fixture","",0)), \
             patch.object(mod.requests, "get", side_effect=[
                 self.response(), self.response(body=self.settled_rows(1,1000),
                     headers={"content-range":"0-999/1001"}), self.response(402)]) as get, \
             patch.object(mod.requests,"post") as post, \
             patch.object(mod, "save_model_to_supabase") as save:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod.main()
        self.assertEqual([c.args[0].split("/")[-1] for c in get.call_args_list],
                         ["results.csv","ml_tips","ml_tips"])
        post.assert_not_called()
        save.assert_not_called()

    def test_truncated_settled_tip_page_blocks_actual_main(self):
        with patch.object(mod, "_quick_input_guard", return_value=(True,"fixture","",0)), \
             patch.object(mod.requests, "get", side_effect=[
                 self.response(), self.response(body=[dict.fromkeys(
                     ("id","date","league","home_team","away_team","actual_score","result"))],
                     headers={"content-range":"0-0/2"})]) as get, \
             patch.object(mod, "save_model_to_supabase") as save:
            with self.assertRaisesRegex(mod.TrainingReadError,"incomplete exact-count"):
                mod.main()
        self.assertEqual(get.call_count,2)
        save.assert_not_called()

    def test_quota_during_existing_model_metadata_or_save_aborts(self):
        with patch.object(mod.requests, "get", return_value=self.response(402)) as get:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod._existing_model_meta("offline")
            get.assert_called_once()
        with patch.object(mod, "_keep_existing_model", return_value=False), \
             patch.object(mod.requests, "post", return_value=self.response(402)) as post:
            with self.assertRaisesRegex(mod.TrainingReadError,"HTTP 402"):
                mod.save_model_to_supabase(object(), {"model_name":"offline"})
            post.assert_called_once()

    def test_global_quota_retry_zero_yields_one_transport_request(self):
        import netrattler_quota_retry as retry
        import os
        # sitecustomize normally installs this wrapper at startup. Exercise
        # exactly its actual Session.send closure with a synthetic transport.
        sess = mod.requests.Session()
        req = mod.requests.Request("GET","https://synthetic.invalid/rest/v1/match_results").prepare()
        with patch.dict(os.environ,{"NETRATTLER_QUOTA_RETRIES":"0","NETRATTLER_QUOTA_RETRY":"1"}), \
             patch.object(retry,"_INSTALLED",False),patch.object(retry,"_FAILED_ROUNDS",0), \
             patch.object(retry.time,"sleep") as sleep, \
             patch.object(mod.requests.sessions.Session,"send",return_value=self.response(402)) as transport:
            self.assertEqual(retry._delays(),[])
            self.assertTrue(retry.install())
            self.assertEqual(sess.send(req).status_code,402)
            transport.assert_called_once()
            sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
