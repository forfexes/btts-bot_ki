"""Offline exact original Goal-card proof, no Telegram or provider requests."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch
import json
import pytest
import netrattler_apif_settlement as api
import netrattler_settlement_v16_final as s
import netrattler_candidate_dispatch as d
from netrattler_scorer_result_receipt import RECEIPT,TRANSIENT


def run_pattern(second=False, partial=False):
    day=(datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
    fid=501 if second else 500
    hid,aid=(30,40) if second else (10,20)
    player_id=121 if second else 101
    home,away=("Gamma","Delta") if second else ("Alpha","Beta")
    name="Player B" if second else "Player A"
    msg=201 if second else 200
    kickoff=day+"T12:30:00+00:00"
    fx={"fixture":{"id":fid,"date":kickoff,"status":{"short":"FT"}},
        "league":{"id":39,"name":"League"},
        "teams":{"home":{"id":hid,"name":home},"away":{"id":aid,"name":away}},
        "goals":{"home":2 if second else 1,"away":1 if second else 0}}
    roster=[]
    for side,tid in enumerate((hid,aid)):
        people=[]
        for i in range(11):
            pid=player_id if side==0 and i==0 else 1000+side*20+i
            people.append({"player":{"id":pid,"name":name if pid==player_id else f"Other {pid}"},
                           "statistics":[{"games":{"minutes":90},"goals":{"total":0}}]})
        roster.append({"team":{"id":tid},"players":people})
    if partial:
        roster=roster[:1]
    tip={"_table":"tips","tip_id":f"synthetic-{fid}","date":day,"market":"scorer",
         "match":home+" vs "+away,"player_name":name,"player_team":home,
         "prop_market":"score","prop_line":0.5,"prop_side":"over","odds":3.25 if second else 6.0,
         "status":"pending","telegram_chat_id":"-1001","telegram_msg_id":msg}
    def response(rows):
        res=Mock(ok=True);res.json.return_value={"errors":[],"response":rows};return res
    with patch.dict("os.environ",{"API_FOOTBALL_KEYS":"synthetic","SETTLEMENT_APIF_ADJACENT_DAYS":"0"}), \
         patch.object(api.requests,"get",side_effect=[response([fx]),response(roster),response([])]) as get:
        results,people=api.collect([tip],s.match_parts,s.row_date,lambda a,b:a==b,lambda x:None)
    assert get.call_count==3
    row=s.settle_tip(tip,results,people)
    original={"match":tip["match"],"market":"GOAL SCORER","selection":"SPIELER TRIFFT",
              "player_name":name,"player_team":home,"player_id":str(player_id),"player_team_id":str(hid),
              "fixture_provider":"api-football","fixture_id":str(fid),"home_id":str(hid),"away_id":str(aid),
              "kickoff":kickoff,"quote_id":f"synthetic-{fid}","quote_observed_at":day+"T10:00:00+00:00",
              "odds":tip["odds"]}
    state={"family":"goal","original":original,"chat_id":"-1001","message_id":msg,
           "telegram_issue_receipt":{"source":"telegram.sendPhoto","chat_id":"-1001","message_id":msg}}
    return row,state


@pytest.mark.parametrize("second",[False,True])
def test_actual_collector_settlement_and_candidate_projection(second):
    row,state=run_pattern(second)
    assert row["status"]=="loss"
    assert row["raw"][RECEIPT]["goals"]==0
    assert TRANSIENT not in row["match_result"]["raw"]
    assert row["tip_payload"].get("fixture_id") is None
    row["match_result"]=json.dumps(row["match_result"])   # persisted DB text form
    evidence=d.settlement_evidence(state,row)
    assert evidence["legs"]==[{"fixture_id":state["original"]["fixture_id"],
         "quote_id":state["original"]["quote_id"],"source":"apifootball_settlement","status":"lost"}]


def test_partial_squad_does_not_authorize_card_even_if_old_grade_exists():
    row,state=run_pattern(partial=True)
    assert row["status"]=="loss" and RECEIPT not in row["raw"]
    with pytest.raises(ValueError):d.settlement_evidence(state,row)


@pytest.mark.parametrize("mutation",[
    lambda row,state:row["raw"].pop(RECEIPT),
    lambda row,state:row["raw"][RECEIPT].update(player_id="321"),
    lambda row,state:row["raw"][RECEIPT].update(player_team_id="999"),
    lambda row,state:row["raw"][RECEIPT].update(goals=1),
    lambda row,state:row["raw"][RECEIPT].update(minutes=0),
    lambda row,state:row["match_result"]["raw"]["_native_learning_result"].update(home_id="999"),
    lambda row,state:row["match_result"]["raw"]["_native_learning_result"].update(status="NS"),
    lambda row,state:row["match_result"]["raw"]["_native_learning_result"].update(kickoff="2026-01-01T12:30:00+00:00"),
    lambda row,state:row["tip_payload"].update(telegram_msg_id=900),
    lambda row,state:row["tip_payload"].update(prop_line=1.5),
    lambda row,state:row["tip_payload"].update(date="2026-01-01"),
    lambda row,state:row["tip_payload"].update(player_name="Wrong"),
    lambda row,state:row["tip_payload"].update(prop_market="assist"),
    lambda row,state:row["tip_payload"].update(odds=9.0),
    lambda row,state:state["telegram_issue_receipt"].update(message_id=900),
])
def test_no_missing_or_conflicting_proof_fallback(mutation):
    row,state=run_pattern()
    mutation(row,state)
    with pytest.raises(ValueError):d.settlement_evidence(state,row)
