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
