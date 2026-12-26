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


def run_pattern(second=False, partial=False, stored_first=False, edit_sibling=None, tip_extra=None, edit_prior=None, result_sink=None):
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
        "goals":{"home":2 if second else 1,"away":1 if second else 0},
        "score":{"halftime":{"home":0,"away":0}}}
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
    tip.update(tip_extra or {})
    def response(rows):
        res=Mock(ok=True);res.json.return_value={"errors":[],"response":rows};return res
    with patch.dict("os.environ",{"API_FOOTBALL_KEYS":"synthetic","SETTLEMENT_APIF_ADJACENT_DAYS":"0"}), \
         patch.object(api.requests,"get",side_effect=[response([fx]),response(roster),response([])]) as get:
        results,people=api.collect([tip],s.match_parts,s.row_date,lambda a,b:a==b,lambda x:None)
    assert get.call_count==3
    if stored_first:
        prior={"source":"espn","_result_table":"match_results","event_id":"123456",
               "match_date":day,"home_team":home,"away_team":away,
               "home_score":2 if second else 1,"away_score":1 if second else 0,
               "home_score_ht":0,"away_score_ht":0}
        if edit_sibling:
            edit_sibling(results)
        if edit_prior:
            edit_prior(prior)
        results.insert(0,prior)
    if result_sink is not None:
        result_sink.extend(deepcopy(results))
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


def test_score_only_canonical_row_keeps_exact_independent_scorer_proof():
    row,state=run_pattern(stored_first=True)
    assert row["status"]=="loss"
    assert row["raw"]["result_source"]=="match_results"
    assert row["raw"]["result_fixture_id"]=="123456"
    assert row["match_result"]["raw"]["event_id"]=="123456"
    assert row["match_result"]["home_score_ht"]==row["match_result"]["away_score_ht"]==0
    assert row["raw"][RECEIPT]["independent_result"]["event_id"]==state["original"]["fixture_id"]
    row["match_result"]=json.dumps(row["match_result"])
    before=deepcopy(row)
    assert d.settlement_evidence(state,row)=={"verified":True,"legs":[{
        "fixture_id":state["original"]["fixture_id"],"quote_id":state["original"]["quote_id"],
        "source":"apifootball_settlement","status":"lost"}]}
    assert row==before


@pytest.mark.parametrize("edit",[
    lambda rows:rows[0].update(home_score_ht=1),
    lambda rows:rows[0].update(home_score=2),
    lambda rows:rows[0].update(home_team="Wrong"),
    lambda rows:rows[0].update(event_id="999"),
    lambda rows:rows[0][TRANSIENT][0].update(player_name="Wrong"),
    lambda rows:rows[0][TRANSIENT][0].update(goals=2),
    lambda rows:rows.append(deepcopy(rows[0])),
    lambda rows:rows.append(dict(rows[0],match_date="2099-01-01")),
    lambda rows:rows.append(dict(rows[0],event_id="999",_native_learning_result={
        **rows[0]["_native_learning_result"],"fixture_id":"999"})),
])
def test_independent_sibling_refuses_conflict_or_missing_proof(edit):
    row,state=run_pattern(stored_first=True,edit_sibling=edit)
    assert RECEIPT not in row["raw"]
    with pytest.raises(ValueError):d.settlement_evidence(state,row)


@pytest.mark.parametrize("mutation",[
    lambda row:row["raw"][RECEIPT]["independent_result"].update(event_id="999"),
    lambda row:row["raw"][RECEIPT]["independent_result"].update(match_date="2099-01-01"),
    lambda row:row["raw"][RECEIPT]["independent_result"].update(home_team="Wrong"),
    lambda row:row["raw"][RECEIPT]["independent_result"].update(home_score_ht=1),
    lambda row:row["raw"][RECEIPT].update(goals=1),
    lambda row:row["raw"][RECEIPT].update(player_id="999"),
    lambda row:row["tip_payload"].update(prop_line=1.5),
    lambda row:row["tip_payload"].update(telegram_msg_id=999),
    lambda row:row["tip_payload"].update(quote_id="not-original"),
])
def test_independent_scorer_receipt_still_requires_original_contract(mutation):
    row,state=run_pattern(stored_first=True)
    mutation(row)
    with pytest.raises(ValueError):d.settlement_evidence(state,row)


def test_independent_receipt_never_overrides_existing_native_tip_identity():
    ids=dict(fixture_provider="api-football",fixture_id="500",home_id="10",away_id="20",
             player_id="101",player_team_id="10",quote_id="synthetic-500")
    row,state=run_pattern(stored_first=True,tip_extra=ids)
    assert RECEIPT in row["raw"]
    assert d.settlement_evidence(state,row)["legs"][0]["fixture_id"]=="500"
    for k,v in (("fixture_id","501"),("home_id","20"),("player_id","999")):
        bad=deepcopy(row)
        bad["tip_payload"][k]=v
        with pytest.raises(ValueError):d.settlement_evidence(state,bad)
        failed,_=run_pattern(stored_first=True,tip_extra=dict(ids,**{k:v}))
        assert RECEIPT not in failed["raw"]


@pytest.mark.parametrize("edit",[
    lambda prior:prior.update(source="api-football"),
    lambda prior:prior.update(fixture_provider="api-football"),
    lambda prior:prior.update(native_fixture_id="999"),
    lambda prior:prior.update(_native_learning_result={"provider":"api-football","fixture_id":"999"}),
    lambda prior:prior.update(league="Different League"),
])
def test_canonical_apif_identity_or_known_competition_conflicts_block_receipt(edit):
    row,state=run_pattern(stored_first=True,edit_prior=edit)
    assert RECEIPT not in row["raw"]
    with pytest.raises(ValueError):d.settlement_evidence(state,row)
    good,state=run_pattern(stored_first=True)
    edit(good["match_result"]["raw"])
    with pytest.raises(ValueError):d.settlement_evidence(state,good)


def test_additive_receipt_preserves_entire_settlement_and_accepts_missing_apif_ht():
    def no_ht(rows):
        rows[0].update(home_score_ht=None,away_score_ht=None)
    args=dict(stored_first=True,edit_sibling=no_ht,tip_extra={"league":"League"})
    row,state=run_pattern(**args)
    assert RECEIPT in row["raw"]
    assert "home_score_ht" not in row["raw"][RECEIPT]["independent_result"]
    assert row["match_result"]["home_score_ht"]==0
    assert d.settlement_evidence(state,row)["verified"]
    with patch("netrattler_scorer_result_receipt.capture_independent",return_value=None):
        baseline,_=run_pattern(**args)
    actual=deepcopy(row)
    actual["raw"].pop(RECEIPT)
    # Each independent invocation generates only its own settlement clock.
    actual.pop("settled_at",None);baseline.pop("settled_at",None)
    assert json.dumps(actual,sort_keys=True)==json.dumps(baseline,sort_keys=True)
    assert TRANSIENT not in json.dumps(row)


def test_exact_native_athlete_and_aware_kickoff_required_at_capture_and_restore():
    for stored in (False,True):
        row,state=run_pattern(stored_first=stored)
        exact=state["original"]["kickoff"]
        equivalent=exact.replace("12:30:00+00:00","13:30:00+01:00")
        good,state=run_pattern(stored_first=stored,tip_extra={"kickoff":equivalent,"player_id":"101"})
        assert RECEIPT in good["raw"] and d.settlement_evidence(state,good)["verified"]
        for bad in ({"kickoff":exact.replace("12:30","12:31")},{"kickoff":exact[:19]},{"player_id":"999"}):
            failed,_=run_pattern(stored_first=stored,tip_extra=bad)
            assert RECEIPT not in failed["raw"]
            changed=deepcopy(good);changed["tip_payload"].update(bad)
            with pytest.raises(ValueError):d.settlement_evidence(state,changed)


def test_independent_competition_exact_when_known():
    good,state=run_pattern(stored_first=True,tip_extra={"league":"League"},edit_prior=lambda p:p.update(league="League"))
    assert RECEIPT in good["raw"] and d.settlement_evidence(state,good)["verified"]
    bad,state=run_pattern(stored_first=True,tip_extra={"league":"Other League"})
    assert RECEIPT not in bad["raw"]
    bad=deepcopy(good);bad["raw"][RECEIPT]["independent_result"]["competition"]["name"]="Other League"
    with pytest.raises(ValueError):d.settlement_evidence(state,bad)


def closed_fixture():
    results=[]
    row,state=run_pattern(stored_first=True,result_sink=results,tip_extra={"league":"League"})
    assert RECEIPT in row["raw"] and row["status"]=="loss"
    row["raw"].pop(RECEIPT)
    row["match_result"]=json.dumps(row["match_result"])
    row["raw"]["telegram_edit_attempts"]=2
    return row,state,results


def test_closed_scorer_recovery_same_run_exact_original_and_only_ephemeral():
    from netrattler_scorer_result_receipt import recover_closed_for_edit
    row,state,results=closed_fixture()
    before=deepcopy(row)
    with pytest.raises(ValueError):
        d.settlement_evidence(state,row)
    copy=recover_closed_for_edit(row,results,state)
    assert copy is not None and row==before
    assert {k:v for k,v in copy.items() if k!="raw"}=={k:v for k,v in row.items() if k!="raw"}
    assert {k:v for k,v in copy["raw"].items() if k!=RECEIPT}==row["raw"]
    assert TRANSIENT not in json.dumps(copy)
    assert d.settlement_evidence(state,copy)["legs"][0]["fixture_id"]==state["original"]["fixture_id"]
    assert d.settlement_evidence(state,copy)["legs"][0]["status"]=="lost"


@pytest.mark.parametrize("mutation",[
    lambda row,state,rs:rs.clear(),
    lambda row,state,rs:rs.append(deepcopy(rs[-1])),
    lambda row,state,rs:rs[-1].update(match_date="2099-01-01"),
    lambda row,state,rs:rs[-1].update(event_id="999"),
    lambda row,state,rs:rs[-1].update(home_score=2),
    lambda row,state,rs:rs[-1].update(home_score_ht=1),
    lambda row,state,rs:rs[-1][TRANSIENT][0].update(goals=1),
    lambda row,state,rs:rs[-1][TRANSIENT][0].update(player_id="999"),
    lambda row,state,rs:rs[-1][TRANSIENT][0].update(minutes=0),
    lambda row,state,rs:rs[-1][TRANSIENT][0].update(_competition={"name":"Other"}),
    lambda row,state,rs:row["raw"].update({RECEIPT:None}),
    lambda row,state,rs:row["raw"].update({RECEIPT:{"invalid":True}}),
    lambda row,state,rs:row["raw"].update(result_fixture_id="999"),
    lambda row,state,rs:row["raw"].update(result_source="wrong"),
    lambda row,state,rs:row["raw"].update(strict_match=False),
    lambda row,state,rs:row["raw"].update(telegram_edit_ok=True),
    lambda row,state,rs:row.update(result_home=2),
    lambda row,state,rs:row.update(result_away=None),
    lambda row,state,rs:row.update(ht_home=1),
    lambda row,state,rs:row.update(ht_away=None),
    lambda row,state,rs:row.update(leg_count=2),
    lambda row,state,rs:row.update(status="win"),
    lambda row,state,rs:row["tip_payload"].update(player_id="999"),
    lambda row,state,rs:row["tip_payload"].update(quote_id="wrong"),
    lambda row,state,rs:row["tip_payload"].update(telegram_msg_id=999),
    lambda row,state,rs:state["original"].update(fixture_id="999"),
    lambda row,state,rs:state["original"].update(quote_id=""),
    lambda row,state,rs:state["original"].update(kickoff="2026-01-01T12:30:00+00:00"),
    lambda row,state,rs:state.update(family="props"),
])
def test_closed_scorer_recovery_rejects_original_and_result_conflicts(mutation):
    from netrattler_scorer_result_receipt import recover_closed_for_edit
    row,state,results=closed_fixture()
    mutation(row,state,results)
    before=deepcopy(row)
    assert recover_closed_for_edit(row,results,state) is None
    assert row==before


def test_closed_scorer_recovery_uses_existing_ledger_only_and_never_writes_proof():
    row,state,results=closed_fixture()
    old=deepcopy(row)
    ledger_row={"entries":[[None,{"state":state}]],"card_id":"candidate-test","result":{}}
    ledger=Mock(url="fake",headers={})
    log=Mock()
    with patch.object(d,"candidate_state",return_value=ledger_row) as lookup, \
         patch.object(d,"restore_record",return_value=state["original"]), \
         patch("netrattler_candidate_production.edit",return_value=True) as edit, \
         patch.object(d,"Ledger",return_value=ledger), \
         patch.object(d.requests,"patch",return_value=Mock(ok=True)) as save:
        assert d.try_edit_settlement(None,"token","-1001",200,row,log=log,scorer_results=results)
        assert lookup.call_count==edit.call_count==save.call_count==1
        assert edit.call_args.args[-1]["legs"][0]["fixture_id"]==state["original"]["fixture_id"]
        assert log.call_args_list[0].args[0].startswith("CANDIDATE_SCORER_RECOVERY_PROOF_VERIFIED")
        assert row==old and RECEIPT not in row["raw"]
        lookup.reset_mock();edit.reset_mock();save.reset_mock()
        assert not d.try_edit_settlement(None,"token","-1001",200,row,log=log,scorer_results=[])
        assert lookup.call_count==1 and not edit.called and not save.called and row==old


def test_closed_scorer_retry_routes_only_existing_eligible_budget(monkeypatch):
    row,_,results=closed_fixture()
    row["tip_payload"]["message_text"]="Original"
    row["raw"]["telegram_edit_attempts"]=0
    def item(name,**raw):
        result=deepcopy(row)
        result["settlement_id"]=name
        result["raw"].update(raw)
        return result
    rows=[item("excluded"),item("done",telegram_edit_ok=True),
          item("max-attempts",telegram_edit_attempts=4),
          item("permanent-error",telegram_edit_error="message to edit not found"),
          item("scorer"),item("other"),item("over-budget")]
    rows[-2]["market_group"]="btts"
    monkeypatch.setenv("SETTLEMENT_TG_REPLAY_MAX","2")
    monkeypatch.setenv("SETTLEMENT_TG_REPLAY_DAYS","3")
    monkeypatch.setenv("SETTLEMENT_TG_BACKLOG_REPLAY_DAYS","0")
    with patch.object(s,"edit_original_tip",return_value=True) as edit, \
         patch.object(s,"_save_tip_edit_receipt") as save:
        assert s.retry_unedited_originals(rows,[rows[0]],scorer_results=results)==(2,2)
        assert [call.args[0]["settlement_id"] for call in edit.call_args_list]==["scorer","other"]
        assert edit.call_args_list[0].kwargs=={"scorer_results":results}
        assert edit.call_args_list[1].kwargs=={} and save.call_count==2
