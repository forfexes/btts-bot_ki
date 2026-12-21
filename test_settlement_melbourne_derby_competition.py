import netrattler_settlement_v16_final as settlement

def test_same_day_melbourne_derbies_do_not_cross_settle():
    tip = dict(date="2026-12-19", match="Melbourne City vs Melbourne Victory",
               league="Australia - A League", market="btts", tip="YES")
    a = dict(match_date="2026-12-19", home_team="Melbourne City",
             away_team="Melbourne Victory", home_score=0, away_score=0,
             source="espn", event_id="401892119")
    b = dict(a, away_score=1, away_team="Melbourne Victory ", event_id="401913220")
    result = settlement._find_result_strict(tip, [a,b])
    assert (result["home_score"], result["away_score"]) == (0,0)
    assert settlement.settle_score_market(tip,result)[0] == "loss"
    for candidate in (dict(tip, league=""), dict(tip, league="Australia - A League Women")):
        assert not settlement._wrong_competition_for_confirmed_melbourne_men(
            candidate,b,"Melbourne City","Melbourne Victory","2026-12-19")
    assert settlement._find_result_strict(tip, [b]) is None
    assert settlement._find_result_strict(tip, [a,dict(b,event_id="unknown")]) is None
    assert settlement._find_result_strict(tip, [a,dict(b,source="other")]) is None
    assert settlement._find_result_strict(dict(tip,league=""), [a,b]) is None
