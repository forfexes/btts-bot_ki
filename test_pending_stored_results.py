"""Results already stored by our collectors must settle pending tips without provider quota."""
import netrattler_pending_result_backfill as b


def test_sportapiai_row_matches_pending_fixture_exactly():
    rows = b.parse_stored("sapiai_match", [{"fixture_id": 7, "home_team": "Hereford", "away_team": "Buxton",
                                            "home_score": 0, "away_score": 1}], "2026-12-08")
    (row, _), = b.select_rows(rows, [("Hereford", "Buxton", False)])
    assert (row["home_score"], row["away_score"], row["source"], row["event_id"]) == (0, 1, "sportapiai", "7")
    assert row["ht_home"] is None  # no half-time score is ever invented
    assert b.select_rows(rows, [("Hereford United U21", "Buxton", False)]) == []


def test_fdio_row_keeps_measured_half_time_and_skips_unscored():
    rows = b.parse_stored("fdio_match_stats", [
        {"match_id": "a", "home_team": "A Town", "away_team": "B City", "home_goals": 2, "away_goals": 0,
         "ht_home": 1, "ht_away": 0},
        {"match_id": "b", "home_team": "C", "away_team": "D", "home_goals": None, "away_goals": None},
    ], "2026-12-08")
    assert [(r["event_id"], r["ht_home"], r["ht_away"]) for r in rows] == [("a", 1, 0)]


def test_failed_read_yields_nothing():
    assert b.parse_stored("sapiai_match", {"message": "error"}, "2026-12-08") == []
