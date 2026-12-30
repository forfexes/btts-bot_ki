"""Offline exact original Goal-card proof, no Telegram or provider requests."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch
import json
import os
import unittest
import pytest
import netrattler_apif_settlement as api
import netrattler_apif_result_transport as transport
import netrattler_settlement_v16_final as s
import netrattler_candidate_dispatch as d
from netrattler_scorer_result_receipt import RECEIPT,TRANSIENT


def run_pattern(second=False, partial=False, stored_first=False, edit_sibling=None, tip_extra=None, edit_prior=None, result_sink=None, goal_count=0, name_override=None, roster_name=None):
    day=(datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
    fid=501 if second else 500
    hid,aid=(30,40) if second else (10,20)
    player_id=121 if second else 101
    home,away=("Gamma","Delta") if second else ("Alpha","Beta")
    name=name_override or ("Player B" if second else "Player A")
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
            people.append({"player":{"id":pid,"name":(roster_name or name) if pid==player_id else f"Other {pid}"},
                           "statistics":[{"games":{"minutes":90},"goals":{"total":goal_count if pid==player_id else 0}}]})
        roster.append({"team":{"id":tid},"players":people})
    if partial:
        roster=roster[:1]
    tip={"_table":"tips","tip_id":f"synthetic-{fid}","date":day,"market":"scorer",
         "match":home+" vs "+away,"player_name":name,"player_team":home,
         "prop_market":"score","prop_line":0.5,"prop_side":"over","odds":3.25 if second else 6.0,
         "status":"pending","telegram_chat_id":"-1001","telegram_msg_id":msg}
    tip.update(tip_extra or {})
    def response(rows, remaining, *, status=False):
        res=Mock(ok=True,status_code=200,headers={
            'x-ratelimit-requests-limit':'75000','x-ratelimit-requests-remaining':str(remaining),
            'x-ratelimit-limit':'450','x-ratelimit-remaining':str(449-(70000-remaining))})
        res.json.return_value=({'get':'status','errors':[],'response':{
            'requests':{'current':75000-remaining,'limit_day':75000},
            'subscription':{'active':True}}} if status else {'errors':[],'response':rows})
        return res
    with patch.dict("os.environ",{"API_FOOTBALL_KEYS":"synthetic","SETTLEMENT_APIF_ADJACENT_DAYS":"0","SETTLEMENT_APIF_MAX_CALLS":"150"}), \
         patch.object(transport.requests,"get",side_effect=[response([],70000,status=True),response([fx],69999),response(roster,69998),response([],69997)]) as get:
        results,people=api.collect([tip],s.match_parts,s.row_date,lambda a,b:a==b,lambda x:None)
    assert get.call_count==4
    assert [c.args[0].rsplit('/',1)[-1] for c in get.call_args_list]==['status','fixtures','players','statistics']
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



def closed_short_fixture():
    """Same native issued original, later full verified squad emits initial/surname."""
    rs=[]
    row,state=run_pattern(stored_first=True,result_sink=rs,tip_extra={"league":"League"},
                          name_override="Norman Bassette")
    assert RECEIPT in row["raw"] and row["status"]=="loss"
    row["raw"].pop(RECEIPT)
    row["match_result"]=json.dumps(row["match_result"])
    row["raw"]["telegram_edit_attempts"]=2
    # Exercise the actual collector/parser again offline, not a fabricated measurement.
    observed=[]
    run_pattern(stored_first=True,result_sink=observed,tip_extra={"league":"League"},
                name_override="Norman Bassette",roster_name="N. Bassette")
    rs[-1][TRANSIENT]=observed[-1][TRANSIENT]
    assert len(rs[-1][TRANSIENT])==22
    assert rs[-1][TRANSIENT][0]["player_name"]=="N. Bassette"
    return row,state,rs


def test_closed_short_name_recovers_by_exact_native_id_only():
    from netrattler_scorer_result_receipt import recover_closed_for_edit,capture_independent
    row,state,rs=closed_short_fixture()
    before=deepcopy((row,state,rs))
    candidate=recover_closed_for_edit(row,rs,state)
    assert candidate is not None and (row,state,rs)==before
    proof=candidate["raw"][RECEIPT]
    assert proof["player_name"]=="N. Bassette" and proof["original_player_name"]=="Norman Bassette"
    assert state["original"]["player_name"]=="Norman Bassette"
    assert d.settlement_evidence(state,candidate)["legs"][0]["status"]=="lost"
    bound={**row["tip_payload"],**{k:state["original"][k] for k in
           ("fixture_provider","fixture_id","home_id","away_id","player_id","player_team_id","kickoff")}}
    assert capture_independent(bound,json.loads(row["match_result"]),rs,"loss") is None


@pytest.mark.parametrize("mutation",[
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_name="X. Bassette"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_name="N. Bassett"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_name="N Bassette"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_id="199"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_team_id="20"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(player_team="Beta"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(source="unknown"),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(fixture={**rs[-1][TRANSIENT][0]["fixture"],"fixture_id":"501"}),
    lambda r,t,rs:rs[-1][TRANSIENT].append(deepcopy(rs[-1][TRANSIENT][0])),
    lambda r,t,rs:rs[-1][TRANSIENT][1].update(player_name="Norman Bassette"),
    lambda r,t,rs:t["original"].pop("player_id"),
    lambda r,t,rs:t["original"].pop("player_team_id"),
    lambda r,t,rs:t.pop("telegram_issue_receipt"),
    lambda r,t,rs:t["telegram_issue_receipt"].update(message_id=999),
    lambda r,t,rs:r["tip_payload"].update(player_id="999"),
    lambda r,t,rs:r["tip_payload"].update(odds=7),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(minutes=0),
    lambda r,t,rs:rs[-1][TRANSIENT][0].update(goals=1),
    lambda r,t,rs:rs[-1].update(home_score=9),
    lambda r,t,rs:t["original"].update(kickoff="2026-01-01T00:00:00+00:00"),
    lambda r,t,rs:t["original"].update(fixture_provider="espn"),
    lambda r,t,rs:rs[-1]["_native_learning_result"].pop("home_id"),
    lambda r,t,rs:t["original"].update(player_name="John Bassette"),
])
def test_closed_short_name_rejects_incomplete_or_conflicting_proof(mutation):
    from netrattler_scorer_result_receipt import recover_closed_for_edit
    row,state,rs=closed_short_fixture()
    mutation(row,state,rs)
    before=deepcopy((row,state,rs))
    assert recover_closed_for_edit(row,rs,state) is None
    assert (row,state,rs)==before


@pytest.mark.parametrize("patcher",[
    lambda p:p.pop("original_player_name"),
    lambda p:p.update(original_player_name="John Bassette"),
    lambda p:p.update(player_name="X. Bassette"),
    lambda p:p.update(player_team_id="20"),
    lambda p:p.update(minutes=0),
])
def test_closed_short_name_dispatch_refuses_tampered_proof(patcher):
    from netrattler_scorer_result_receipt import recover_closed_for_edit
    row,state,rs=closed_short_fixture()
    candidate=recover_closed_for_edit(row,rs,state)
    assert candidate is not None
    patcher(candidate["raw"][RECEIPT])
    with pytest.raises(ValueError):d.settlement_evidence(state,candidate)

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


def evidence_deferral_example():
    row = {
        "status": "loss", "market_group": "props",
        "settlement_id": "offline-id", "tip_id": "offline-id",
        "tip_date": s.TODAY.isoformat(), "settled_at": s.NOW.isoformat(),
        "telegram_chat_id": "qa-chat", "telegram_msg_id": 123,
        "tip_payload": {"telegram_chat_id": "qa-chat", "telegram_msg_id": 123,
                        "message_text": "Original QA", "fixture_id": "f1", "quote_id": "q1"},
        "raw": {"strict_match": True, "result_fixture_id": "f1"},
    }
    state = {"family": "props", "original": {"fixture_id": "f1", "quote_id": "q1"}}
    ledger_row = {"entries": [[None, {"state": state}]], "card_id": "offline-card", "result": {}}
    return row, ledger_row


class CandidateEvidenceDeferral(unittest.TestCase):
    def setUp(self):
        self.row, self.ledger_row = evidence_deferral_example()
        self.enterContext(patch.dict(os.environ, {"SETTLEMENT_TG_REPLAY_DAYS": "3",
                            "SETTLEMENT_TG_BACKLOG_REPLAY_DAYS": "0", "SETTLEMENT_TG_REPLAY_MAX": "1"}))
        self.lookup = self.enterContext(patch.object(d, "candidate_state", return_value=self.ledger_row))
        self.restore = self.enterContext(patch.object(d, "restore_record", return_value={}))
        self.edit = self.enterContext(patch("netrattler_candidate_production.edit", return_value=True))
        self.enterContext(patch.object(d, "Ledger", return_value=Mock(url="offline", headers={})))
        self.ledger_save = self.enterContext(patch.object(d.requests, "patch", return_value=Mock(ok=True)))
        self.save = self.enterContext(patch.object(s, "sb_patch", return_value=True))
        self.enterContext(patch.object(s, "telegram_edit", side_effect=AssertionError("legacy fallback must not occur")))
        self.enterContext(patch.object(s, "telegram_send", side_effect=AssertionError("new post forbidden")))

    def replay(self):
        return s.retry_unedited_originals([self.row], [])

    def test_four_deferrals_do_not_exhaust_transport_budget_then_exact_proof_edits_once(self):
        for n in range(1, 5):
            self.assertEqual(self.replay(), (0, 1))
            self.assertFalse(self.row["raw"]["telegram_edit_ok"])
        self.assertFalse(self.edit.called or self.restore.called or self.ledger_save.called)
        self.row["raw"]["result_source"] = "verified-fixture-source"
        self.assertEqual(self.replay(), (1, 1))
        self.assertEqual(self.row["raw"]["telegram_evidence_deferrals"], 4)
        self.assertEqual(self.row["raw"]["telegram_edit_attempts"], 1)
        self.assertTrue(self.row["raw"]["telegram_image_result_verified"])
        self.assertEqual(self.edit.call_count, 1)
        self.assertEqual(self.ledger_save.call_count, 1)
        self.assertEqual(self.replay(), (0, 0))
        self.assertEqual(self.edit.call_count, 1)

    def test_four_actual_scorer_recovery_deferrals_then_current_native_result(self):
        # Use the existing native fixture/roster collector and the exact
        # current-run recovery contract, not a mocked evidence predicate.
        row, state, results = closed_fixture()
        row["raw"]["telegram_edit_attempts"] = 0
        row["tip_payload"]["message_text"] = "Original Goal Hunter"
        self.lookup.return_value = {
            "entries": [[None, {"state": state}]], "card_id": "offline-scorer", "result": {}
        }
        for _ in range(4):
            self.assertEqual(s.retry_unedited_originals([row], [], scorer_results=[]), (0, 1))
        self.assertFalse(self.edit.called or self.restore.called or self.ledger_save.called)
        self.assertEqual(s.retry_unedited_originals([row], [], scorer_results=results), (1, 1))
        self.assertEqual(row["raw"]["telegram_evidence_deferrals"], 4)
        self.assertEqual(row["raw"]["telegram_edit_attempts"], 1)
        self.assertEqual(self.edit.call_count, 1)
        self.assertEqual(self.edit.call_args.args[-1]["legs"][0]["status"], "lost")
        self.assertEqual(self.edit.call_args.args[-1]["legs"][0]["fixture_id"], state["original"]["fixture_id"])
        self.assertNotIn(RECEIPT, row["raw"])

    def test_four_real_transport_failures_still_block(self):
        self.row["raw"]["result_source"] = "verified-fixture-source"
        self.edit.return_value = False
        for n in range(1, 5):
            self.assertEqual(self.replay(), (0, 1))
            self.assertEqual(self.row["raw"]["telegram_edit_attempts"], n)
        self.edit.return_value = True
        self.assertEqual(self.replay(), (0, 0))
        self.assertEqual(self.edit.call_count, 4)
        self.assertNotIn("telegram_evidence_deferrals", self.row["raw"])

    def test_lookup_and_restore_errors_are_not_evidence_deferral(self):
        self.lookup.side_effect = ValueError("lookup error")
        self.assertEqual(self.replay(), (0, 1))
        self.lookup.side_effect = None
        self.row["raw"]["result_source"] = "verified-fixture-source"
        self.restore.side_effect = ValueError("restore error")
        self.assertEqual(self.replay(), (0, 1))
        self.assertEqual(self.row["raw"]["telegram_edit_attempts"], 2)
        self.assertNotIn("telegram_evidence_deferrals", self.row["raw"])

    def test_legacy_dispatch_failure_remains_boolean_and_lookup_failure_false(self):
        self.assertIs(d.try_edit_settlement(None, "qa", "qa-chat", 123, self.row), False)
        self.assertFalse(self.edit.called)
        self.lookup.side_effect = ValueError("lookup error")
        self.assertIs(s.edit_original_tip(self.row), False)
        self.assertFalse(self.edit.called)

    def test_old_retry_cap_and_permanent_error_are_not_reopened(self):
        self.row["raw"].update(telegram_edit_attempts=4, telegram_edit_error="candidate original image update deferred")
        self.assertEqual(self.replay(), (0, 0))
        self.row["raw"].update(telegram_edit_attempts=1, telegram_edit_error="400 message to edit not found")
        self.assertEqual(self.replay(), (0, 0))
        self.assertFalse(self.lookup.called)

    def test_deferral_still_consumes_slot_and_respects_window(self):
        other = deepcopy(self.row)
        other["settlement_id"] = "second"
        self.assertEqual(s.retry_unedited_originals([self.row, other], []), (0, 1))
        self.assertEqual(self.lookup.call_count, 1)
        self.row["tip_date"] = (s.TODAY - timedelta(days=4)).isoformat()
        self.assertEqual(self.replay(), (0, 0))

    def test_deferral_keeps_previous_transport_error_and_persists(self):
        self.row["raw"].update(telegram_edit_attempts=1, telegram_edit_error="old transport failure")
        self.assertEqual(self.replay(), (0, 1))
        self.assertEqual(self.row["raw"]["telegram_edit_attempts"], 1)
        self.assertEqual(self.row["raw"]["telegram_edit_error"], "old transport failure")
        new = deepcopy(self.row)
        new["raw"] = {}
        self.assertEqual(s.preserve_telegram_edit_receipts([new], [self.row]), 1)
        self.assertEqual(new["raw"]["telegram_evidence_deferrals"], 1)
        self.assertEqual(new["raw"]["telegram_edit_attempts"], 1)



class StandaloneScorerNonAppearanceTests(unittest.TestCase):
    def tip(self):
        day=(datetime.now(timezone.utc).date()-timedelta(days=2)).isoformat()
        return dict(_table="tips",tip_id="scorer-local-absence",date=day,market="scorer",
                    player_name="Jack Moylan",player_team="Cardiff",match="Cardiff vs Millwall",
                    prop_market="score",prop_line=0.5,prop_side="over",odds=3.0,status="pending")

    def test_partial_name_roster_and_reviewed_name_absence_stay_pending(self):
        tip=self.tip()
        stats=[dict(match_date=tip["date"],home_team="Cardiff",away_team="Millwall",
                    player_name="Unrelated Athlete",team="Cardiff",minutes=90,goals=0)]
        names={tip["date"]:{t:{f"{t} other {i}" for i in range(11)} for t in ("Cardiff","Millwall")}}
        with patch.object(s,"_TEAM_ROW_COUNTS",names), \
             patch.object(s,"find_player_stat",return_value=None), \
             patch("netrattler_reviewed_players.confirmed_absent",return_value=True) as reviewed:
            self.assertTrue(s._match_covered_player_absent(tip,stats))  # old unsafe shortcut
            with patch.object(s,"_match_covered_player_absent",return_value=True) as absent:
                settled=s.settle_tip(tip,[],stats)
            reviewed.assert_not_called();absent.assert_not_called()
        self.assertEqual(settled["status"],"pending")
        self.assertFalse(s._original_update_allowed(settled))
        self.assertFalse(s._writes_to_source(settled))

    def test_unmeasured_invalid_or_zero_minutes_is_not_affirmative_participation_or_dnp(self):
        tip=self.tip()
        for minutes in (None,"",0.5,"abc",0,-1,True,False):
            for goals in (0,1):
                with self.subTest(minutes=minutes,goals=goals):
                    source=dict(player_name=tip["player_name"],team="Cardiff",minutes=minutes,goals=goals,
                                home_team="Cardiff",away_team="Millwall",match_date=tip["date"])
                    with patch.object(s,"find_player_stat",return_value=source):
                        row=s.settle_tip(tip,[],[source])
                    self.assertEqual(row["status"],"pending")
                    self.assertFalse(s._original_update_allowed(row))
                    self.assertFalse(s._writes_to_source(row))

    def test_positive_measured_minutes_and_goals_still_grade(self):
        tip=self.tip()
        for goals,expected in ((0,"loss"),(1,"win")):
            source=dict(player_name=tip["player_name"],team="Cardiff",minutes=74,goals=goals,
                        home_team="Cardiff",away_team="Millwall",match_date=tip["date"])
            with patch.object(s,"find_player_stat",return_value=source):
                row=s.settle_tip(tip,[],[source])
            self.assertEqual(row["status"],expected)

    def test_legacy_reason_only_void_not_reopened_or_authorized_for_original_or_source(self):
        tip=dict(self.tip(),status="void",fixture_id="500",quote_id="quote")
        row=dict(status="void",market_group="scorer",tip_id=tip["tip_id"],tip_payload=tip,
                 reason="void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)",
                 raw={"strict_match":True,"result_fixture_id":"500","result_source":"apifootball_settlement"})
        old=deepcopy(row)
        with patch.object(s.requests,"patch") as update,patch.object(s.requests,"post") as post:
            self.assertEqual(s.repair_legacy_false_voids([row]),0)
            update.assert_not_called();post.assert_not_called()
        self.assertEqual(row,old)
        self.assertFalse(s.include_tip(tip))
        self.assertFalse(s._confirmed_scorer_no_appearance(row))
        self.assertFalse(s._original_update_allowed(row))
        self.assertFalse(s._writes_to_source(row))
        state={"family":"goal","original":{"fixture_id":"500","quote_id":"quote"}}
        with self.assertRaisesRegex(ValueError,"native scorer non-appearance"):
            d.settlement_evidence(state,row)


def test_native_scorer_positive_goal_receipt_still_authorizes_original():
    row,state=run_pattern(goal_count=1)
    assert row["status"]=="win" and row["raw"][RECEIPT]["goals"]==1
    assert d.settlement_evidence(state,row)["legs"][0]["status"]=="won"
