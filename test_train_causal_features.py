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


if __name__ == "__main__":
    unittest.main()
