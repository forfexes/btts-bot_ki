"""ESPN names women's leagues '...-womens-...': it must count as a women's fixture."""
import netrattler_settlement_v16_final as s

ROW = {"source": "espn", "match_date": "2026-10-18", "home_team": "Charlton Athletic",
       "away_team": "Manchester United", "home_score": 1, "away_score": 3,
       "league": "2026-27-english-womens-super-league"}
TIP = {"match": "Charlton Athletic vs Manchester United", "date": "2026-10-18", "market": "over25"}


def test_womens_tip_uses_the_womens_result():
    res = s.find_result({**TIP, "league": "England - Women Super League"}, [ROW])
    assert (res["home_score"], res["away_score"]) == (1, 3)


def test_mens_tip_never_uses_the_womens_result():
    assert s.find_result({**TIP, "league": "England - FA Cup"}, [ROW]) is None
