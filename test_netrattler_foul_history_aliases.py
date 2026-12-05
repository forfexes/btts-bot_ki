import unittest
import netrattler_foul_props as p


class PlayerHistoryTeamAliases(unittest.TestCase):
    def test_provider_aliases(self):
        for a, b in (("Hoffenheim", "TSG Hoffenheim"),
                     ("Hoffenheim", "1899 Hoffenheim"),
                     ("TSG 1899 Hoffenheim", "1899 Hoffenheim"),
                     ("West Brom", "West Bromwich Albion"),
                     ("Freiburg", "SC Freiburg")):
            self.assertTrue(p.same_team(a, b), (a, b))
            self.assertTrue(p.same_team(b, a), (b, a))

    def test_different_squads_remain_separate(self):
        for unknown in ("Hoffenheim II", "Hoffenheim U19", "TSG Hoffenheim Frauen",
                        "FC Hoffenheim Youth", "Freiburg"):
            self.assertFalse(p.same_team("Hoffenheim", unknown))
        self.assertFalse(p.same_team("West Brom", "West Ham"))
        self.assertFalse(p.same_team("West Brom", "West Bromwich Albion Reserves"))

    def test_existing_full_window_is_retrieved(self):
        from datetime import date, timedelta
        rows = [{"player_name":"QA", "team":"TSG Hoffenheim", "match_date":
                 (date.today()-timedelta(days=i)).isoformat(), "minutes":90,
                 "shots":2, "sot":1} for i in range(1,16)]
        rows.insert(0, {**rows[0],"team":"Hoffenheim U19", "sot":9})
        by = p.player_rows(rows, "Hoffenheim", str, "Hoffenheim")
        entries = p.foul_profiles(by, "Hoffenheim", "Freiburg vs Hoffenheim", "Bundesliga", "")
        self.assertEqual(entries[0]["sot"], [1]*15)
        self.assertEqual(entries[0]["observed_games"], 15)
