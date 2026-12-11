"""ESPN stores Hapoel Beer Sheva as "Hapoel Be'er"; the tip must still find that result."""
import netrattler_pending_result_backfill as b
import netrattler_settlement_v16_final as s


def test_espn_short_forms_match_in_backfill_and_settlement():
    for variant in ("Hapoel Be'er", "Hapoel Be’er", "Hapoel Be'er Sheva"):
        assert b.team_match("Hapoel Beer Sheva", variant), variant
        assert s._strict_team_match("Hapoel Beer Sheva", variant), variant


def test_other_hapoel_clubs_and_reserve_sides_stay_separate():
    for other in ("Hapoel Tel Aviv", "Hapoel Petah Tikva", "Hapoel Be'er Sheva U19", "Beerschot"):
        assert not b.team_match("Hapoel Beer Sheva", other), other
        assert not s._strict_team_match("Hapoel Beer Sheva", other), other


def test_stored_espn_row_settles_the_tip():
    row = {"home_team": "Hapoel Be'er", "away_team": "Juventus", "home_score": 1, "away_score": 5,
           "match_date": "2026-12-10", "league": "", "source": "espn"}
    res = s.find_result({"match": "Hapoel Beer Sheva vs Juventus", "date": "2026-12-10",
                         "league": "UEFA - Europa League", "market": "btts"}, [row])
    assert res is not None and (res["home_score"], res["away_score"]) == (1, 5)
