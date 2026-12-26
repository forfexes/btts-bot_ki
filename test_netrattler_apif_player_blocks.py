import unittest
from unittest.mock import Mock,patch
from copy import deepcopy
from datetime import datetime,timezone
import netrattler_apif_history as m

FX={"fixture":{"id":7,"date":"2025-06-01T10:00:00Z","status":{"short":"FT"}},"teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}},"league":{"id":39,"name":"League","season":2024}}
def sample():
    return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+p,"name":str(p)},
        "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for p in range(11)]} for tid in (10,20)]

class PlayerBlocks(unittest.TestCase):
    def test_squad_two_sides(self):
        rows=m.verified_fixture_player_rows(sample(),FX)
        self.assertEqual(len(rows),22)
        self.assertTrue(all(r["shots"]==0 and r["shots_on"] is None for r in rows))
    def test_partial_and_duplicate(self):
        a=sample();self.assertEqual(m.verified_fixture_player_rows(a[:1],FX),[])
        a[1]["players"].pop();self.assertEqual(m.verified_fixture_player_rows(a,FX),[])
        a=sample();a[1]["players"][0]["player"]["id"]=a[0]["players"][0]["player"]["id"]
        self.assertEqual(m.verified_fixture_player_rows(a,FX),[])
    def test_per_stat_unique_15(self):
        base=m.verified_fixture_player_rows(sample(),FX)[0]
        rows=[dict(base,match_id=f"apif:{i}") for i in range(15)]
        self.assertEqual(m.observed_player_stat_coverage(rows+rows)["shots"],1)
        self.assertEqual(m.observed_player_stat_coverage(rows)["shots_on"],0)
        self.assertEqual(m.observed_player_stat_coverage(rows+[dict(rows[0],shots=2)])["shots"],0)
        self.assertEqual(m.observed_player_stat_coverage([dict(r,minutes=0) for r in rows])["shots"],0)
    def test_status_timeout_actual_budget(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=1;imp.api_key="test"
        imp.quota_guard=m.HistoryQuotaGuard()
        with patch.object(m.requests.Session,"get",side_effect=m.requests.exceptions.Timeout()) as get:
            with self.assertRaisesRegex(m.HistoryQuotaPaused,"provider_transport_error"):
                imp.api("/fixtures",{})
            self.assertEqual(get.call_count,1);self.assertEqual(imp.calls,1)
            self.assertTrue(get.call_args.args[0].endswith("/status"))
            self.assertIsNone(imp._last_api_outcome)
    def test_existing_marker_no_repeat_request(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100
        future=deepcopy(FX);future["fixture"]["status"]["short"]="NS";future["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
        def api(path,params):
            imp.calls+=1
            if path=="/fixtures":return [FX] if "team" in params else [future]
            raise AssertionError("Existing exact fixture must not refetch")
        imp.api=Mock(side_effect=api);imp.rest=Mock(return_value=[{"player_id":1000}]);imp.capacity=Mock(return_value=100)
        imp.save=Mock(side_effect=AssertionError("No writes expected"))
        report=imp.run()
        self.assertEqual(report["player_calls"],0);self.assertEqual(report["existing_coverage_unknown"],1)
        self.assertEqual(report["newly_inserted_sample_at_least15_by_stat"]["shots"],0)

    def test_closed_squad_rejection_reasons_and_measured_zero(self):
        cases=[([], "empty_squad"), (sample()[:1],"one_side"),
               ([None, {}],"malformed_squad"), (sample()+sample(),"unexpected_team_count")]
        wrong=sample();wrong[0]["team"]["id"]=99;cases.append((wrong,"team_id_conflict"))
        wrong=sample();wrong[0]["players"]=[];cases.append((wrong,"empty_side"))
        wrong=sample();wrong[0]["players"].pop();cases.append((wrong,"insufficient_participation"))
        wrong=sample();wrong[0]["players"][0]["statistics"]=[4];cases.append((wrong,"malformed_statistics"))
        wrong=sample();wrong[0]["players"][0]["statistics"][0]["shots"]="bad";cases.append((wrong,"malformed_statistics"))
        wrong=sample();wrong[0]["players"][0]["statistics"][0]["games"]["minutes"]=-4;cases.append((wrong,"bad_participation"))
        wrong=sample();wrong[0]["players"][0]["statistics"][0]["games"]["minutes"]=None
        wrong[0]["players"][0]["statistics"][0]["shots"]["total"]=2
        cases.append((wrong,"bad_participation"))
        wrong=sample();wrong[0]["players"][0]["player"]["id"]=True;cases.append((wrong,"player_id_conflict"))
        for payload, expected in cases:
            with self.subTest(expected=expected):
                reason=[]
                self.assertEqual(m.verified_fixture_player_rows(payload, FX, reason),[])
                self.assertEqual(reason,[expected])
        valid=sample()
        valid[0]["players"].append({"player":{"id":999,"name":"Bench"},
            "statistics":[{"games":{"minutes":None},"shots":{"total":None}}]})
        reason=[]
        rows=m.verified_fixture_player_rows(valid, FX, reason)
        self.assertEqual(len(rows),22);self.assertEqual(reason,[])
        self.assertTrue(all(r["shots"]==0 and r["shots_on"] is None for r in rows))
        valid[0]["players"][0]["statistics"][0]["shots"]={"total":"bad","on":0}
        invalid={};reason=[]
        rows=m.verified_fixture_player_rows(valid,FX,reason,invalid)
        self.assertEqual(len(rows),22);self.assertEqual(reason,[])
        self.assertIsNone(rows[0]["shots"]);self.assertEqual(rows[0]["shots_on"],0)
        self.assertEqual(invalid,{"shots.total":1})

    def test_native_completed_identity_rejected_before_detail_calls(self):
        bad=[]
        f=deepcopy(FX);f["fixture"]["id"]=True;bad.append(f)
        f=deepcopy(FX);f["fixture"]["id"]=8;f["teams"]["away"]["id"]=10;bad.append(f)
        f=deepcopy(FX);f["fixture"]["id"]=9;f["teams"]["home"]["name"]="   ";bad.append(f)
        f=deepcopy(FX);f["fixture"]["id"]=10;f["fixture"]["date"]="2025-06-01T10:00:00";bad.append(f)
        f=deepcopy(FX);f["fixture"]["id"]=11;f["fixture"]["status"]["short"]="NS";bad.append(f)
        f=deepcopy(FX);f["fixture"]["id"]=12;f["fixture"]["date"]="2025-06-01T23:00:00-02:00";bad.append(f)
        self.assertEqual(m.team_finished_history(bad+[FX],10,39,"2025-06-02"),[FX])
        self.assertEqual(m.team_finished_history(5,10,39,"2025-06-02"),[])

    def test_conflicting_native_id_including_invalid_duplicate(self):
        for other in (
                {"fixture":dict(FX["fixture"],status={"short":"NS"}),"teams":FX["teams"],"league":FX["league"]},
                {"fixture":dict(FX["fixture"],date="2025-06-04T10:00:00Z"),"teams":FX["teams"],"league":FX["league"]},
                dict(FX,teams={"home":{"id":10.0,"name":"Home"},"away":FX["teams"]["away"]})):
            self.assertEqual(m.team_finished_history([FX,other],10,39,"2025-06-02"),[])
            self.assertEqual(m.team_finished_history([other,FX],10,39,"2025-06-02"),[])
            seen={};conflicts=set()
            self.assertEqual(m.team_finished_history([FX],10,39,"2025-06-02",seen,conflicts),[FX])
            self.assertEqual(m.team_finished_history([other],20,39,"2025-06-02",seen,conflicts),[])
            self.assertEqual(conflicts,{7})
        self.assertEqual(m.team_finished_history([FX,deepcopy(FX)],10,39,"2025-06-02"),[FX])

    def test_targeted_run_reason_sample_is_bounded_and_keeps_corner_path(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=80;imp.initial_mb=100
        future=deepcopy(FX);future["fixture"]["status"]["short"]="NS";future["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
        history=[]
        for fid in range(7,21):
            f=deepcopy(FX);f["fixture"]["id"]=fid;history.append(f)
        def api(path,params):
            imp.calls+=1
            if path=="/fixtures":
                if "team" in params:
                    self.assertIn(params["team"],(10,20))
                    return history
                bad=deepcopy(future);bad["fixture"]["id"]=100;bad["teams"]={}
                bad_date=deepcopy(future);bad_date["fixture"]["id"]=101
                bad_date["fixture"]["date"]="2024-01-01T10:00:00Z"
                bad_date["teams"]["away"]["id"]=99
                conflict=deepcopy(future);conflict["fixture"]["id"]=102;conflict["teams"]["away"]["id"]=88
                wrong_copy=deepcopy(conflict);wrong_copy["fixture"]["status"]["short"]="FT"
                return [None, future,bad,bad_date,conflict,wrong_copy]
            if path=="/fixtures/players":
                if params["fixture"]!=7:return []
                payload=sample();payload[0]["players"][0]["statistics"][0]["shots"]["total"]="bad"
                return payload
            if path=="/fixtures/statistics":
                return [{"team":{"id":10},"statistics":[{"type":"Corner Kicks","value":0}]},
                        {"team":{"id":20},"statistics":[{"type":"Corner Kicks","value":4}]}]
            raise AssertionError("unexpected provider request")
        def rest(table,params):
            if table=="fplci_player_match":return []
            if params["fixture_id"]=="eq.20":return []
            return [{"fixture_id":0}]
        # The corner parser also requires non-negative measured full-time goals.
        for f in history:f["goals"]={"home":1,"away":0}
        imp.api=Mock(side_effect=api);imp.rest=Mock(side_effect=rest)
        imp.capacity=Mock(return_value=100);imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
        with patch.dict("os.environ",{"APIF_CAPTURE_COMPACT_PROOF":"0","APIF_HISTORY_MAX_TEAMS":"2",
                                     "APIF_HISTORY_MAX_PLAYER_ROWS":"2400"}):
            result=imp.run()
        self.assertEqual(result["player_calls"],14)
        self.assertEqual(result["corner_calls"],1)
        self.assertEqual(result["api_calls"],20)
        self.assertEqual(result["inserted_players"],22)
        self.assertEqual(result["inserted_corners"],1)
        self.assertEqual(result["rejected_squad_payloads"],13)
        self.assertEqual(result["rejected_squad_reason_counts"],{"empty_squad":13})
        self.assertEqual(result["verified_squad_invalid_measurement_counts"],{"shots.total":1})
        examples=result["rejected_squad_examples"]
        self.assertEqual(len(examples),12)
        self.assertEqual(examples[0],{"fixture_id":20,"league_id":39,"reason":"empty_squad"})
        self.assertTrue(all(set(e)=={"fixture_id","league_id","reason"} for e in examples))
        self.assertEqual([x.args[0] for x in imp.save.call_args_list],
                         ["netrattler_api_corner_history","fplci_player_match","player_game_log"])


    def test_transport_failure_is_not_provider_empty_squad(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100;imp.api_key="test"
        now=[0.0]
        imp.quota_guard=m.HistoryQuotaGuard(clock=lambda:now[0],sleep=lambda x:now.__setitem__(0,now[0]+x))
        future=deepcopy(FX);future["fixture"]["status"]["short"]="NS";future["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
        def get(url,headers,params,timeout,allow_redirects):
            self.assertFalse(allow_redirects)
            if url.endswith("/fixtures/players"):
                raise m.requests.exceptions.ConnectionError()
            remaining=70000-(imp.calls-1)
            response=Mock(ok=True,status_code=200,headers={
                "x-ratelimit-requests-limit":"75000","x-ratelimit-requests-remaining":str(remaining),
                "X-RateLimit-Limit":"450","X-RateLimit-Remaining":"400"})
            if url.endswith("/status"):
                response.json.return_value={"get":"status","errors":[],"response":{
                    "subscription":{"active":True},"requests":{"current":5000,"limit_day":75000}}}
            else:
                response.json.return_value={"errors":{},"response":[FX] if "team" in params else [future]}
            return response
        imp.rest=Mock(side_effect=lambda table,params:[] if table=="fplci_player_match" else [{"fixture_id":7}])
        imp.capacity=Mock(return_value=100);imp.save=Mock(side_effect=AssertionError("no writes"))
        with patch.object(m.requests.Session,"get",side_effect=get) as fetch,patch.dict("os.environ",{"APIF_CAPTURE_COMPACT_PROOF":"0"}):
            with self.assertRaisesRegex(m.HistoryQuotaPaused,"provider_transport_error"):
                imp.run()
        self.assertEqual(sum(call.args[0].endswith("/fixtures/players") for call in fetch.call_args_list),1)
        self.assertEqual(imp.calls,fetch.call_count)
        self.assertIsNone(imp._last_api_outcome)
        self.assertEqual(imp._empty_detail_envelopes,{})
        imp.save.assert_not_called()

if __name__=="__main__":unittest.main()
