"""Lenient result matching: fixes real-world naming/timezone gaps, never mixes men/women/ambiguous."""
import importlib.util, pathlib, unittest

spec = importlib.util.spec_from_file_location("sett", pathlib.Path(__file__).resolve().parent / "netrattler_settlement_v16_final.py")
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


def res(h, a, hs, aw, d, league="", src="fotmob"):
    return {"home_team": h, "away_team": a, "home_score": hs, "away_score": aw, "match_date": d, "league": league, "source": src}


def tip(match, d, league=""):
    return {"match": match, "match_date": d, "league": league}


class Lenient(unittest.TestCase):
    def test_club_prefix_suffix(self):
        r = mod.find_result(tip("Casertana FC vs SS Monopoli", "2026-10-10", "Italy - Serie C, Group C"),
                            [res("Casertana", "Monopoli", 3, 1, "2026-10-10", "Serie C")])
        self.assertEqual((r["home_score"], r["away_score"]), (3, 1))

    def test_long_official_name(self):
        r = mod.find_result(tip("Kayserispor vs Manisa", "2026-10-09"),
                            [res("Kayserispor", "Manisa Futbol Kulübü", 3, 2, "2026-10-09")])
        self.assertIsNotNone(r)

    def test_plus_one_day_timezone(self):
        r = mod.find_result(tip("Tractor vs Al-Shamal", "2026-10-11"),
                            [res("Tractor", "Al-Shamal", 0, 0, "2026-10-12")])
        self.assertIsNotNone(r)

    def test_women_tip_never_gets_men_result(self):
        r = mod.find_result(tip("Tokyo Verdy Beleza vs Sanfrecce Hiroshima Regina", "2026-10-11", "Japan - League Cup Women"),
                            [res("Tokyo Verdy", "Sanfrecce Hiroshima", 0, 2, "2026-10-11", "J.League Cup")])
        self.assertIsNone(r)

    def test_conflicting_scores_stay_unsettled(self):
        r = mod.find_result(tip("Casertana FC vs SS Monopoli", "2026-10-10"),
                            [res("Casertana", "Monopoli", 3, 1, "2026-10-10"),
                             res("Casertana", "Monopoli", 2, 1, "2026-10-10", src="espn")])
        self.assertIsNone(r)

    def test_agreeing_sources_settle(self):
        r = mod.find_result(tip("Casertana FC vs SS Monopoli", "2026-10-10"),
                            [res("Casertana", "Monopoli", 3, 1, "2026-10-10"),
                             res("Casertana FC", "SS Monopoli", 3, 1, "2026-10-10", src="espn")])
        self.assertIsNotNone(r)

    def test_wrong_opponent_not_matched(self):
        r = mod.find_result(tip("Casertana FC vs SS Monopoli", "2026-10-10"),
                            [res("Casertana", "Foggia", 3, 1, "2026-10-10")])
        self.assertIsNone(r)

    def test_two_days_off_not_matched(self):
        r = mod.find_result(tip("Casertana FC vs SS Monopoli", "2026-10-10"),
                            [res("Casertana", "Monopoli", 3, 1, "2026-10-13")])
        self.assertIsNone(r)


class AnchoredPair(unittest.TestCase):
    def check(self, t, r, league=""):
        return mod.find_result(tip(t, "2026-09-19", league), [res(r[0], r[1], 1, 0, "2026-09-19")])

    def test_real_backlog_pairs(self):
        self.assertIsNotNone(self.check("Boston City Brasil vs Betim", ("Boston City U20", "Betim U20"), "Brazil - Mineiro U20"))
        self.assertIsNotNone(self.check("Borac Cacak vs Metalac Gornji Milanovac", ("Borac Cacak", "Metalac GM")))
        self.assertIsNotNone(self.check("Chambly Oise vs Dieppe", ("Chambly Thelle FC", "Dieppe")))
        self.assertIsNotNone(self.check("1 FC Nuremberg vs VFL Wolfsburg", ("1. FC Nürnberg", "VfL Wolfsburg")))

    def test_generic_word_is_no_identity(self):
        self.assertIsNone(self.check("Santos vs Atletico Mineiro", ("Santos", "Atletico Goianiense")))

    def test_unrelated_opponent_and_both_weak(self):
        self.assertIsNone(self.check("Real Cundinamarca vs Inter Bogota", ("Real Madrid", "Inter")))
        self.assertIsNone(self.check("Chambly Oise vs Dieppe", ("Chambly Thelle FC", "Rouen")))


class SisterRowHalfTime(unittest.TestCase):
    def test_same_day_duplicate_keeps_ht(self):
        keep = res("A", "B", 1, 1, "2026-10-05", src="espn")
        keep["ht_home"] = keep["ht_away"] = None
        other = dict(res("A", "B", 1, 1, "2026-10-05"), ht_home=0, ht_away=1)
        mod._merge_halftime(keep, other)
        self.assertEqual((keep["ht_home"], keep["ht_away"]), (0, 1))

    def rows(self, ht_ft=(1, 1), league="Liga Profesional", ht=(1, 0)):
        late = res("Banfield", "Rosario Central", ht_ft[0], ht_ft[1], "2026-10-06", league)
        late["ht_home"], late["ht_away"] = ht
        return [res("Banfield", "Rosario Central", 1, 1, "2026-10-05", "torneo-clausura", "espn"), late]

    def ht(self, rows):
        r = mod.find_result(tip("Banfield vs Rosario Central", "2026-10-05", "Argentina - Liga Pro"), rows)
        return (r["home_score_ht"], r["away_score_ht"])

    def test_next_day_row_supplies_ht(self):
        self.assertEqual(self.ht(self.rows()), (1, 0))

    def test_different_fulltime_never_lends_ht(self):
        self.assertEqual(self.ht(self.rows(ht_ft=(2, 1))), (None, None))

    def test_implausible_ht_ignored(self):
        self.assertEqual(self.ht(self.rows(ht=(2, 0))), (None, None))

    def test_other_category_never_lends_ht(self):
        self.assertEqual(self.ht(self.rows(league="Liga Profesional Women")), (None, None))


class HalfTime(unittest.TestCase):
    TIP = {"market": "over15_ht", "market_name": "Over 1.5 HT", "tip": "Over 1.5 Tore HT", "match": "A vs B", "date": "2026-10-10"}

    def test_ht_from_match_results_columns(self):
        self.assertEqual(mod.settle_score_market(self.TIP, {"home_score": 2, "away_score": 1, "raw": {"ht_home": 1, "ht_away": 1, "source": "thesportsdb"}})[0], "win")
        self.assertEqual(mod.settle_score_market(self.TIP, {"home_score": 2, "away_score": 1, "raw": {"ht_home": 0, "ht_away": 1, "source": "thesportsdb"}})[0], "loss")

    def test_impossible_ht_rejected(self):
        r = {"home_score": 1, "away_score": 0, "raw": {"ht_home": 2, "ht_away": 0, "source": "fotmob"}}
        self.assertEqual(mod.settle_score_market(self.TIP, r)[0], "pending")

    def test_missing_ht_stays_pending(self):
        self.assertEqual(mod.settle_score_market(self.TIP, {"home_score": 2, "away_score": 1, "raw": {}})[0], "pending")


class AbbreviationTests(unittest.TestCase):
    def test_la_galaxy(self):
        res = [{"home_team": "Minnesota United FC", "away_team": "LA Galaxy", "match_date": "2026-09-19",
                "home_score": 2, "away_score": 3, "source": "espn"}]
        tip = {"match": "Minnesota United vs Los Angeles Galaxy", "league": "USA - Major League Soccer",
               "date": "2026-09-19", "market": "btts", "tip": "YES"}
        r = mod.find_result(tip, res)
        self.assertIsNotNone(r)
        self.assertEqual((r["home_score"], r["away_score"]), (2, 3))

    def test_los_angeles_fc_not_galaxy(self):
        res = [{"home_team": "Minnesota United FC", "away_team": "LA Galaxy", "match_date": "2026-09-19",
                "home_score": 2, "away_score": 3, "source": "espn"}]
        tip = {"match": "Minnesota United vs Los Angeles FC", "league": "USA - Major League Soccer",
               "date": "2026-09-19", "market": "btts", "tip": "YES"}
        self.assertIsNone(mod.find_result(tip, res))




class CorruptWorldCupEvidence(unittest.TestCase):
    source = "github:openfootball/worldcup"
    bad = {"source":source, "match_date":"2026-07-16", "home_team":"16 July England",
           "away_team":"Mexico","home_score":2,"away_score":0,"status":"finished","league":"worldcup"}
    good = {"source":source, "match_date":"2026-07-16", "home_team":"Mexico",
            "away_team":"QA Opponent","home_score":3,"away_score":1,"status":"finished","league":"worldcup"}

    def test_exact_source_guard_and_real_settlement(self):
        from netrattler_result_source_guard import malformed_worldcup_result
        self.assertTrue(malformed_worldcup_result(self.bad))
        self.assertTrue(malformed_worldcup_result(dict(self.bad, home_team="Mexico",away_team="12 July West Germany")))
        self.assertFalse(malformed_worldcup_result(self.good))
        self.assertFalse(malformed_worldcup_result(dict(self.bad,source="espn")))
        self.assertFalse(malformed_worldcup_result(dict(self.bad,source=None)))
        self.assertIsNone(mod.find_result(tip("England vs Mexico","2026-07-16"),[dict(self.bad)]))
        actual=mod.find_result(tip("Mexico vs QA Opponent","2026-07-16"),[dict(self.good)])
        self.assertEqual((actual["home_score"],actual["away_score"]),(3,1))

    def test_corrupt_rows_do_not_suppress_public_fallback(self):
        from unittest.mock import patch
        with patch.dict("os.environ",{"RESULT_PUBLIC_FALLBACK_IF_DB_ROWS_LT":"1"}), \
             patch.object(mod,"RESULT_TABLES",{"match_results":["match_date"]}), \
             patch.object(mod,"sb_get_paged",return_value=[dict(self.bad)]), \
             patch.object(mod,"public_results",return_value=[dict(self.good)]) as public, \
             patch.object(mod,"_adjacent_db_results",return_value=[]):
            rows=mod.load_results(["2026-07-16"])
        self.assertEqual(rows,[self.good])
        public.assert_called_once_with("2026-07-16")

    def test_worldcup_text_actual_parser_requires_exact_file_year_and_line_date(self):
        import ast,re,hashlib
        from datetime import datetime
        from typing import List,Dict,Any
        from netrattler_result_source_guard import worldcup_path_year
        tree=ast.parse(pathlib.Path(__file__).with_name("scrape_player_stats.py").read_text(encoding="utf-8"))
        names={"_football_txt_date_aliases","_parse_football_txt_results","fetch_github_open_source_results"}
        ns={"re":re,"hashlib":hashlib,"datetime":datetime,"List":List,"Dict":Dict,"Any":Any}
        exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names],
                                type_ignores=[]),"scrape_player_stats.py","exec"),ns)
        parse=ns["_parse_football_txt_results"]
        raw="16 July England 2-0 Mexico\n12 July West Germany 5-0 Switzerland\n# archive indexed 2026\n"
        self.assertEqual(parse(raw,"2026-07-16",self.source,"worldcup",
                               source_year=worldcup_path_year("1966/worldcup.txt","2026")),[])
        current=worldcup_path_year("2026/worldcup.txt","2026")
        accepted=parse("16 July 2026 Mexico 3-1 QA Opponent\n12 July Mexico 1-3 Other\n",
                       "2026-07-16",self.source,"worldcup",source_year=current)
        self.assertEqual(len(accepted),1)
        self.assertEqual((accepted[0]["home_team"],accepted[0]["away_team"]),("Mexico","QA Opponent"))
        self.assertEqual(parse("16 July 1966 England 2-0 Mexico","2026-07-16",self.source,
                               "worldcup",source_year=current),[])
        self.assertIsNone(worldcup_path_year("1966-2026/worldcup.txt","2026"))
        from types import SimpleNamespace
        calls=[]
        def fetch(owner,repo,path):
            calls.append(path)
            return "16 July Mexico 3-1 QA Opponent"
        ns.update(USE_GITHUB_OPEN_SOURCES=True,GITHUB_OPEN_SOURCE_REPOS=[("openfootball","worldcup","results")],
                  _github_tree_files=lambda *a:["1966/worldcup.txt","2026/worldcup.txt"],
                  _github_raw=fetch,SOURCE_MAX_EVENTS=100,SOURCE_SLEEP=0,
                  time=SimpleNamespace(sleep=lambda s:None))
        accepted=ns["fetch_github_open_source_results"]("2026-07-16")
        self.assertEqual(calls,["2026/worldcup.txt"])
        self.assertEqual(len(accepted),1)
        self.assertEqual(accepted[0]["home_team"],"Mexico")

    def test_stats_loader_matchup_form_and_side_backfill_exclude_only_corrupt_rows(self):
        from datetime import date
        from unittest.mock import Mock,patch
        import netrattler_stats_match_cards as stats
        import netrattler_matchup as matchup
        import netrattler_card_team_form as form
        import netrattler_player_side_backfill as side
        with patch.object(stats,"_sb",return_value=("https://example.test/netrattler_match_cards",{})), \
             patch.object(stats.requests,"get",return_value=Mock(ok=True,json=lambda:[self.bad,self.good])) as get:
            self.assertEqual(stats._load_results(),[self.good])
        self.assertIn("source",get.call_args.kwargs["params"]["select"])
        self.assertEqual(matchup.aggregate([self.bad,self.good]),matchup.aggregate([self.good]))
        self.assertEqual(form.snapshot([self.bad,self.good],"Mexico",date(2026,7,21)),"S")
        self.assertEqual(form.snapshot([dict(self.bad,source=None)],"Mexico",date(2026,7,21)),"N")
        player={"match_date":"2026-07-16","team":"Mexico","event_id":"qa"}
        updates,_=side.derive([player],[self.bad])
        self.assertFalse(updates)
        updates,_=side.derive([player],[self.bad,self.good])
        self.assertEqual(updates,{("qa","Mexico"):("Mexico","QA Opponent")})

class SettlementReadFailure(unittest.TestCase):
    def test_permanent_keyset_http_failure_aborts_without_retry_or_partial_history(self):
        from unittest.mock import Mock, patch
        first = Mock(status_code=200, text="rows", json=lambda: [{"settlement_id":"qa-1"}])
        for status in (400, 401, 402, 403, 404, 422):
            with self.subTest(status=status), patch.object(mod, "SUPABASE_URL", "https://example.test"), \
                 patch.object(mod, "SUPABASE_KEY", "qa"), \
                 patch.object(mod.requests, "get", side_effect=[first, Mock(status_code=status, text="error")]) as get, \
                 patch.object(mod.time, "sleep") as sleep:
                self.assertIsNone(mod.sb_get_keyset("netrattler_settlements", "settlement_id", {}, page_size=1))
                self.assertEqual(get.call_count, 2)
                self.assertEqual(get.call_args.kwargs["params"]["settlement_id"], "gt.qa-1")
                sleep.assert_not_called()

    def test_transient_keyset_failures_are_retried_with_original_cursor(self):
        from unittest.mock import Mock, patch
        for status in (408, 429, 500, 502, 503, 504):
            with self.subTest(status=status), patch.object(mod, "SUPABASE_URL", "https://example.test"), \
                 patch.object(mod, "SUPABASE_KEY", "qa"), \
                 patch.object(mod.requests, "get", side_effect=[
                     Mock(status_code=status, text="transient"),
                     Mock(status_code=200, text="success", json=lambda: [{"settlement_id":"qa-2"}])
                 ]) as get, patch.object(mod.time, "sleep") as sleep:
                self.assertEqual(mod.sb_get_keyset("netrattler_settlements", "settlement_id", {}),
                                 [{"settlement_id":"qa-2"}])
                self.assertEqual(get.call_count, 2)
                self.assertEqual(get.call_args_list[0].kwargs["params"], get.call_args_list[1].kwargs["params"])
                sleep.assert_called_once_with(2)

    def test_existing_settlements_aborts_on_payment_required_first_page(self):
        from unittest.mock import Mock, patch
        with patch.object(mod, "SUPABASE_URL", "https://example.test"), \
             patch.object(mod, "SUPABASE_KEY", "qa"), \
             patch.object(mod.requests, "get", return_value=Mock(status_code=402, text="quota")) as get, \
             patch.object(mod.time, "sleep") as sleep:
            with self.assertRaises(SystemExit) as exc:
                mod.existing_settlements()
            self.assertEqual(exc.exception.code, 3)
            get.assert_called_once()
            sleep.assert_not_called()

class CornerScopeIntegrity(unittest.TestCase):
    def test_corner_totals_never_settle_a_player_or_unknown_scope(self):
        base = {"match": "Home QA vs Away QA", "market": "Corners", "line": 5,
                "match_date": "2026-12-28"}
        result = {"home_team": "Home QA", "away_team": "Away QA",
                  "home_score": 2, "away_score": 1, "match_date": "2026-12-28",
                  "raw": {"home_corners": 7, "away_corners": 4}}
        valid = [
            ({"market": "corners", "tip": "Over 9.5 Ecken",
              "selection": "Over 9.5 Ecken", "line": 9.5}, ("win", "Corners 11 · ≥ 9.5")),
            ({"category": "team_corners", "player": "Home QA",
              "market": "Team Corners 5+"}, ("win", "Corners 7 · ≥ 5")),
            ({"category": "team_corners", "team": "Away QA",
              "market": "Team Corners 5+"}, ("loss", "Corners 4 · ≥ 5")),
            ({"category": "match_corners", "player": "Total",
              "market": "Match Corners 10+", "line": 10}, ("win", "Corners 11 · ≥ 10")),
            ({"selection": "Away QA", "category": "corners",
              "market": "Away QA Corners 5+"}, ("loss", "Corners 4 · ≥ 5")),
        ]
        for fields, expected in valid:
            with self.subTest(valid=fields):
                self.assertEqual(mod.settle_player_market(dict(base, **fields), [], result), expected)
        invalid = [
            {"player": "John Example"}, {"player": "John Example", "team": "Home QA"},
            {"player_name": "John Example"}, {"player_id": "123"}, {"player_team_id": "44"},
            {"athlete": "John Example"}, {"selection": "John Example over 0.5 corners"},
            {"market": "John Example Corners Over 0.5"}, {"market_scope": "player"},
            {"category": "team_corners", "player": "John Example", "team": "Home QA"},
            {"category": "match_corners", "player": "John Example"},
            {"category": "team_corners", "market": "Team Corners 5+"},
            {"market": "Team Corners 5+"}, {"category": "match_corners", "player": "Home QA"},
            {"team": "Home QA", "selection_team": "Away QA"},
            {"category": "player_corners", "player": "John Example"},
            {"market_group": "props"}, {"team": "Home QA", "market": "Match Corners 5+"},
            {"category": "team_corners", "team": "Home QA", "market": "Match Corners 5+"},
            {"team": "Over 5.5"}, {"category": "corners", "market": ""},
        ]
        # Even an existing unverified player wide-corner zero may not
        # authorise this unsupported contract or a DNP inference.
        stats = [{"player_name": "John Example", "minutes": 90, "corners": 0}]
        for fields in invalid:
            with self.subTest(invalid=fields):
                self.assertEqual(mod.settle_player_market(dict(base, **fields), stats, result)[0], "pending")

        leg = dict(base, player="John Example", category="corners", line=1)
        for group in ("props", "builder", "combo_multi"):
            with self.subTest(group=group):
                tip = dict(leg, id=group, market_group=group, odds=1.8)
                if group != "props":
                    tip = dict(base, id=group, market_group=group, odds=2.0,
                               legs=[leg, {"match": base["match"], "market": "BTTS", "category": "btts"}])
                row = mod.settle_tip(tip, [result], [])
                self.assertEqual(row["status"], "pending")
                if group != "props":
                    self.assertEqual([x["status"] for x in row["legs_payload"]], ["pending", "win"])
        self.assertFalse(mod._player_requirements([dict(leg, market_group="props")]))
        self.assertFalse(mod._player_requirements([dict(leg, category="player_corners", market_group="props")]))

    def test_native_closed_corner_contract_rejects_player_identity(self):
        leg = {"match": "Home QA vs Away QA", "market": "corners",
               "tip": "Over 9.5 Ecken", "selection": "Over 9.5 Ecken", "side": "over",
               "line": 9.5, "fixture_id": "1234", "fixture_provider": "api-football",
               "home_id": "41", "away_id": "42", "kickoff": "2026-12-28T18:00:00+00:00",
               "quote_id": "1234:11:45:over:9.5"}
        self.assertIsNotNone(mod._native_corner_leg_identity(leg))
        for key in ("player_name", "player_id", "athlete_name", "player_team_id"):
            with self.subTest(key=key):
                self.assertIsNone(mod._native_corner_leg_identity(dict(leg, **{key: "unknown"})))



if __name__ == "__main__":
    unittest.main()
