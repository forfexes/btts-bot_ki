import netrattler_pending_result_backfill as m


def test_youth_league_adds_suffixed_pair():
    assert m.category_variant("England - Premier League 2 U21", "Arsenal", "Newcastle United") == (
        "Arsenal U21", "Newcastle United U21")
    assert m.category_variant("Argentina - Primera Division Women", "Union de Santa Fe", "Racing Club") == (
        "Union de Santa Fe W", "Racing Club W")


def test_no_variant_without_category_or_when_named():
    assert m.category_variant("England - Premier League", "Arsenal", "Leeds United") is None
    assert m.category_variant("Germany - Bundesliga U19 Cup", "Bayern Munich U19", "Hoffenheim U19") is None


def test_youth_result_is_selected_for_youth_tip():
    by_day = m.plan([{"match": "Arsenal vs Newcastle United", "date": "2026-12-13",
                      "league": "England - Premier League 2 U21", "market": "1x2"}])
    rows = [{"home_team": "Arsenal U21", "away_team": "Newcastle United U21", "event_id": "1",
             "home_score": 2, "away_score": 0}]
    assert [r["event_id"] for r, _ in m.select_rows(rows, by_day["2026-12-13"])] == ["1"]
