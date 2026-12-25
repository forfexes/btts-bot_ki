"""Offline DB-API contract and synthetic SQL guard regressions."""
from datetime import date
import re
import sqlite3
import unittest
from unittest.mock import Mock
from netrattler_native_home_away_audit import audit_native_home_away, SQL


def synthetic_db():
    db = sqlite3.connect(":memory:")
    db.create_function("regexp", 2, lambda pattern, value: int(value is not None and re.search(pattern, str(value)) is not None))
    db.executescript("""
CREATE TABLE player_game_log (
 player_key TEXT,event_id TEXT,source TEXT,player_id TEXT,team TEXT,match_date TEXT,minutes INTEGER,
 shots INTEGER,sot INTEGER,fouls_committed INTEGER,fouls_won INTEGER,tackles INTEGER,
 yellow_cards INTEGER,red_cards INTEGER,goals INTEGER,assists INTEGER,saves INTEGER,
 home_team TEXT,away_team TEXT);
CREATE TABLE fplci_player_match (
 player_id INTEGER,match_date TEXT,source TEXT,match_id TEXT,team TEXT,opponent TEXT,is_home INTEGER,minutes INTEGER,
 shots INTEGER,shots_on INTEGER,fouls_committed INTEGER,fouls_drawn INTEGER,tackles INTEGER,yellow INTEGER,
 red INTEGER,goals INTEGER,assists INTEGER,saves INTEGER);
CREATE TABLE match_results (
 id INTEGER PRIMARY KEY,source TEXT,event_id TEXT,match_date TEXT,home_team TEXT,away_team TEXT,
 status TEXT,home_score INTEGER,away_score INTEGER);
INSERT INTO player_game_log VALUES ('p1','legacy','apif','17','Home','2026-10-01',90,2,1,0,0,3,0,0,0,0,NULL,NULL,NULL),
 ('p2','legacy','fpl+espn','18','Away','2026-10-01',90,2,1,0,0,3,0,0,0,0,NULL,NULL,NULL);
INSERT INTO fplci_player_match VALUES (17,'2026-10-01','apif','apif:123','Home','Away',NULL,90,2,1,0,0,3,0,0,0,0,NULL),
 (18,'2026-10-01','espn','espn-456','Away','Home',0,90,2,1,0,0,3,0,0,0,0,NULL);
INSERT INTO match_results VALUES (1,'apifootball','123','2026-10-01','Home','Away','FT',2,1),
 (2,'espn','456','2026-10-01','Home','Away','FT',2,1);
""")
    return db


def eligible(db):
    # Run the exact eligibility CTE on SQLite with the minimum dialect
    # conversion: regex, cast, substring and schema qualifiers. PostgreSQL
    # aggregate/sample syntax below the CTE is separately contract-tested.
    cte = SQL.split("), summary AS (", 1)[0] + ")"
    cte = cte.replace("public.", "").replace("a.player_id::text", "cast(a.player_id as text)")
    cte = cte.replace("substring(m.match_id from 6)", "substr(m.match_id,6)").replace("%s", "?")
    cte = re.sub(r"(\w+(?:\.\w+)?) ~ ('[^']+')", r"\1 REGEXP \2", cte)
    return db.execute(cte+" SELECT player_key,event_id,native_fixture_id FROM verified ORDER BY player_key", ("2026-12-10",)).fetchall()


class SQLTests(unittest.TestCase):
    def setUp(self):
        self.db = synthetic_db()
    def tearDown(self):
        self.db.close()
    def test_exact_native_rows(self):
        self.assertEqual(eligible(self.db), [('p1','legacy','123'),('p2','legacy','456')])
    def test_duplicate_native_even_if_wrong_team(self):
        self.db.execute("insert into fplci_player_match select player_id,match_date,source,'apif:124','Different',opponent,is_home,minutes,shots,shots_on,fouls_committed,fouls_drawn,tackles,yellow,red,goals,assists,saves from fplci_player_match where source='apif'")
        self.assertEqual(eligible(self.db), [('p2','legacy','456')])
    def test_no_name_aliases_or_missing_metrics(self):
        self.db.execute("update fplci_player_match set tackles=NULL where source='apif'")
        self.db.execute("update fplci_player_match set team='away' where source='espn'")
        self.assertEqual(eligible(self.db), [])
    def test_exact_opponent_and_espn_side_mandatory(self):
        self.db.execute("update fplci_player_match set opponent=NULL where source='apif'")
        self.db.execute("update fplci_player_match set is_home=NULL where source='espn'")
        self.assertEqual(eligible(self.db), [])
    def test_competing_result_ordered_fixture(self):
        self.db.execute("insert into match_results values (3,'apifootball','999','2026-10-01','Home','Away','NS',NULL,NULL)")
        self.assertEqual(eligible(self.db), [('p2','legacy','456')])
    def test_competing_native_event_even_wrong_teams(self):
        self.db.execute("insert into match_results values (3,'espn','456','2026-10-01','Wrong','Teams','FT',1,0)")
        self.assertEqual(eligible(self.db), [('p1','legacy','123')])
    def test_reject_unfinished_and_team_xor(self):
        self.db.execute("update match_results set status='NS' where source='apifootball'")
        self.db.execute("update match_results set home_team='Away' where source='espn'")
        self.assertEqual(eligible(self.db), [])
    def test_exact_source_and_cutoff(self):
        self.db.execute("update player_game_log set source='apif+history' where source='apif'")
        self.db.execute("update player_game_log set match_date='2026-12-10' where source='fpl+espn'")
        self.assertEqual(eligible(self.db), [])
    def test_positive_measurement_or_explicit_zero(self):
        self.db.execute("update player_game_log set minutes=0 where source='apif'")
        self.db.execute("update player_game_log set shots=NULL where source='fpl+espn'")
        self.assertEqual(eligible(self.db), [])


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.connection=Mock()
        self.cursor=self.connection.cursor.return_value
        self.cursor.fetchall.return_value=[('apif',2,1,1,1,1,[]),('fpl+espn',5,0,0,0,0,[])]
    def test_one_select_no_export(self):
        result=audit_native_home_away(self.connection)
        self.cursor.execute.assert_called_once_with(SQL,(date(2026,12,10),0))
        self.cursor.close.assert_called_once()
        self.assertEqual(result['apif']['verified_rows'],1)
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_not_called()
        self.assertIn("count(DISTINCT (player_key,event_id))",SQL)
        self.assertIn("LIMIT %s",SQL)
    def test_sample_limits_checked_before_connection(self):
        for bad in (True,-1,11,1.0,"1"):
            with self.assertRaises(ValueError):
                audit_native_home_away(self.connection,sample_per_source=bad)
        with self.assertRaises(ValueError):
            audit_native_home_away(self.connection,before=date(2026,12,11))
        self.connection.cursor.assert_not_called()
    def test_reject_duplicate_keys_or_fixture_results(self):
        self.cursor.fetchall.return_value=[('apif',2,2,1,1,1,[]),('fpl+espn',0,0,0,0,0,[])]
        with self.assertRaises(ValueError):
            audit_native_home_away(self.connection)
        self.cursor.fetchall.return_value=[('apif',2,2,2,1,2,[]),('fpl+espn',0,0,0,0,0,[])]
        with self.assertRaises(ValueError):
            audit_native_home_away(self.connection)
    def test_reject_excessive_samples(self):
        self.cursor.fetchall.return_value=[('apif',2,2,2,1,1,[{'x':'y'}]),('fpl+espn',0,0,0,0,0,[])]
        with self.assertRaises(ValueError):
            audit_native_home_away(self.connection)
    def test_no_retry_and_cursor_closed_on_error(self):
        self.cursor.execute.side_effect=RuntimeError("read unavailable")
        with self.assertRaises(RuntimeError):
            audit_native_home_away(self.connection)
        self.cursor.execute.assert_called_once()
        self.cursor.close.assert_called_once()
    def test_explicit_sample(self):
        self.cursor.fetchall.return_value=[('apif',2,1,1,1,1,'[{"player_key":"synthetic"}]'),('fpl+espn',0,0,0,0,0,[])]
        self.assertEqual(audit_native_home_away(self.connection,sample_per_source=1)['apif']['sample'], [{'player_key':'synthetic'}])


if __name__ == "__main__":
    unittest.main()
