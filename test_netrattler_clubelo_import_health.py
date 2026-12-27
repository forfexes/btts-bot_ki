"""Offline regression: historical ClubElo importer cannot report unpersisted rows as ok."""
from pathlib import Path
import ast, io, os, unittest
from datetime import date
from unittest.mock import Mock
import pandas as pd

class DatabaseFullError(Exception):
    pass

class ClubEloWriteHealth(unittest.TestCase):
    def replay(self, saved, csv="Club,Country,Elo,From,To\nAlpha,ENG,1500,2026-12-01,2027-01-01\nBeta,ENG,1600,2026-12-01,2027-01-01\n"):
        tree=ast.parse(Path("import_football_data_sources_v14.py").read_text())
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="import_clubelo")
        req=Mock();req.get.return_value.status_code=200;req.get.return_value.text=csv
        write=Mock(side_effect=saved) if isinstance(saved,Exception) else Mock(return_value=saved)
        health=Mock()
        env=dict(os=os,date=date,TIMEOUT=20,requests=req,pd=pd,io=io,log=Mock(),clean=lambda v:str(v or ""),
                 to_int=lambda v:None,to_float=lambda v:float(v) if v else None,to_date=lambda v:v,
                 MAX_ROWS_PER_SOURCE=0,rest_upsert=write,health=health,DatabaseFullError=DatabaseFullError)
        exec(compile(ast.Module(body=[node],type_ignores=[]),"actual_importer","exec"),env)
        try: result=env["import_clubelo"]()
        except DatabaseFullError: result="full"
        self.assertEqual(req.get.call_count,1)
        return result,write,health
    def test_exact_counts_only(self):
        for count,status in ((0,"error"),(1,"partial"),(2,"ok"),(3,"error"),(True,"error"),(-1,"error")):
            with self.subTest(count=count):
                result,write,health=self.replay(count)
                self.assertEqual(result,count if type(count) is int and 0<=count<=2 else 0)
                self.assertEqual(health.call_args.args[1],status)
                self.assertEqual(write.call_count,1)
                self.assertEqual(health.call_count,1)
    def test_no_retry_after_write_failure_or_empty_input(self):
        for saved,csv,wanted in ((RuntimeError("not saved"),None,0),(DatabaseFullError("full"),None,"full"),
                                  (0,"Club,Country,Elo\n",0)):
            args={} if csv is None else {"csv":csv}
            result,write,health=self.replay(saved,**args)
            self.assertEqual(result,wanted)
            self.assertEqual(health.call_args.args[1],"error")
            self.assertEqual(write.call_count,1 if csv is None else 0)
            self.assertEqual(health.call_count,1)


class FootballDataMissingTarget(unittest.TestCase):
    CSV = ("Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HY,AY,HC,AC,B365H\n"
           "01/12/2026,Alpha,Beta,2,1,H,2,1,5,3,2.1\n"
           "02/12/2026,Delta,Gamma,0,0,D,1,2,2,4,2.0\n")

    def fixture(self, fail_table=None, status=404, text='{"code":"PGRST205"}',first_get=None):
        from types import SimpleNamespace
        from unittest.mock import patch
        req=Mock()
        req.get.return_value=SimpleNamespace(status_code=200,text=self.CSV)
        if first_get is not None:
            req.get.side_effect=[first_get]+[req.get.return_value]*3
        def post(url, **kwargs):
            table=url.split("/rest/v1/")[1].split("?")[0]
            return SimpleNamespace(status_code=status,text=text) if table==fail_table else SimpleNamespace(status_code=201,text="")
        req.post.side_effect=post
        # Execute the actual repository module; only the HTTP import is
        # replaced. No real requests, no environment credentials.
        tree=ast.parse(Path("import_football_data_sources_v14.py").read_text())
        tree.body=[n for n in tree.body if not (isinstance(n,ast.Import) and
                     any(a.name=="requests" for a in n.names))]
        env={"__name__":"fd_test","requests":req}
        with patch.dict(os.environ,{"SUPABASE_URL":"https://example.invalid",
                                    "SUPABASE_KEY":"fake","SUPABASE_SERVICE_ROLE_KEY":"",
                                    "FD_SEASONS":"2526,2425","FD_CODES":"E0,E1",
                                    "STORE_HISTORICAL_ODDS":"true","IMPORT_CHUNK_SIZE":"1",
                                    "MAX_ROWS_PER_SOURCE":"0","IMPORT_SOURCES":"fdcouk",
                                    "STORE_RAW_PAYLOADS":"false","STOP_ON_DATABASE_FULL":"true"}):
            exec(compile(tree,"actual_importer","exec"),env)
        with patch.object(env["time"],"sleep"):
            env["log"]=Mock()
            result=None
            error=None
            try: result=env["import_football_data_co_uk"]()
            except RuntimeError as e:error=e
        return env,req,result,error

    def targets(self,req):
        return [c.args[0].split("/rest/v1/")[1].split("?")[0] for c in req.post.call_args_list]

    def test_first_explicit_missing_match_table_aborts_all_remaining_work(self):
        env,req,result,error=self.fixture("football_historical_matches")
        self.assertIsInstance(error,env["MissingHistoricalTarget"])
        self.assertIn("attempted=1 written=0 failed=1",str(error))
        self.assertEqual(req.get.call_count,1)
        self.assertEqual(self.targets(req),["football_historical_matches"])
        self.assertIsNone(result)
        self.assertFalse(any("✅" in c.args[0] for c in env["log"].call_args_list))

    def test_missing_odds_or_feature_target_stops_exactly_at_first_failure(self):
        for table in ("odds_history","league_goal_features","league_cards_features","league_corners_features"):
            with self.subTest(table=table):
                env,req,result,error=self.fixture(table)
                self.assertIsInstance(error,env["MissingHistoricalTarget"])
                self.assertIn(table,str(error))
                self.assertEqual(self.targets(req).count(table),1)
                self.assertEqual(self.targets(req)[-1],table)
                self.assertNotIn("football_import_health",self.targets(req))
                self.assertNotIn("source_health",self.targets(req))
                self.assertEqual(req.get.call_count,1 if table=="odds_history" else 4)
                self.assertEqual(env["UPSERT_STATS"]["failed"],1)
                self.assertGreater(env["UPSERT_STATS"]["written"],0)
                self.assertIsNone(result)

    def test_non_explicit_404_does_not_claim_table_absence(self):
        for status,text in ((404,"<html>Not found</html>"),(404,'{"code":"PGRST204"}'),
                            (400,'{"code":"PGRST205"}')):
            with self.subTest(status=status,text=text):
                env,req,result,error=self.fixture("football_historical_matches",status,text)
                self.assertIsNone(error)
                self.assertEqual(req.get.call_count,4)
                self.assertEqual(self.targets(req).count("football_historical_matches"),8)
                self.assertEqual(result,0)
                self.assertTrue(any("⚠️ FD.co.uk total: 0" in c.args[0] for c in env["log"].call_args_list))
                self.assertTrue(any("failed_rows=8" in c.args[0] for c in env["log"].call_args_list))

    def test_healthy_success_and_unrelated_upsert_behavior_unchanged(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        env,req,result,error=self.fixture()
        self.assertEqual(result,8)
        self.assertIsNone(error)
        self.assertEqual(req.get.call_count,4)
        self.assertIn("source_health",self.targets(req))
        self.assertTrue(any("✅ FD.co.uk total: 8" in c.args[0] for c in env["log"].call_args_list))
        req.post.reset_mock()
        req.post.side_effect=None
        req.post.return_value=SimpleNamespace(status_code=404,text='{"code":"PGRST205"}')
        with patch.object(env["time"],"sleep"):
            self.assertEqual(env["rest_upsert"]("other_table",[{"id":1},{"id":2}],"id"),0)
        self.assertEqual(self.targets(req),["other_table","other_table"])

    def test_odds_wrapper_retains_live_persist_and_reports_historical_abort(self):
        from datetime import datetime,timezone
        from unittest.mock import patch
        import argparse, importlib, sys
        from types import SimpleNamespace
        env,req,_,error=self.fixture("football_historical_matches")
        tree=ast.parse(Path("netrattler_odds_harvester.py").read_text())
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and
               n.name in ("_season_code","import_recent_history","main")]
        logs=Mock();calls=[]
        module=SimpleNamespace(import_football_data_co_uk=Mock(side_effect=error))
        collect=Mock(side_effect=lambda _: calls.append("collect") or [])
        persist=Mock(side_effect=lambda *_: calls.append("persist") or {"written":16553})
        def history():
            calls.append("history")
            raise error
        module.import_football_data_co_uk.side_effect=history
        g=dict(datetime=datetime,timezone=timezone,date=date,os=os,argparse=argparse,
               log=logs,collect_live_all=collect,persist_odds=persist,SNAPSHOT_FILE="snapshot.json")
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"actual_odds_wrapper","exec"),g)
        with patch.object(importlib,"import_module",return_value=module),patch.object(importlib,"reload",return_value=module),patch.object(sys,"argv",["odds","--all"]),patch.dict(os.environ,{}):
            self.assertEqual(g["main"](),0)
        self.assertEqual(calls,["collect","persist","history"])
        self.assertTrue(any("Persist live" in c.args[0] for c in logs.call_args_list))
        self.assertTrue(any("Historical odds maintenance skipped" in c.args[0] and c.args[1]=="WARN"
                            for c in logs.call_args_list))

    def test_standalone_cli_preserves_independent_branches_no_shared_target_retry(self):
        for fail_table in ("football_historical_matches","league_goal_features"):
            with self.subTest(fail_table=fail_table):
                env,req,_,error=self.fixture(fail_table)
                env["IMPORT_SOURCES"]=["all"]
                for name in ("import_clubelo","import_fpl_profiles","import_openfootball","import_extra_csv_urls"):
                    env[name]=Mock(return_value=2)
                env["import_football_data_co_uk"]=Mock(side_effect=error)
                with self.assertRaises(SystemExit) as result:
                    env["main"]()
                self.assertEqual(result.exception.code,2)
                env["import_clubelo"].assert_called_once_with()
                env["import_fpl_profiles"].assert_called_once_with()
                for name in ("import_openfootball","import_extra_csv_urls"):
                    if fail_table=="football_historical_matches":
                        env[name].assert_not_called()
                    else:
                        env[name].assert_called_once_with()
                self.assertTrue(any("⚠️ V34C Import fertig" in c.args[0] for c in env["log"].call_args_list))

    def test_database_full_stops_before_next_source_or_write(self):
        env,req,result,error=self.fixture("football_historical_matches",507,'{"code":"53100"}')
        self.assertIsInstance(error,env["DatabaseFullError"])
        self.assertIsNone(result)
        self.assertEqual(req.get.call_count,1)
        self.assertEqual(self.targets(req),["football_historical_matches"])
        self.assertEqual(env["UPSERT_STATS"],{"attempted":1,"written":0,"failed":1})

    def test_partial_provider_failures_never_report_healthy_with_other_rows(self):
        import json
        from types import SimpleNamespace
        for first in (SimpleNamespace(status_code=503,text=""),SimpleNamespace(status_code=200,text=""),
                      SimpleNamespace(status_code=200,text='"unterminated'),
                      SimpleNamespace(status_code=200,text="Date,HomeTeam,AwayTeam\n"),
                      OSError("synthetic provider connection error")):
            with self.subTest(first=first):
                env,req,result,error=self.fixture(first_get=first)
                self.assertIsNone(error)
                self.assertEqual(result,6)
                self.assertEqual(req.get.call_count,4)
                self.assertEqual(env["UPSERT_STATS"]["failed"],0)
                self.assertTrue(any("⚠️ FD.co.uk total: 6" in c.args[0] and "source_failures=1" in c.args[0]
                                    for c in env["log"].call_args_list))
                health=[json.loads(c.kwargs["data"])[0] for c in req.post.call_args_list
                        if "/rest/v1/football_import_health?" in c.args[0]]
                self.assertEqual(len(health),1)
                self.assertEqual(health[0]["status"],"warn")
                self.assertIn("source_failures=1",health[0]["message"])
