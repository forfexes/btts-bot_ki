"""Offline regression for the standalone, unresolved corner settlement guard."""
from contextlib import ExitStack
from copy import deepcopy
import sys
import types
from unittest import TestCase, main, mock

import netrattler_settlement_v16_final as new

TIP = dict(tip_id="synthetic", date="2026-12-16", match="Alpha FC vs Beta FC",
           league="Senior Premier League", market="corners", tip="Over 8.5 Ecken",
           status="pending", odds="1.8", units=1)
R = dict(home_team="Alpha FC", away_team="Beta FC", match_date="2026-12-16",
         league="Senior Premier League", home_goals=1, away_goals=0, status="FT",
         _result_table="netrattler_api_corner_history", fixture_id=9001,
         home_corners=2, away_corners=7)
S = {**R, "away_corners":4}


def grade(rr, t=None, **kw):
    return new.settle_tip(deepcopy(t or TIP), deepcopy(rr), [], **kw)


def status(rr, t=None, **kw):
    return grade(rr, t, **kw)["status"]


def real_load(tables, rows, corner_origins=None, corner_observations=None):
    with mock.patch.object(new, "RESULT_TABLES", tables), \
         mock.patch.object(new, "sb_get_paged", side_effect=lambda table, *a, **kw: deepcopy(rows[table])), \
         mock.patch.object(new, "_adjacent_db_results", return_value=[]), \
         mock.patch.object(new, "public_results", return_value=[]), \
         mock.patch.object(new, "PRE_DEDUP_RESULTS", []):
        result = new.load_results(["2026-12-16"], corner_origins=corner_origins, corner_observations=corner_observations)
        return result, deepcopy(new.PRE_DEDUP_RESULTS)


class CornerSettlementConflictTest(TestCase):
    def test_conflict_order_and_historical_opt_out(self):
        for rr in ([R, S], [S, R]):
            with self.subTest(rr=rr):
                x = grade(rr)
                self.assertEqual(x["status"], "pending")
                self.assertEqual(x["reason"], new._CORNER_CONFLICT_REASON)
                self.assertIsNone(x["profit"])
                self.assertEqual(x["odds"], 1.8)
                self.assertEqual(x["stake"], 1.0)
        self.assertEqual(status([R,S], protect_pending_corner=False), "win")
        self.assertEqual(status([S,R], protect_pending_corner=False), "loss")

    def test_identical_missing_and_unrelated(self):
        for rr in ([R,R],[R,{**R,"away_corners":None}],[{**R,"away_corners":None},R]):
            self.assertEqual(status(rr), "win")
        for k,v in [("fixture_id",9002),("league","Another League"),
                    ("match_date","2026-12-17"),("home_team","Beta FC"),
                    ("home_team","Alpha FC Women")]:
            with self.subTest(k=k,v=v):
                self.assertEqual(status([R,{**S,k:v}]), "win")

    def test_malformed_selected_and_valid_sister(self):
        for bad in ("bad",{},True,False,-1,"NaN","Inf",1.5,[],float("nan"),float("inf"),-10):
            b={**R,"home_corners":bad}
            with self.subTest(bad=bad):
                x=grade([b])
                self.assertEqual(x["status"],"pending")
                self.assertEqual(x["reason"],new._CORNER_INVALID_REASON)
                self.assertEqual(status([R,b]),"win")
        for row in ({**R,"home_corners":"2","away_corners":"7.0"},
                    {**R,"home_corners":0,"away_corners":9},
                    {**R,"home_corners":None,"away_corners":None,"raw":{"HC":2,"AC":7}},
                    {**R,"home_corners":None,"away_corners":None,"payload":{"HC":2,"AC":7}},
                    {**R,"home_corners":None,"away_corners":None,"data":{"HC":2,"AC":7}}):
            self.assertEqual(status([row]),"win")
        self.assertEqual(status([{**R,"raw":{"HC":2,"AC":4}}]),"pending")

    def test_real_pre_dedup_snapshot(self):
        self.assertEqual(status([R],corner_observations=[R,S]),"pending")
        self.assertEqual(status([R]),"win")
        self.assertEqual(status([R],corner_observations=[R,{**S,"fixture_id":9002}]),"win")
        dedup,pre=real_load({"netrattler_api_corner_history":["match_date"]},
                            {"netrattler_api_corner_history":[R,S]})
        self.assertEqual((len(dedup),len(pre)),(1,2))
        self.assertEqual(status(dedup,corner_observations=pre),"pending")

    def test_native_apif_merged_anchor(self):
        for source,same_league,fid,split,expected in [
            ("apifootball",True,9001,False,"pending"),("espn",True,9001,False,"win"),
            ("apifootball",False,9001,False,"win"),("apifootball",True,9002,False,"win"),
            ("apifootball",True,9001,True,"win")]:
            with self.subTest(source=source,same_league=same_league,fid=fid,split=split):
                plain={k:v for k,v in R.items() if k not in ("fixture_id","home_corners","away_corners","_result_table")}
                plain.update(source=source,event_id=str(fid),_result_table="match_results")
                a={**R,"league_id":40}; b={**S,"league_id":41 if split else 40}
                if not same_league: a.pop("league");b.pop("league")
                result,pre=real_load({"match_results":["match_date"],"netrattler_api_corner_history":["match_date"]},
                                     {"match_results":[plain],"netrattler_api_corner_history":[a,b]})
                self.assertEqual((len(result),len(pre)),(1,3))
                self.assertEqual(status(result,corner_observations=pre),expected)

    def test_copy_origin_tracks_actual_source_without_provider_crosswalk(self):
        # Baseline retained the first match_results wrapper and copied the first
        # compact measurement from a *different* source. We do not infer a
        # crosswalk; we only check for conflict within that actual copied source.
        plain = {k:v for k,v in R.items() if k not in (
            "fixture_id", "home_corners", "away_corners", "_result_table")}
        plain.update(source="espn", event_id="4019001", _result_table="match_results")
        a={**R,"league_id":40}; b={**S,"league_id":40}
        a.pop("league"); b.pop("league")
        for aa,bb,expected in [(a,b,"pending"),(b,a,"pending"),(a,a,"win"),
                               (a,{**b,"fixture_id":9002},"win"),
                               (a,{**b,"league_id":41},"win")]:
            with self.subTest(expected=expected,first=aa["away_corners"],second=bb["away_corners"]):
                origins={}
                result,pre=real_load({"match_results":["match_date"],"netrattler_api_corner_history":["match_date"]},
                                     {"match_results":[plain],"netrattler_api_corner_history":[aa,bb]},origins)
                self.assertEqual((len(result),len(pre),len(origins)),(1,3,1))
                self.assertIs(origins[id(result[0])][0],result[0])
                got=new.settle_tip(deepcopy(TIP),result,[],corner_observations=pre,corner_origins=origins)
                self.assertEqual(got["status"],expected)
                if expected=="pending":
                    self.assertEqual(got["reason"],new._CORNER_CONFLICT_REASON)
                    self.assertIsNone(got["profit"])
                # Origin from another object must never match a fresh list.
                copied=deepcopy(result)
                base=new.settle_tip(deepcopy(TIP),copied,[],corner_observations=pre,corner_origins=origins)
                self.assertNotEqual(base["reason"],new._CORNER_CONFLICT_REASON)

    def test_cross_table_exact_same_native_fixture_requires_competition(self):
        apif={k:v for k,v in R.items() if k not in ("fixture_id","_result_table")}
        apif.update(source="apifootball",event_id="9001",_result_table="match_results")
        compact={**S,"league_id":40}
        for ordered in ([apif,compact],[compact,apif]):
            got=grade(ordered)
            self.assertEqual(got["reason"],new._CORNER_CONFLICT_REASON)
            self.assertEqual(got["status"],"pending")
        self.assertEqual(status([apif,{**compact,"away_corners":7}]),"win")
        self.assertEqual(status([apif,{**compact,"fixture_id":9_000_009_001}]),"win")
        self.assertEqual(status([apif,{**compact,"league":"Different"}]),"win")
        self.assertEqual(status([{**apif,"league_id":41},compact]),"win")

    def test_snapshot_deep_isolation(self):
        a={**R,"home_corners":None,"away_corners":None,"raw":{"home_corners":2,"away_corners":7}}
        b={**a,"raw":{"home_corners":2,"away_corners":4}}
        obs=[]
        result,_=real_load({"netrattler_api_corner_history":["match_date"]},
                           {"netrattler_api_corner_history":[a,b]},corner_observations=obs)
        self.assertEqual(len(obs),2)
        result[0]["raw"]["away_corners"]=100
        self.assertEqual(obs[0]["raw"]["away_corners"],7)
        self.assertEqual(obs[1]["raw"]["away_corners"],4)

    def test_actual_main_entrypoint_wires_snapshot_enrichment_and_terminal_optout(self):
        class StopBeforeWrite(Exception):
            pass
        for existing,want in (([], "pending"),([{"tip_id":"synthetic","settlement_id":"old","status":"win"}],"win")):
            with self.subTest(existing=existing), ExitStack() as st:
                recorded=[]
                reviewed=types.ModuleType("netrattler_reviewed_players")
                reviewed.recoverable=lambda *a,**k:[]
                enrichment=types.ModuleType("netrattler_result_enrichment")
                enrichment.collect_for_tips=lambda *a,**k:([deepcopy(S)],[])
                st.enter_context(mock.patch.dict(sys.modules,{"netrattler_reviewed_players":reviewed,
                                                              "netrattler_result_enrichment":enrichment}))
                def capture(rows, old):
                    recorded.extend(rows)
                    raise StopBeforeWrite
                patches=dict(SUPABASE_URL="https://offline.invalid",SUPABASE_KEY="offline",
                    existing_settlements=lambda:deepcopy(existing),
                    repair_legacy_false_voids=lambda *a:0,restore_confirmed_voids=lambda *a:None,
                    reconcile_pending_with_void_sources=lambda *a:0,reconcile_unpublished_builders=lambda *a:0,
                    load_tips=lambda:[deepcopy(TIP)],refreshable_closed_builders=lambda *a:[],
                    RESULT_TABLES={"netrattler_api_corner_history":["match_date"]},
                    sb_get_paged=lambda *a,**k:[deepcopy(R)],
                    _adjacent_db_results=lambda *a:[],public_results=lambda *a:[],
                    load_player_stats=lambda *a,**k:[],
                    preserve_telegram_edit_receipts=lambda *a:0,changed_settlements=capture,
                    sb_upsert=mock.Mock(side_effect=AssertionError("Unexpected persistence")),log=lambda *a,**k:None)
                for name,value in patches.items():
                    st.enter_context(mock.patch.object(new,name,value))
                with self.assertRaises(StopBeforeWrite):
                    new.main()
                self.assertEqual(len(recorded),1)
                self.assertEqual(recorded[0]["status"],want)
                if want=="pending":
                    self.assertEqual(recorded[0]["reason"],new._CORNER_CONFLICT_REASON)
                patches["sb_upsert"].assert_not_called()

    def test_sync_and_market_scope(self):
        syn,ss=new.sync_final_source_tips([{**TIP,"status":"win"}],[R],[],corner_observations=[R,S])
        self.assertFalse(syn); self.assertEqual(ss["no_evidence"],1)
        syn,ss=new.sync_final_source_tips([{**TIP,"status":"win"}],[R],[],corner_observations=[R,R])
        self.assertEqual(len(syn),1); self.assertEqual(ss["synced"],1)
        bt={**TIP,"market":"btts","group_key":"btts","tip":"BTTS YES"}
        self.assertEqual(status([R,S],bt),"loss")
        p={**TIP,"group_key":"props","market":"player corners","tip":"Over 8.5 Ecken","player_name":"Player Alpha"}
        self.assertEqual(status([R,S],p),"pending")

if __name__=="__main__":
    main()
