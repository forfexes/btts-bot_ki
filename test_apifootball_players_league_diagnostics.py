"""Offline diagnostic-only actual-run regressions."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
import netrattler_apifootball_players as a

DAY = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()

def fixture(fid, league=39, season=2025):
    lg = {"id": league}
    if season is not ...:
        lg["season"] = season
    return {"fixture":{"id":fid,"date":f"{DAY}T19:00:00+00:00","status":{"short":"FT"}},
            "league":lg,"teams":{"home":{"id":fid*10,"name":"Home"},"away":{"id":fid*10+1,"name":"Away"}}}

def block(tid,bad=False):
    players=[{"player":{"id":tid*100+i,"name":f"Player {i}"},"statistics":[{"games":{"minutes":90},"shots":{"total":1,"on":0}}]} for i in range(11)]
    if bad: players[0]["player"]["name"]=""
    return {"team":{"id":tid,"name":"Alias"},"players":players}

FIXTURES=[fixture(1,39,2025),fixture(2,39,2025),fixture(3,140,2025),
          fixture(4,140,...),fixture(5,39,"2025"),fixture(6,39,2025)]
PAYLOADS={1:[block(10),block(11)],2:[],3:[block(30,True),block(31)],4:[],5:[block(50)],6:[block(60),block(61)]}

def run_mocked(mod=a,max_req=100,quota_after=None,fixtures=FIXTURES):
    calls,writes,printed=[],[],[]
    def get(url,**kwargs):
        params=dict(kwargs.get("params") or {})
        calls.append((url.replace("https://example.invalid",""),tuple(sorted(params.items()))))
        if url.endswith("/fixtures"): return Mock(ok=True,json=lambda:{"response":fixtures})
        if url.endswith("/rest/v1/apif_player_match"): return Mock(status_code=200,headers={},json=lambda:[{"fixture_id":6,"player_id":6000}])
        fid=int(params["fixture"])
        if quota_after is not None and fid==quota_after:
            return Mock(ok=True,status_code=200,json=lambda:{"errors":{"requests":"You have reached the request limit for the day"},"response":[]})
        body=PAYLOADS[fid]
        return Mock(ok=True,json=lambda:{"response":body,"parameters":{"fixture":str(fid)},"results":len(body)})
    def post(url,rows,headers):
        writes.append((url.replace("https://example.invalid",""),rows,headers.get("Prefer")))
        return Mock(status_code=201,raise_for_status=lambda:None)
    with patch.multiple(mod,KEYS=["fake"],SB="https://example.invalid",SK="fake",MAX_REQ=max_req), \
         patch.dict(mod.os.environ,{"APIF_REPAIR_RECENT_SHOTS":"0"}), \
         patch.object(mod,"db_paused",return_value=False),patch.object(mod.requests,"get",side_effect=get), \
         patch.object(mod.requests,"post",side_effect=AssertionError("unexpected POST")), \
         patch.object(mod.requests,"patch",side_effect=AssertionError("unexpected PATCH")), \
         patch.object(mod,"post_with_retry",side_effect=post),patch.object(mod.time,"sleep",lambda s:None), \
         patch("builtins.print",side_effect=lambda *x,**k:printed.append(" ".join(map(str,x)))):
        result=mod.run()
    return result,calls,writes,printed

def diagnostics(lines):
    return [l for l in lines if l.startswith("daily player outcome")]

class DiagnosticsTests(unittest.TestCase):
    def test_actual_run_calls_and_values(self):
        result,calls,writes,printed=run_mocked()
        self.assertEqual(result,22)
        self.assertEqual(calls[0],(a.B+"/fixtures",(("date",DAY),("timezone","UTC"))))
        self.assertIn(("fixture_id","in.(1,2,3,4,5,6)"),calls[1][1])
        self.assertEqual(calls[2:],[(a.B+"/fixtures/players",(("fixture",i),)) for i in (1,2,5,3,4)])
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0][0],"/rest/v1/apif_player_match")
        self.assertEqual(writes[0][2],"resolution=ignore-duplicates,return=minimal")
        self.assertEqual([(r["fixture_id"],r["player_id"]) for r in writes[0][1]],[(1,t+i) for t in (1000,1100) for i in range(11)])
        expected=[
            "daily player outcome league=39 season=2025 selected=2 valid=1 empty_response=1 player_identity_or_statistics_shape=0 other=0 not_completed=0",
            "daily player outcome league=39 season=unknown selected=1 valid=0 empty_response=0 player_identity_or_statistics_shape=0 other=1 not_completed=0",
            "daily player outcome league=140 season=2025 selected=1 valid=0 empty_response=0 player_identity_or_statistics_shape=1 other=0 not_completed=0",
            "daily player outcome league=140 season=unknown selected=1 valid=0 empty_response=1 player_identity_or_statistics_shape=0 other=0 not_completed=0",
        ]
        self.assertEqual(diagnostics(printed),expected)
        self.assertIn("daily player block rejection counts: empty_response=2 player_identity_or_statistics_shape=1 team_block_count=1",printed)
    def test_quota_stop_and_small_budget(self):
        result,calls,writes,printed=run_mocked(quota_after=3)
        self.assertEqual(result,22)
        self.assertEqual([c[1] for c in calls[2:]],[(("fixture",i),) for i in (1,2,5,3)])
        self.assertEqual(sum(l.endswith("not_completed=1") for l in diagnostics(printed)),2)
        result,calls,writes,_=run_mocked(max_req=3)
        self.assertEqual(result,22)
        self.assertEqual([c[1] for c in calls[2:]],[(("fixture",i),) for i in (1,2)])
    def test_unknown_league_and_season(self):
        for v in (None,{},[],{"league":None},{"league":[]},{"league":{"id":"39","season":True}},{"league":{"id":False,"season":1800}},{"league":{"id":39.0,"season":"2025"}}):
            with self.subTest(v=v): self.assertEqual(a._league_season_key(v),("unknown","unknown"))
        self.assertEqual(a._league_season_key({"league":{"id":39}}),(39,"unknown"))
        self.assertEqual(a._league_season_key({"league":{"id":39,"season":2025}}),(39,2025))
    def test_empty_selected(self):
        result,calls,writes,printed=run_mocked(fixtures=[])
        self.assertEqual((result,len(calls),writes,diagnostics(printed)),(0,1,[],[]))
    def test_outcome_and_bounded_remainder_totals(self):
        for reason,outcome in [(None,"other"),("empty_response","empty_response"),("player_identity_or_statistics_shape","player_identity_or_statistics_shape"),("bad","other")]:
            self.assertEqual(a._league_season_outcome([],[] if reason is None else [reason]),outcome)
        self.assertEqual(a._league_season_outcome([{}],[]),"valid")
        counts={(i,2025):dict.fromkeys(("selected",)+a._DIAG_OUTCOMES,0) for i in range(1,41)}
        for i,c in enumerate(counts.values()):
            c["selected"]=c["empty_response"]=i%3+1
        lines=a.league_season_diagnostic_lines(counts)
        self.assertEqual(len(lines),26)
        self.assertIn("omitted_groups=15",lines[-1])
        parsed=[dict(p.split("=") for p in l.split()[3:]) for l in lines]
        for field in ("selected",)+a._DIAG_OUTCOMES:
            self.assertEqual(sum(int(p[field]) for p in parsed),sum(c[field] for c in counts.values()))

if __name__=="__main__":
    unittest.main()
