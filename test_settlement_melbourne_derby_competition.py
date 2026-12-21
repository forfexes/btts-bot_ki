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


def test_live_enrichment_copies_cannot_cross_settle():
    tip = dict(date="2026-12-19", match="Melbourne City vs Melbourne Victory",
               league="Australia - A League", market="btts", tip="YES")
    day = tip["date"]
    men = dict(match_date=day, home_team="Melbourne City", away_team="Melbourne Victory",
               home_score=0, away_score=0, ht_home=0, ht_away=0,
               source="apifootball", event_id="1593723", league="A-League", status="finished")
    women = dict(match_date=day, home_team="Melbourne City FC", away_team="Melbourne Victory",
                 home_score=0, away_score=1)
    copies = [
        dict(women, _result_table="ESPN", raw={"id": "401913220"}),
        dict(women, source="FotMob", _result_table="FotMob", raw={"id": 1000020346}),
        dict(women, source="SofaScoreDetail", _result_table="SofaScoreDetail",
             raw={"tournament": {"name": "A-League, Women"}, "status": {"type": "finished"}}),
    ]
    for copy in copies:
        assert settlement.find_result(tip, [copy]) is None
        assert settlement.find_result(dict(tip, league=""), [men, copy]) is None
    result = settlement.find_result(tip, [men] + copies)
    assert (result["home_score"], result["away_score"]) == (0, 0)
    assert settlement.settle_tip(tip, [men] + copies, [])["status"] == "loss"
    unknown = dict(women, source="FotMob", _result_table="FotMob", raw={"id": 9999})
    assert settlement.find_result(tip, [men, *copies, unknown]) is None
    assert settlement.find_result(tip, [men, dict(copies[1], match_date="2026-12-20")])
    assert settlement.find_result(tip, [men, dict(copies[2], raw={"status": {"type": "finished"}})]) is None
