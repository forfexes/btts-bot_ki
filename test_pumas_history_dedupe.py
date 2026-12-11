import io
import unittest
from unittest.mock import Mock, patch

import netrattler_match_history_sync as sync
import netrattler_stats_match_cards as cards
from netrattler_pumas_history import dedupe_pumas_history


def fixture(day, home, away, goals=(2, 1), division="MEX", **extra):
    return dict(match_date=day, home_team=home, away_team=away, division=division,
                home_score=goals[0], away_score=goals[1], **extra)


class PumasHistoryDedupeTest(unittest.TestCase):
    def setUp(self):
        self.pair = [
            fixture("2024-05-05", "U.N.A.M.- Pumas", "Toluca"),
            fixture("2024-05-05", "UNAM Pumas", "Toluca"),
        ]
        self.base = [
            fixture("2024-03-01", "Toluca", "UNAM Pumas", (1, 0)),
            fixture("2024-03-02", "UNAM Pumas", "Club Leon", (1, 0)),
            fixture("2024-03-03", "Toluca", "Club America", (0, 0)),
        ]

    def context(self, supabase, github):
        tip = {"match": "UNAM Pumas vs Toluca", "league": "Liga MX"}
        with patch.object(cards, "_load_results", return_value=[]), \
             patch.object(cards, "_load_github_matches", return_value=github), \
             patch.object(cards, "_load_history_from_supabase", return_value=supabase), \
             patch.dict(cards.os.environ, {"ENABLE_CARD_HISTORY": "true"}):
            self.assertEqual(cards.attach_history_context({"btts": [tip]}), 1)
        return tip

    def test_supabase_only_history_does_not_double_count(self):
        tip = self.context(self.base + self.pair, [])
        self.assertEqual(tip["h2h_matches"], 2)
        self.assertEqual(tip["h2h_btts"], "1/2")
        self.assertEqual(tip["avg_goals_home"], 1.0)

    def test_cross_source_agreement_does_not_double_count(self):
        tip = self.context([self.pair[1]], self.base + [self.pair[0]])
        self.assertEqual(tip["h2h_matches"], 2)

    def test_cross_source_conflict_is_not_selected(self):
        alternate = dict(self.pair[1], away_score=3)
        more = [
            fixture("2024-03-04", "UNAM Pumas", "Puebla", (2, 0)),
            fixture("2024-03-05", "Toluca", "Puebla", (2, 0)),
        ]
        tip = self.context([alternate], self.base + more + [self.pair[0]])
        self.assertEqual(tip["h2h_matches"], 1)
        self.assertEqual(cards.STATS["history_pumas_result_conflicts"], 1)

    def test_squads_competition_and_home_away_not_merged(self):
        rows = [
            self.pair[0],
            dict(self.pair[1], division="Mexican Cup"),
            dict(self.pair[1], home_team="UNAM Pumas Women"),
            dict(self.pair[1], home_team="Toluca", away_team="UNAM Pumas"),
            dict(self.pair[1], away_team="Toluca II"),
        ]
        self.assertEqual(dedupe_pumas_history(rows), (rows, 0, 0))

    def test_import_row_keeps_complete_half_time_without_mixing(self):
        precise = dict(self.pair[0], ft_home=2, ft_away=1, ht_home=1, ht_away=0)
        blank = dict(self.pair[1], ft_home=2, ft_away=1)
        self.assertEqual(dedupe_pumas_history([blank, precise]), ([precise], 1, 0))
        self.assertEqual(dedupe_pumas_history([dict(blank, ht_home=0), precise]), ([], 0, 1))

    def test_import_main_uploads_only_one_agreeing_input(self):
        csv_data = (
            "Division,MatchDate,HomeTeam,AwayTeam,FTHome,FTAway,HTHome,HTAway\n"
            "MEX,2026-11-01,U.N.A.M.- Pumas,Toluca,2,1,1,0\n"
        )
        supplement = dict(division="MEX", match_date="2026-11-01", home_team="UNAM Pumas",
                          away_team="Toluca", ft_home=2, ft_away=1, ht_home=1, ht_away=0)
        downloaded = Mock()
        downloaded.iter_content.return_value = []
        def local_open(_path, mode="r", **_kwargs):
            return io.BytesIO() if mode == "wb" else io.StringIO(csv_data)
        with patch.object(sync, "SB", "http://offline"), patch.object(sync, "KEY", "mock"), \
             patch.object(sync.sys, "argv", ["sync"]), patch.object(sync, "operational_rows", side_effect=list), \
             patch.object(sync.requests, "get", return_value=downloaded), \
             patch.object(sync.requests, "post", return_value=Mock(ok=True)) as post, \
             patch.object(sync, "football_data_rows", return_value=[supplement]), \
             patch.object(sync, "open", side_effect=local_open, create=True):
            self.assertEqual(sync.main(), 0)
        self.assertEqual(post.call_args.kwargs["json"], [supplement])

    def test_supabase_reader_preserves_division_and_half_time_proof(self):
        source = Mock(ok=True)
        source.json.return_value = [dict(self.pair[0], ft_home=2, ft_away=1, ht_home=1, ht_away=0)]
        with patch.object(cards, "_sb", return_value=("http://offline/netrattler_match_cards", {})), \
             patch.object(cards.requests, "get", return_value=source) as get:
            rows = cards._load_history_from_supabase()
        self.assertIn("division", get.call_args.kwargs["params"]["select"])
        self.assertEqual((rows[0]["division"], rows[0]["ht_home"]), ("MEX", 1))


if __name__ == "__main__":
    unittest.main()
