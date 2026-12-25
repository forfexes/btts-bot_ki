"""Hermetic original-only Fouls Builder QA: no network or Telegram sending."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

import netrattler_foul_props as props
from netrattler_fouls_builder_premium import (
    prepare_quoted_builder, lineup_from_api_football, scout_foul_candidates,
    confirmed_api_football_starter, bind_api_football_scorer_starter)


NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
HOME = ["Joe Willock", "William Osula", "Bruno Guimaraes", "A Home",
        "B Home", "C Home", "D Home", "E Home", "F Home",
        "G Home", "H Home"]
AWAY = ["Arsenal One", "Arsenal Two", "Arsenal Three", "Arsenal Four",
        "Arsenal Five", "Arsenal Six", "Arsenal Seven", "Arsenal Eight",
        "Arsenal Nine", "Arsenal Ten", "Arsenal Eleven"]


def evidence():
    fixture = {
        "fixture_id": 80001, "home_team_id": 10, "away_team_id": 20,
        "home": "Newcastle United", "away": "Arsenal", "league": "Premier League",
        "status": "NS", "kickoff": (NOW + timedelta(minutes=80)).isoformat(),
    }
    lineup = {
        "source": "api_football", "confirmed": True,
        "confirmed_at": (NOW - timedelta(minutes=8)).isoformat(),
        "fixture_id": 80001,
        "home": {"team_id": 10, "starters": HOME[:]},
        "away": {"team_id": 20, "starters": AWAY[:]},
    }
    series = [3, 2, 2, 4, 3, 2, 1, 4, 2, 2, 3, 4, 2, 1, 3]
    profiles = []
    for name in HOME[:3] + AWAY[:2]:
        team = "Arsenal" if name.startswith("Arsenal") else "Newcastle United"
        profiles.append({
            "player": name, "team": team,
            "match": "Newcastle United vs Arsenal",
            "source": "foul_profile", "history_order": "latest_first",
            "fouls": series[:], "fouls_won": series[:],
            "minutes_series": [90] * 15,
        })
    quote = {
        "observed": True, "quote_source": "bookmaker_direct",
        "bookmaker": "QA Sportsbook", "quote_id": "TEST-QUOTE-1",
        "fixture_id": 80001, "home_team_id": 10, "away_team_id": 20,
        "observed_at": (NOW - timedelta(minutes=2)).isoformat(),
        "combined_decimal_odds": 61.0,
        "legs": [
            {"player": "Joe Willock", "team_id": 10,
             "market": "fouls_committed", "threshold": 2, "selection_id": "qa-1"},
            {"player": "William Osula", "team_id": 10,
             "market": "fouls_committed", "threshold": 3, "selection_id": "qa-2"},
            {"player": "Bruno Guimaraes", "team_id": 10,
             "market": "fouls_won", "threshold": 2, "selection_id": "qa-3"},
            {"player": "Arsenal One", "team_id": 20,
             "market": "fouls_won", "threshold": 3, "selection_id": "qa-4"},
        ],
    }
    return fixture, lineup, profiles, quote


class OriginalFoulsBuilderQA(unittest.TestCase):
    def setUp(self):
        self.fixture, self.lineup, self.profiles, self.quote = evidence()

    def go(self):
        return prepare_quoted_builder(self.fixture, self.lineup,
                                      self.profiles, self.quote, now=NOW)

    def test_exact_api_football_xi_adapter_preserves_club_membership(self):
        provider=[
            {"team":{"id":10},
             "startXI":[{"player":{"id":100+i,"name":name}}
                        for i,name in enumerate(HOME)]},
            {"team":{"id":20},
             "startXI":[{"player":{"id":200+i,"name":name}}
                        for i,name in enumerate(AWAY)]},
        ]
        x=lineup_from_api_football(self.fixture,provider,observed_at=NOW)
        self.assertEqual(x["fixture_id"],80001)
        self.assertEqual(x["home"]["team_id"],10)
        self.assertEqual(x["away"]["team_id"],20)
        self.assertEqual(x["home"]["starters"][0],"Joe Willock")
        out=prepare_quoted_builder(self.fixture,x,self.profiles,self.quote,now=NOW)
        self.assertEqual(out["legs_count"],4)

    def test_exact_starter_identity_adapter_never_uses_names_alone(self):
        provider = [
            {"team":{"id":10}, "startXI":[{"player":{"id":100+i,"name":name}}
                                          for i,name in enumerate(HOME)]},
            {"team":{"id":20}, "startXI":[{"player":{"id":200+i,"name":name}}
                                          for i,name in enumerate(AWAY)]},
        ]
        stored = lineup_from_api_football(self.fixture, provider, observed_at=NOW)
        self.assertEqual(stored["home"]["starters_by_id"]["100"], HOME[0])
        row = dict(fixture_provider="apifootball", fixture_id="80001",
                   home_id="10",away_id="20",player_id="100",player_team_id="10",
                   player=HOME[0], kickoff=self.fixture["kickoff"])
        self.assertTrue(confirmed_api_football_starter(row,self.fixture,stored,now=NOW))
        for change in (
            {"fixture_provider":"sportsgameodds"}, {"fixture_id":"80002"},
            {"home_id":"20","away_id":"10"}, {"player_id":"200"},
            {"player_team_id":"20"}, {"player_id":"0100"}, {"player_id":True},
            {"player":"Different Person"}, {"kickoff":NOW.isoformat()},
        ):
            with self.subTest(change=change):
                self.assertFalse(confirmed_api_football_starter(
                    dict(row,**change),self.fixture,stored,now=NOW))
        without_ids = deepcopy(stored)
        del without_ids["home"]["starters_by_id"]
        self.assertFalse(confirmed_api_football_starter(row,self.fixture,without_ids,now=NOW))
        stale = dict(stored,confirmed_at=(NOW-timedelta(hours=3)).isoformat())
        self.assertFalse(confirmed_api_football_starter(row,self.fixture,stale,now=NOW))
        provider[1]["startXI"][0]["player"]["id"] = 100
        with self.assertRaisesRegex(ValueError,"duplicate_provider_player_identity"):
            lineup_from_api_football(self.fixture, provider, observed_at=NOW)

    def test_observed_scorer_quote_can_bind_exact_lineup_id_without_repricing(self):
        from unittest.mock import patch
        import netrattler_apif_scorer_quotes as source
        provider = [
            {"team":{"id":10}, "startXI":[{"player":{"id":100+i,"name":name}}
                                          for i,name in enumerate(HOME)]},
            {"team":{"id":20}, "startXI":[{"player":{"id":200+i,"name":name}}
                                          for i,name in enumerate(AWAY)]},
        ]
        stored = lineup_from_api_football(self.fixture,provider,observed_at=NOW)
        ko = self.fixture["kickoff"]
        f = {"fixture":{"id":80001,"date":ko,"status":{"short":"NS"}},
             "teams":{"home":{"id":10,"name":"Newcastle United"},
                      "away":{"id":20,"name":"Arsenal"}}}
        seen = NOW - timedelta(minutes=4)
        sample = {"fixture":{"id":80001},"update":seen.isoformat(),
                  "bookmakers":[{"id":7,"name":"Pinnacle","bets":[
                      {"id":111,"name":"Home Anytime Goal Scorer",
                       "values":[{"value":HOME[0],"odd":"2.50"},{"value":"J. Willock","odd":"3.10"}]},
                      {"id":222,"name":"Away Anytime Goal Scorer",
                       "values":[{"value":AWAY[0],"odd":"3.20"}]},
                  ]}]}
        with patch.object(source.apif,"_fixtures",return_value=[f]), \
             patch.object(source.apif,"_ODDS_CACHE",{80001:[sample]}), \
             patch.object(source.apif,"_get",side_effect=AssertionError("No network")):
            rows=source.observed_scorer_quotes("Newcastle United","Arsenal",
                                              NOW.date().isoformat(),now=NOW)
        self.assertEqual(len(rows),3)
        eligible = {r["player"]: bind_api_football_scorer_starter(
            r,self.fixture,stored,now=NOW,max_quote_age=timedelta(minutes=20)) for r in rows}
        self.assertIsNone(eligible["J. Willock"])
        for name,pid,tid in ((HOME[0],"100","10"),(AWAY[0],"200","20")):
            old=next(r for r in rows if r["player"]==name)
            bound=eligible[name]
            self.assertEqual(bound["player_id"],pid)
            self.assertEqual(bound["player_team_id"],tid)
            self.assertTrue(bound["confirmed_starter"])
            self.assertEqual(bound["lineup_source"],"api_football")
            self.assertEqual(bound["lineup_confirmed_at"],NOW.isoformat())
            self.assertNotIn("confirmed_starter",old)
            self.assertNotIn("lineup_source",old)
            self.assertNotIn("lineup_confirmed_at",old)
            for field in ("quote_id","odds","quote_observed_at"):
                self.assertEqual(bound[field],old[field])
        old=next(r for r in rows if r["player"]==HOME[0])
        for change in ({"fixture_id":"90001"},{"player_id":"200"},{"player_id":100.0},
                       {"player_team_id":"20"},{"player_side":"away"},
                       {"team":"Arsenal"},{"quote_id":"changed"},
                       {"provider_market_id":True},{"quote_observed":False},
                       {"confirmed_starter":None},{"confirmed_starter":False},
                       {"confirmed_starter":"unknown"},{"lineup_source":"official_club"},
                       {"lineup_source":None},{"lineup_confirmed_at":None},
                       {"lineup_confirmed_at":(NOW-timedelta(seconds=1)).isoformat()},
                       {"quote_observed_at":(NOW-timedelta(minutes=21)).isoformat()},
                       {"quote_observed_at":(NOW+timedelta(seconds=1)).isoformat()},
                       {"kickoff":NOW.replace(tzinfo=None).isoformat()}):
            self.assertIsNone(bind_api_football_scorer_starter(
                dict(old,**change),self.fixture,stored,now=NOW,max_quote_age=timedelta(minutes=20)))
        # Same instant in another offset is valid; never compare bare local time.
        shifted=dict(old,kickoff=(NOW+timedelta(minutes=80)).astimezone(
            timezone(timedelta(hours=1))).isoformat())
        self.assertIsNotNone(bind_api_football_scorer_starter(
            shifted,self.fixture,stored,now=NOW,max_quote_age=timedelta(minutes=20)))

    def test_unicode_identity_and_api_snapshot_age_ceiling(self):
        from unicodedata import normalize
        provider = [
            {"team":{"id":10}, "startXI":[{"player":{"id":100+i,"name":name}}
                                          for i,name in enumerate(HOME)]},
            {"team":{"id":20}, "startXI":[{"player":{"id":200+i,"name":name}}
                                          for i,name in enumerate(AWAY)]},
        ]
        canonical="Joé O’Willock"
        provider[0]["startXI"][0]["player"]["name"]=canonical
        lineup=lineup_from_api_football(self.fixture,provider,observed_at=NOW)
        row=dict(fixture_provider="api-football",fixture_id="80001",home_id="10",away_id="20",
                 home=self.fixture["home"],away=self.fixture["away"],team=self.fixture["home"],
                 player_side="home",category="score",market="Anytime Goalscorer (goals)",
                 provider_bookmaker_id=7,provider_market_id=111,
                 provider_market_name="Home Anytime Goal Scorer",
                 quote_snapshot_source="api-football-prematch-scorer",
                 quote_observed=True,odds_observed=True,price_estimated=False,odds=2.5,
                 bookmaker_odds=2.5,bookmaker="Pinnacle",_source="Pinnacle",
                 quote_observed_at=(NOW-timedelta(minutes=4)).isoformat(),kickoff=self.fixture["kickoff"])
        def candidate(name, **extra):
            return dict(row,player=name,provider_player_name=name,quote_id="80001:7:111:"+name,**extra)
        exact=normalize("NFD",canonical).replace(" ","  ")
        for name in (canonical, exact):
            original=candidate(name)
            bound=bind_api_football_scorer_starter(original,self.fixture,lineup,
                now=NOW,max_quote_age=timedelta(hours=12))
            self.assertIsNotNone(bound)
            self.assertEqual(bound["quote_id"],original["quote_id"])
            self.assertEqual(bound["player"],original["player"])
            self.assertTrue(confirmed_api_football_starter(bound,self.fixture,lineup,now=NOW))
        for wrong in ("Joe O’Willock","Joé O'Willock","Joé OWillock"):
            original=candidate(wrong)
            self.assertIsNone(bind_api_football_scorer_starter(original,self.fixture,lineup,
                now=NOW,max_quote_age=timedelta(hours=12)))
            self.assertFalse(confirmed_api_football_starter(
                dict(original,player_id="100",player_team_id="10"),
                self.fixture,lineup,now=NOW))
        boundary=dict(candidate(canonical),quote_observed_at=(NOW-timedelta(hours=12)).isoformat())
        from unittest.mock import patch
        import netrattler_clean_card_renderer as clean
        with patch.object(clean,"PREMATCH_MAX_AGE",timedelta(hours=24)):
            bound=bind_api_football_scorer_starter(boundary,self.fixture,lineup,
                now=NOW,max_quote_age=timedelta(hours=24))
            self.assertIsNotNone(bound)
            self.assertEqual(bound["quote_observed_at"],boundary["quote_observed_at"])
            self.assertIsNone(bind_api_football_scorer_starter(boundary,self.fixture,lineup,
                now=NOW,max_quote_age=timedelta(minutes=20)))
            stale=dict(boundary,quote_observed_at=(NOW-timedelta(hours=12,seconds=1)).isoformat())
            self.assertIsNone(bind_api_football_scorer_starter(stale,self.fixture,lineup,
                now=NOW,max_quote_age=timedelta(hours=24)))
            for change in ({"quote_observed_at":"invalid"},{"quote_observed_at":NOW.replace(tzinfo=None).isoformat()},
                           {"quote_observed_at":(NOW+timedelta(seconds=1)).isoformat()},
                           {"fixture_provider":"sportsgameodds"},{"quote_observed":False},
                           {"quote_snapshot_source":None}):
                self.assertIsNone(bind_api_football_scorer_starter(dict(boundary,**change),self.fixture,lineup,
                    now=NOW,max_quote_age=timedelta(hours=24)))

    def test_actual_prematch_snapshot_parser_receipt_and_card_age_label(self):
        from unittest.mock import patch
        import netrattler_apif_scorer_quotes as source
        import netrattler_five_owner_dynamic_qa as gate
        from netrattler_candidate_dispatch import receipt_fields
        from netrattler_goal_hunter_card import quote_stand_title
        ko=self.fixture["kickoff"]
        fx={"fixture":{"id":80001,"date":ko,"status":{"short":"NS"}},
             "teams":{"home":{"id":10,"name":self.fixture["home"]},
                      "away":{"id":20,"name":self.fixture["away"]}}}
        item={"fixture":{"id":80001},"update":(NOW-timedelta(hours=12)).isoformat(),
              "bookmakers":[{"id":7,"name":"Pinnacle","bets":[
                  {"id":111,"name":"Home Anytime Goal Scorer",
                   "values":[{"value":HOME[0],"odd":"2.50"}]}]}]}
        with patch.object(source,"PREMATCH_MAX_AGE",timedelta(hours=24)), \
             patch.object(gate,"PREMATCH_MAX_AGE",timedelta(hours=24)), \
             patch.object(source.apif,"_fixtures",return_value=[fx]), \
             patch.object(source.apif,"_ODDS_CACHE",{80001:[item]}), \
             patch.object(source.apif,"_get",side_effect=AssertionError("No network")):
            (row,) = source.observed_scorer_quotes(self.fixture["home"],self.fixture["away"],
                                                   NOW.date().isoformat(),now=NOW)
            old_timestamp=row["quote_observed_at"]
            # Same metadata copy used by actual scorer analysis; no timestamp replacement.
            tip=dict(receipt_fields(row),match=row["match"],team=row["team"],player=row["player"])
            self.assertEqual(tip["quote_observed_at"],old_timestamp)
            self.assertEqual(gate._observed(tip,NOW),datetime.fromisoformat(ko))
            self.assertEqual(quote_stand_title(tip),"QUOTE-STAND 22.11. 01:00")
            self.assertEqual(quote_stand_title({"quote_observed_at":old_timestamp}),"QUOTE")
            # Actual current Goal Hunter compositor uses the timestamp on new
            # snapshots and the historical title for records without a marker.
            from PIL import Image
            import netrattler_goal_hunter_card as goal
            from unittest.mock import Mock
            record=dict(tip,home=self.fixture["home"],away=self.fixture["away"],
                        player_photo=None,home_crest=None,away_crest=None)
            make_image=lambda:Image.new("RGBA",(1122,1402),(8,20,35,255))
            for marked,expected in ((record,"QUOTE-STAND 22.11. 01:00"),
                                    ({k:v for k,v in record.items() if k!="quote_snapshot_source"},"QUOTE")):
                labels=Mock()
                with patch.object(goal,"_master",side_effect=make_image), \
                     patch.object(goal,"_floating"),patch.object(goal,"_text",labels):
                    png=goal._render_neon_goal(marked,datetime.fromisoformat(ko),HOME[0],
                                              2.50,"60 %",None,None,[])
                self.assertTrue(png.startswith(b"\x89PNG"))
                self.assertTrue(any(call.args[1]==expected for call in labels.call_args_list))

            for change in ({"fixture_provider":"sportsgameodds"},{"quote_id":"bad"},
                           {"player":"Different Player"},{"team":self.fixture["away"]},
                           {"quote_observed":False},{"odds_observed":False},
                           {"quote_observed_at":(NOW-timedelta(hours=12,seconds=1)).isoformat()},
                           {"quote_observed_at":(NOW+timedelta(seconds=1)).isoformat()},
                           {"quote_observed_at":"invalid"},{"kickoff":NOW.isoformat()}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    gate._observed(dict(tip,**change),NOW)
            item["update"]=(NOW-timedelta(hours=12,seconds=1)).isoformat()
            self.assertEqual(source.observed_scorer_quotes(self.fixture["home"],self.fixture["away"],
                                                            NOW.date().isoformat(),now=NOW),[])
            item["update"]=(NOW-timedelta(minutes=1)).isoformat()
            item["bookmakers"][0]["bets"][0]["values"][0]["available"]=False
            self.assertEqual(source.observed_scorer_quotes(self.fixture["home"],self.fixture["away"],
                                                            NOW.date().isoformat(),now=NOW),[])
        # Existing real-ticket foul-builder freshness remains 20 minutes.
        stale=dict(self.quote,observed_at=(NOW-timedelta(minutes=21)).isoformat())
        with self.assertRaises(ValueError):
            prepare_quoted_builder(self.fixture,self.lineup,self.profiles,stale,now=NOW)

    def test_api_lineup_wrong_club_id_and_partial_roster_rejected(self):
        provider=[
            {"team":{"id":10},
             "startXI":[{"player":{"id":100+i,"name":name}}
                        for i,name in enumerate(HOME)]},
            {"team":{"id":999},
             "startXI":[{"player":{"id":200+i,"name":name}}
                        for i,name in enumerate(AWAY)]},
        ]
        with self.assertRaisesRegex(ValueError,"provider_team_does_not_match_fixture"):
            lineup_from_api_football(self.fixture,provider,observed_at=NOW)
        provider[1]["team"]["id"]=20
        provider[1]["startXI"].pop()
        with self.assertRaisesRegex(ValueError,"incomplete_starting_eleven"):
            lineup_from_api_football(self.fixture,provider,observed_at=NOW)

    def test_research_only_scouter_has_no_fictional_price_or_joint_ev(self):
        report=scout_foul_candidates(self.fixture,self.lineup,self.profiles,now=NOW)
        self.assertFalse(report["publication_allowed"])
        self.assertIsNone(report["bookmaker_total_odds"])
        self.assertIsNone(report["model_joint_probability"])
        self.assertEqual(report["status"],"RESEARCH_ONLY_NO_BOOKMAKER_TICKET")
        candidates=report["candidates"]
        self.assertGreaterEqual(len(candidates),10)
        self.assertTrue({p["market"] for p in candidates} ==
                        {"fouls_won","fouls_committed"})
        self.assertEqual({p["threshold"] for p in candidates},{2,3})
        self.assertTrue(all(p["L10"]>=3 and p["L15"]>=4 for p in candidates))
        self.assertTrue(all(p["team_id"] in (10,20) for p in candidates))
        self.assertFalse(any("odds" in p for p in candidates))

    def test_scout_discards_unverified_old_or_wrong_club_player(self):
        self.profiles[0]["fouls"] = self.profiles[0]["fouls"][:10]
        self.profiles.append({
            "player":"Ezri Konsa","team":"Aston Villa",
            "match":"Newcastle United vs Arsenal",
            "source":"foul_profile","history_order":"latest_first",
            "fouls":[4]*15,"fouls_won":[4]*15,
        })
        report=scout_foul_candidates(self.fixture,self.lineup,self.profiles,now=NOW)
        self.assertFalse(any(p["player"]=="Ezri Konsa" for p in report["candidates"]))
        self.assertFalse(any(
            p["player"]=="Joe Willock" and p["market"]=="fouls_committed"
            for p in report["candidates"]))
        self.assertTrue(any(
            p["player"]=="Joe Willock" and p["market"]=="fouls_won"
            for p in report["candidates"]))

    def test_valid_single_match_builder_is_still_not_published(self):
        out = self.go()
        self.assertEqual(out["legs_count"], 4)
        self.assertEqual(out["combined_decimal_odds"], 61.0)
        self.assertEqual(out["combined_quote_id"], "TEST-QUOTE-1")
        self.assertEqual(out["stake_units"], 1)
        self.assertEqual(out["combined_implied_probability"], round(100 / 61, 3))
        self.assertIsNone(out["combined_model_probability"])
        self.assertIsNone(out["combined_model_edge"])
        self.assertFalse(out["published"])
        self.assertEqual(out["render_status"], "OWNER_FOULS_ORIGINAL_REQUIRED")
        self.assertEqual(out["legs"][0]["L10"], 9)
        self.assertEqual(out["legs"][0]["L15"], 13)
        self.assertEqual(out["legs"][0]["per90_l15"], round(sum(
            [3,2,2,4,3,2,1,4,2,2,3,4,2,1,3])/15, 2))

    def test_alternate_stored_foul_categories_remain_distinct(self):
        out = self.go()
        self.assertEqual(out["legs"][0]["market"], "fouls_committed")
        self.assertEqual(out["legs"][2]["market"], "fouls_won")
        self.assertNotEqual(out["legs"][0]["market_label"], out["legs"][2]["market_label"])

    def test_konsa_wrong_club_screenshot_leg_is_rejected(self):
        self.quote["legs"][3]["player"] = "Ezri Konsa"
        self.profiles.append({
            "player": "Ezri Konsa", "team": "Aston Villa",
            "match": "Aston Villa vs Newcastle United", "source": "foul_profile",
            "history_order": "latest_first", "fouls_won": [4] * 15,
        })
        with self.assertRaisesRegex(ValueError, "player_not_in_confirmed_team_lineup"):
            self.go()

    def test_quote_player_team_id_must_be_on_fixture_side(self):
        self.quote["legs"][3]["team_id"] = 300
        with self.assertRaisesRegex(ValueError, "another_fixture"):
            self.go()

    def test_lineup_must_be_confirmed_and_complete_11_per_team(self):
        self.lineup["confirmed"] = False
        with self.assertRaisesRegex(ValueError, "confirmed_starting_eleven"):
            self.go()
        self.lineup["confirmed"] = True
        self.lineup["away"]["starters"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete_starting_eleven"):
            self.go()

    def test_lineup_event_id_cannot_be_reused_for_other_game(self):
        self.lineup["fixture_id"] += 1
        with self.assertRaisesRegex(ValueError, "wrong_lineup_fixture"):
            self.go()

    def test_lineup_team_id_and_duplicate_name_are_blocked(self):
        self.lineup["home"]["team_id"] = 777
        with self.assertRaisesRegex(ValueError, "lineup_team_identity"):
            self.go()
        self.lineup["home"]["team_id"] = 10
        self.lineup["home"]["starters"][5] = "Joe Willock"
        with self.assertRaisesRegex(ValueError, "ambiguous_starting_eleven"):
            self.go()

    def test_quote_from_wrong_event_or_wrong_teams_is_blocked(self):
        for field, value in (("fixture_id", 90001),
                             ("home_team_id", 200), ("away_team_id", 300)):
            with self.subTest(field=field):
                quote = deepcopy(self.quote)
                quote[field] = value
                with self.assertRaisesRegex(ValueError, "ticket_fixture_mismatch"):
                    prepare_quoted_builder(self.fixture, self.lineup,
                                           self.profiles, quote, now=NOW)

    def test_quote_is_bookmaker_combined_ticket_not_multiplied_single_odds(self):
        for changes in (
            {"observed": False}, {"quote_source": "screenshot"},
            {"quote_source": "model"}, {"bookmaker": "calculated"},
            {"quote_id": ""}, {"combined_decimal_odds": None},
            {"combined_decimal_odds": float("nan")},
            {"combined_decimal_odds": 0.0},
        ):
            with self.subTest(changes=changes):
                quote = dict(self.quote, **changes)
                with self.assertRaises(ValueError):
                    prepare_quoted_builder(self.fixture, self.lineup,
                                           self.profiles, quote, now=NOW)

    def test_stale_quote_and_future_market_are_rejected(self):
        self.quote["observed_at"] = (NOW - timedelta(minutes=21)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale_or_future_bookmaker"):
            self.go()
        self.quote["observed_at"] = (NOW + timedelta(minutes=2)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale_or_future_bookmaker"):
            self.go()

    def test_fixture_must_not_have_started(self):
        self.fixture["status"] = "LIVE"
        with self.assertRaisesRegex(ValueError, "already_started"):
            self.go()
        self.fixture["status"] = "NS"
        self.fixture["kickoff"] = (NOW - timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "prematch_window"):
            self.go()

    def test_missing_l15_history_fails_closed_not_zero_filled(self):
        self.profiles[0]["fouls"] = self.profiles[0]["fouls"][:10]
        with self.assertRaisesRegex(ValueError, "l15_history_missing"):
            self.go()

    def test_history_order_and_missing_observation_are_blocked(self):
        self.profiles[0]["history_order"] = "unknown"
        with self.assertRaisesRegex(ValueError, "history_order"):
            self.go()
        self.profiles[0]["history_order"] = "latest_first"
        self.profiles[0]["fouls"][4] = None
        with self.assertRaisesRegex(ValueError, "invalid_observed_foul"):
            self.go()

    def test_wrong_market_semantics_and_nonbookmaker_line(self):
        self.quote["legs"][2]["market"] = "fouls_committed"
        self.quote["legs"][3]["market"] = "fouls_committed"
        with self.assertRaisesRegex(ValueError, "both_foul_directions"):
            self.go()
        self.quote["legs"][2]["market"] = "fouls_won"
        self.quote["legs"][3]["market"] = "fouls_won"
        self.quote["legs"][2]["threshold"] = 1
        with self.assertRaisesRegex(ValueError, "unsupported_foul_line"):
            self.go()

    def test_duplicate_player_and_selection_rejected(self):
        self.quote["legs"][1]["player"] = "Joe Willock"
        with self.assertRaisesRegex(ValueError, "duplicate_player"):
            self.go()
        self.quote["legs"][1]["player"] = "William Osula"
        self.quote["legs"][1]["selection_id"] = "qa-1"
        with self.assertRaisesRegex(ValueError, "duplicate_player_or_selection"):
            self.go()

    def test_profile_must_match_club_and_exact_fixture(self):
        self.profiles[0]["team"] = "Manchester United"
        with self.assertRaisesRegex(ValueError, "player_history_or_fixture"):
            self.go()
        self.profiles[0]["team"] = "Newcastle United"
        self.profiles[0]["match"] = "Newcastle United vs Aston Villa"
        with self.assertRaisesRegex(ValueError, "player_history_or_fixture"):
            self.go()

    def test_foul_profile_producer_preserves_15_observations(self):
        rows = [{
            "minutes": 90, "fouls_committed": 2, "fouls_won": 3,
            "shots": 2, "sot": 1, "tackles": 1,
        } for _ in range(15)]
        prof = props.foul_profiles({"Test Player": rows}, "Newcastle United",
                                   "Newcastle United vs Arsenal",
                                   "Premier League", "2026-11-22")
        self.assertEqual(len(prof), 1)
        self.assertEqual(len(prof[0]["fouls"]), 15)
        self.assertEqual(len(prof[0]["fouls_won"]), 15)
        self.assertEqual(prof[0]["history_order"], "latest_first")
        self.assertEqual(len(prof[0]["minutes_series"]), 15)


if __name__ == "__main__":
    unittest.main(verbosity=2)
