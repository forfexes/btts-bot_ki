import os
os.environ.setdefault("SUPABASE_URL", "http://x"); os.environ.setdefault("SUPABASE_KEY", "x")
import netrattler_settlement_v16_final as s

ROW = {"match_date": "2026-11-01", "home_team": "Arsenal", "away_team": "Leeds United", "home_goals": 2,
       "away_goals": 1, "home_corners": 7, "away_corners": 3, "_result_table": "netrattler_api_corner_history"}

def test_table_registered():
    assert "netrattler_api_corner_history" in s.RESULT_TABLES

def test_corner_row_is_result_with_corners():
    assert s.score_row(ROW) == ("Arsenal", "Leeds United", 2, 1)
    assert s._has_corners(ROW)

def test_corner_tip_prefers_row_with_corners():
    plain = {"match_date": "2026-11-01", "home_team": "Arsenal", "away_team": "Leeds United",
             "home_score": 2, "away_score": 1, "_result_table": "match_results"}
    tip = {"home_team": "Arsenal", "away_team": "Leeds United", "match_date": "2026-11-01", "market": "corners", "group": "corners"}
    res = s.find_result(tip, [plain, ROW])
    assert res is not None and s._has_corners(res)

def test_other_teams_not_matched():
    tip = {"home_team": "Chelsea", "away_team": "Fulham", "match_date": "2026-11-01", "market": "corners", "group": "corners"}
    assert s.find_result(tip, [ROW]) is None
