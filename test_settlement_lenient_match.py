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


if __name__ == "__main__":
    unittest.main()
