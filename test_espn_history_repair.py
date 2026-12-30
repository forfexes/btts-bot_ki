"""Exercise the one-time history repair against an isolated in-memory database."""
import sqlite3
import unittest
from pathlib import Path

SQL = (Path(__file__).parent / "sql/espn_history_repair.sql").read_text()


class HistoryRepair(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            ATTACH DATABASE ':memory:' AS public;
            CREATE TABLE public.fplci_player_match (
                source, match_id, player_id, match_date, team, opponent, league, player_name,
                is_home, minutes, shots, shots_on, goals, assists, fouls_drawn, fouls_committed,
                tackles, saves, yellow, red);
            CREATE TABLE public.player_game_log (
                source, player_id, match_date, player_name, team, league, event_id, player_key,
                home_team, away_team, minutes, shots, sot, goals, assists, fouls_won, fouls_committed,
                tackles, saves, yellow_cards, red_cards);
            CREATE TABLE public.match_results (
                source, event_id, match_date, home_team, away_team, status, home_score, away_score);
            INSERT INTO public.match_results VALUES
                ('espn','101','2024-01-01','Home','Away','finished',0,1);
            INSERT INTO public.fplci_player_match VALUES
                ('espn','espn-101',1,'2024-01-01','Away','Home','League','Player',0,78,
                 2,1,1,0,1,2,1,NULL,0,0),
                ('espn','espn-101',2,'2024-01-01','Home','Away','League','Other',1,90,
                 0,0,0,0,1,1,1,NULL,0,0);
            INSERT INTO public.player_game_log VALUES
                ('espn','1','2024-01-01','Player','Away','League','2024-01-01:player','player',
                 NULL,NULL,NULL,2,1,1,0,1,2,1,NULL,0,0);
        """)

    def apply(self):
        self.db.execute(SQL)
        return self.db.execute("SELECT changes()").fetchone()[0]

    def test_existing_stats_preserved_and_rerun_is_noop(self):
        self.assertEqual(self.apply(), 1)
        self.assertEqual(self.db.execute(
            "SELECT minutes,home_team,away_team,goals,saves FROM public.player_game_log"
        ).fetchone(), (78, "Home", "Away", 1, None))
        self.assertEqual(self.apply(), 0)

    def test_missing_or_conflicting_evidence(self):
        for change in (
            "UPDATE public.match_results SET status='scheduled'",
            "UPDATE public.match_results SET event_id='100'",
            "UPDATE public.match_results SET home_team='Away',away_team='Home'",
            "UPDATE public.match_results SET home_score=NULL",
            "INSERT INTO public.match_results SELECT * FROM public.match_results",
            "UPDATE public.player_game_log SET player_id='3'",
            "UPDATE public.player_game_log SET player_name='Other'",
            "UPDATE public.player_game_log SET league='Other'",
            "UPDATE public.player_game_log SET minutes=0",
            "UPDATE public.player_game_log SET home_team='Home'",
            "UPDATE public.player_game_log SET shots=3",
            "UPDATE public.player_game_log SET source='fpl+espn'",
            "UPDATE public.fplci_player_match SET is_home=NULL WHERE player_id=2",
            "UPDATE public.fplci_player_match SET opponent='Other' WHERE player_id=2",
            "UPDATE public.fplci_player_match SET minutes=0",
            "UPDATE public.fplci_player_match SET minutes=121",
            "INSERT INTO public.fplci_player_match SELECT * FROM public.fplci_player_match WHERE player_id=1",
        ):
            with self.subTest(change=change):
                self.db.execute("SAVEPOINT mutation")
                self.db.execute(change)
                self.assertEqual(self.apply(), 0)
                self.db.execute("ROLLBACK TO mutation")
                self.db.execute("RELEASE mutation")
