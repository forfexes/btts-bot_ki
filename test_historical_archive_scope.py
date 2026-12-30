"""Offline tests: scope, dry run, read-only export and immutable receipts."""
import ast
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from unittest import TestCase,main
from unittest.mock import patch,Mock
import psycopg2
import netrattler_historical_sqlite_export as E

DSNS={"V1_DATABASE_URL":"postgresql://test/v1","V2_DATABASE_URL":"postgresql://test/v2",
      "V3_DATABASE_URL":"postgresql://test/v3","V4_DATABASE_URL":"never-use-v4"}

class Cursor:
    def __init__(self,connection,name=None):
        self.connection=connection
        self.name=name
        self.itersize=None
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def execute(self,query,params=None):
        self.connection.queries.append((self.name,str(query),params))
    def fetchone(self):return (1,)
    def __iter__(self):
        # Same exact core+metadata in all source origins within one dataset;
        # separate origin receipts remain distinct.
        if self.name in {"archive_odds_history", "archive_odds_history_archive"}:
            yield ('["fixture"]','{"odds": 1.75}','{"captured_date": "2024-01-01"}','{"odds": 1.75, "captured_date": "2024-01-01"}')
        elif self.name=="archive_netrattler_match_history":
            yield ('["match"]','{"ft_home": 1}','{"created_at": "2024-01-01"}','{"ft_home": 1, "created_at": "2024-01-01"}')
        elif self.name=="archive_netrattler_data_lake_raw":
            yield ('[1]','{"id": 1}','{}','{"id": 1}')
        else:raise AssertionError(self.name)
class Connection:
    def __init__(self):self.queries=[];self.settings=[]
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def set_session(self,**kw):self.settings.append(kw)
    def cursor(self,name=None):return Cursor(self,name)

class Scope(TestCase):
    def test_no_v4_and_default_cli_manual_dry_run(self):
        self.assertEqual(E.VERSIONS,("V1","V2","V3"))
        origins={v+"."+t for v,t,*_ in E.SPECS}
        self.assertEqual(origins,{"V1.netrattler_match_history","V1.odds_history","V1.netrattler_data_lake_raw",
            "V2.netrattler_match_history","V2.odds_history","V3.netrattler_match_history","V3.odds_history",
            "V3.netrattler_data_lake_raw"})
        path=Path(E.__file__)
        tree=ast.parse(path.read_text())
        main_node=next(n for n in tree.body if isinstance(n,ast.If) and "__main__" in ast.unparse(n.test))
        for argv,dry,v4 in (([path.name],True,False),([path.name,"--dry-run"],True,False),([path.name,"--export"],False,False),([path.name,"--include-v4"],True,True),([path.name,"--export","--include-v4"],False,True)):
            fake=Mock()
            with patch("sys.argv",argv):
                exec(compile(ast.Module(body=main_node.body,type_ignores=[]),str(path),"exec"),dict(argparse=E.argparse,Path=Path,run=fake,self_test=Mock()))
            self.assertEqual(fake.call_args.args[1:],(dry,v4))
    def _run(self,current,dry,include_v4=False):
        calls=[];connections=[]
        def connect(dsn,**kw):
            calls.append((dsn,kw));c=Connection();connections.append(c);return c
        with patch.dict(os.environ,DSNS,clear=True),patch.object(psycopg2,"connect",side_effect=connect):
            E.run(current,dry,include_v4)
        self.assertEqual(calls,[(DSNS[v+"_DATABASE_URL"],{"connect_timeout":15,"sslmode":"require"}) for v in E.VERSIONS+(("V4",) if include_v4 else ())])
        self.assertEqual(sum(len(c.settings) for c in connections),4 if include_v4 else 3)
        for version,c in zip(E.VERSIONS+(("V4",) if include_v4 else ()),connections):
            self.assertEqual(c.settings,[{"readonly":True,"isolation_level":"REPEATABLE READ"}])
            self.assertEqual(c.queries[0],(None,"SET LOCAL TIME ZONE 'UTC'",None))
            for name,query,params in c.queries[1:]:
                self.assertEqual(params,(E.CUTOFF,))
                self.assertIn("WHERE match_date < %s",query)
                if version != "V4": self.assertNotIn("odds_history_archive",query)
                if dry:self.assertIsNone(name)
        return calls,connections
    def test_dry_run_only_counts_no_output(self):
        with TemporaryDirectory() as td:
            dest=Path(td)/"not-created"
            _,connections=self._run(dest,True)
            self.assertFalse(dest.exists())
            self.assertEqual(sum(len(c.queries)-1 for c in connections),len(E.SPECS))
    def test_explicit_export_integrity_and_cannot_overwrite(self):
        with TemporaryDirectory() as td:
            dest=Path(td)/"verified"
            self._run(dest,False)
            m=json.loads((dest/"manifest.json").read_text())
            self.assertEqual(m["source_scope"],list(E.VERSIONS))
            self.assertIs(m["verified"],True)
            self.assertEqual(m["source_receipts"],len(E.SPECS))
            self.assertEqual(m["canonical_records"],3)
            self.assertEqual(set(m["sources"]),{v+"."+t for v,t,*_ in E.SPECS})
            self.assertEqual(m["sqlite_sha256"],hashlib.sha256((dest/"historical.sqlite").read_bytes()).hexdigest())
            with closing(sqlite3.connect(dest/"historical.sqlite")) as db:E.verify(db,m["sources"])
            original=(dest/"manifest.json").read_bytes()
            with patch.dict(os.environ,DSNS,clear=True),patch.object(psycopg2,"connect") as c:
                with self.assertRaises(FileExistsError):E.run(dest,False)
            c.assert_not_called()
            self.assertEqual((dest/"manifest.json").read_bytes(),original)
    def test_optional_v4_only_odds_and_explicit(self):
        self.assertEqual({v+"."+t for v,t,*_ in E.OPTIONAL_V4_SPECS},{"V4.odds_history","V4.odds_history_archive"})
        with TemporaryDirectory() as td:
            count=Path(td)/"count"
            _,c=self._run(count,True,True)
            self.assertFalse(count.exists())
            self.assertEqual(len(c[-1].queries),3)
            dest=Path(td)/"archive"
            _,c=self._run(dest,False,True)
            self.assertEqual(len(c[-1].queries),5)
            self.assertIn("odds_history",c[-1].queries[1][1])
            self.assertIn("odds_history_archive",c[-1].queries[3][1])
            m=json.loads((dest/"manifest.json").read_text())
            self.assertEqual(m["source_scope"],["V1","V2","V3","V4"])
            self.assertEqual(m["source_receipts"],10)
            self.assertEqual(m["canonical_records"],3)
            self.assertEqual({origin for origin in m["sources"] if origin.startswith("V4.")},{"V4.odds_history","V4.odds_history_archive"})
    def test_missing_optional_v4_requires_only_explicit(self):
        env={k:v for k,v in DSNS.items() if k!="V4_DATABASE_URL"}
        with TemporaryDirectory() as td,patch.dict(os.environ,env,clear=True),patch.object(psycopg2,"connect") as c:
            dest=Path(td)/"not-created"
            with self.assertRaisesRegex(ValueError,"V4 connection missing"):E.run(dest,False,True)
            c.assert_not_called();self.assertFalse(dest.exists())
    def test_missing_any_scoped_secret_fails_before_io(self):
        for version in E.VERSIONS:
            for dry in (True,False):
                with self.subTest(version=version,dry=dry),TemporaryDirectory() as td:
                    dest=Path(td)/"not-created"
                    env={k:v for k,v in DSNS.items() if k!=version+"_DATABASE_URL"}
                    with patch.dict(os.environ,env,clear=True),patch.object(psycopg2,"connect") as c:
                        with self.assertRaisesRegex(ValueError,version+" connection missing"):E.run(dest,dry)
                    c.assert_not_called();self.assertFalse(dest.exists())
if __name__=="__main__":main()
