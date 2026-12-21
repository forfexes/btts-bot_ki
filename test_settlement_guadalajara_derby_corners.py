import netrattler_settlement_v16_final as m

def test_guadalajara_mens_exact_cross_midnight_corner_result():
    tip = dict(date="2026-10-20", time="02:07", match="Guadalajara vs Necaxa",
               league="Liga MX", market="corners", tip="Over 7.5 Ecken", group_key="corners")
    men = dict(match_date="2026-10-20", home_team="Guadalajara", away_team="Necaxa",
               source="espn", event_id="401876934", league="torneo-apertura",
               status="finished", home_score=1, away_score=0)
    women = dict(men, event_id="401924374", home_score=7)
    youth = dict(men, event_id="1592888", league="Liga MX U21", home_team="Guadalajara Chivas U21",
                 away_team="Necaxa U21", home_score=0)
    corners = dict(match_date="2026-10-21", home_team="Guadalajara", away_team="Necaxa",
                   fixture_id=9401876934, league_id=262, home_corners=9, away_corners=5,
                   home_goals=1, away_goals=0, _result_table="netrattler_api_corner_history")
    corners2 = dict(corners, home_team="Guadalajara Chivas", fixture_id=1551004)
    results = [men, women, youth, corners, corners2]
    result = m.settle_tip(tip, results, [])
    assert result["status"] == "win" and "14" in result["reason"]
    # Gender/age classification, exact provider IDs, measured corners and
    # residual source conflicts remain mandatory.
    for league in ("", "Liga MX Femenil", "Liga MX U21"):
        assert m._verified_guadalajara_mens_corners(dict(tip, league=league), results) is None
    for bad in (dict(women,event_id="unknown"), dict(corners,fixture_id=10),
                dict(corners,home_corners=None), dict(corners,home_corners=8)):
        revised = [men, women, youth, bad] + ([corners2] if bad.get("fixture_id") in (9401876934,1551004) else [])
        assert m._verified_guadalajara_mens_corners(tip,revised) is None
    for bad_men in (dict(men, event_id="unverified"), dict(men, status="live"), dict(men, source="other"), dict(men, home_team="Necaxa", away_team="Guadalajara"), dict(men, home_score=2)):
        assert m._verified_guadalajara_mens_corners(tip,[bad_men,women,youth,corners,corners2]) is None
    assert m._verified_guadalajara_mens_corners(dict(tip, group_key=""), results) is None
