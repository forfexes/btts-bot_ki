import types,sys,unittest
import netrattler_player_stat_gap_report as g
def row(mid="espn-1",pid="1",day="2026-10-01",source="espn",**kw):
 r=dict(match_id=mid,player_id=pid,match_date=day,source=source,player_name="A B",team="T",league="L",minutes=90,shots=2,shots_on=1,fouls_drawn=0)
 r.update(kw);return r
class Test(unittest.TestCase):
 def test_cross(self):
  clear,unclear=g.split_rows([row(),row("apif:1",source="apif",tackles=5)])
  self.assertEqual(len(clear),2);self.assertEqual(unclear,[])
  self.assertIsNone(clear[0].get("tackles"));self.assertEqual([r[0] for r in g.l15_rows(clear)],[1,1])
 def test_same_name_different_people(self):
  c,u=g.split_rows([row(),row("espn-2",pid="2")])
  self.assertEqual(len(c),2);self.assertEqual([i for i,r in g.l15_rows(c)],[1,1])
 def test_same_native_same_day(self):
  c,u=g.split_rows([row(),row("espn-2"),row("espn-3",day="2026-09-29")])
  self.assertEqual(c,[]);self.assertEqual(len(u),3)
 def test_duplicate(self):
  c,u=g.split_rows([row(),row()]);self.assertEqual(len(c),1)
  c,u=g.split_rows([row(),row(shots=3)]);self.assertEqual(c,[]);self.assertEqual(len(u),2)
 def test_l15(self):
  c,u=g.split_rows([row(f"espn-{i}",day=f"2026-10-{i:02}") for i in range(1,21)]+[row("espn-21",day="2026-11-01",minutes=0)])
  self.assertEqual(len(g.l15_rows(c)),15);self.assertEqual(g.l15_rows(c)[0][1]["match_id"],"espn-20")
 def test_bad(self):
  for kw in [dict(shots_on=3),dict(minutes=None),dict(tackles=-1),dict(shots=True),dict(team=None)]:
   c,u=g.split_rows([row(**kw)]);self.assertEqual(c,[]);self.assertEqual(len(u),1)
 def test_apif(self):
  donor=dict(fixture_id=1,player_id=1,match_date="2026-10-01",player_name="A B",team="T",minutes=90,tackles=4)
  idx=g.apif_index([donor]);r=row("apif:1",source="apif")
  self.assertEqual(g._exact_apif(r,idx),donor);self.assertIsNone(g._exact_apif(row(),idx))
  for change in [dict(fixture_id=2),dict(player_id=2),dict(team="U"),dict(minutes=80),dict(shots=3),dict(tackles=True)]:
   self.assertIsNone(g._exact_apif(r,g.apif_index([{**donor,**change}])))
  self.assertEqual(g.apif_index([donor,donor]),{})
 def test_zero_missing(self):
  c,_=g.split_rows([row()]);by={r["statistik"]:r for r in g.long_rows(g.l15_rows(c))}
  self.assertEqual(by["fouls_drawn"]["wert"],0);self.assertEqual(by["tackles"]["wert"],"")
 def test_fplci_season(self):
  c,u=g.split_rows([row("25-26-prem-a-vs-b",day="2026-05-01",source="fplci"),row("26-27-prem-a-vs-b",source="fplci")])
  self.assertEqual([i for i,r in g.l15_rows(c)],[1,1])
 def test_paging(self):
  class Response:
   status_code=206
   def __init__(self,part,cr): self.part=part;self.headers={"Content-Range":cr}
   def json(self):return self.part
  data=[dict(match_id="espn-1",player_id=i) for i in range(1,1502)]
  def simulate(cap,mut=None):
   calls=[]
   def fake_get(url,headers,timeout,params):
    off=int(params["offset"]);limit=int(params["limit"]);exact=headers.get("Prefer")=="count=exact";calls.append((off,exact))
    effective_cap=cap[len(calls)-1] if isinstance(cap,list) else cap
    part=data[off:off+min(limit,effective_cap)]
    cr=f"{off}-{off+len(part)-1}/{len(data) if exact else '*'}"
    if mut: part,cr=mut(off,part,cr)
    return Response(part,cr)
   fake=types.ModuleType("requests");fake.get=fake_get
   from unittest.mock import patch
   patcher=patch.dict(sys.modules,{"requests":fake});patcher.start();self.addCleanup(patcher.stop)
   return calls
  calls=simulate(500);self.assertEqual(len(g.fetch_all()),1501);self.assertEqual([o for o,_ in calls],[0,500,1000,1500])
  self.assertTrue(calls[0][1] and calls[-1][1])
  calls=simulate([500,1000,1000]);self.assertEqual(len(g.fetch_all()),1501)
  self.assertEqual([o for o,_ in calls],[0,500,1500]);self.assertTrue(calls[-1][1])
  simulate(500,lambda off,p,cr:(p,"bad" if off else cr))
  with self.assertRaises(RuntimeError):g.fetch_all()
  simulate(500,lambda off,p,cr:([data[0]]+p[1:] if off else p,cr))
  with self.assertRaises(RuntimeError):g.fetch_all()
class Extra(unittest.TestCase):
 def test_unknown_source_bad_fixture_does_not_veto_other_namespace(self):
  fpl=row("26-27-prem-a-vs-b",source="fplci")
  unknown=row("espn-1",source=None)
  c,u=g.split_rows([fpl,unknown])
  self.assertEqual(len(c),1)
  self.assertEqual(c[0]["source"],"fplci")
  self.assertEqual(len(u),1)
  c,u=g.split_rows([fpl,row("apif:x",source="")])
  self.assertEqual(len(c),1)
  self.assertEqual(len(u),1)
  c,u=g.split_rows([fpl,row("26-27-community-shield-a-vs-b",source=None)])
  self.assertEqual(c,[])
  self.assertEqual(len(u),2)
  c,u=g.split_rows([fpl,row("espn-1",source="fplci")])
  self.assertEqual(c,[])
  self.assertEqual(len(u),2)
 def test_distinct_fixture_dates_block_all_affected_cohorts(self):
  c,u=g.split_rows([row(),row(pid="2",day="2026-10-02")])
  self.assertEqual(c,[])
  self.assertEqual(len(u),2)
 def test_observed_profiles_are_not_merged_or_counted_as_full_window(self):
  c,u=g.split_rows([row(f"espn-{i}",day=f"2026-10-{i:02}",pid=pid) for pid in ("1","2") for i in range(1,9)])
  self.assertEqual(g.observed_cohort_counts(g.l15_rows(c)),{"espn":{"observed_cohorts":2,"window_filled":0,"window_underfilled":2}})
 def test_summary(self):
  c,u=g.split_rows([row(),row("apif:1",source="apif")]);d=g.summarize(list(g.long_rows(g.l15_rows(c))))
  self.assertEqual({k[2] for k in d},{"espn","apif"})
 def test_main_no_csv_on_fetch_failure(self):
  from unittest.mock import patch
  with patch.object(g,"fetch_all",side_effect=RuntimeError("incomplete")), patch.object(g.os,"makedirs"),patch.object(g,"write_csv") as w:
   with self.assertRaises(RuntimeError):g.main()
   w.assert_not_called()
class Hardening(unittest.TestCase):
 def test_reused_output_dir_rejected_before_fetch(self):
  from unittest.mock import patch
  with patch.object(g.os.path,"isdir",return_value=True),patch.object(g.os,"listdir",return_value=["old.csv"]),patch.object(g,"fetch_all") as f:
   with self.assertRaisesRegex(RuntimeError,"stale CSVs"):g.main()
   f.assert_not_called()
 def test_numeric_apif_group_order(self):
  class Resp:
   status_code=206
   headers={"Content-Range":"0-1/2"}
   def __init__(self,rows):self.rows=rows
   def json(self):return self.rows
  fake=types.ModuleType("requests")
  rows=[dict(fixture_id="2",player_id="9"),dict(fixture_id="10",player_id="1")]
  fake.get=lambda *a,**k:Resp(rows)
  from unittest.mock import patch
  patcher=patch.dict(sys.modules,{"requests":fake});patcher.start();self.addCleanup(patcher.stop)
  self.assertEqual(len(g.fetch_apif()),2)
  rows.reverse()
  with self.assertRaises(RuntimeError):g.fetch_apif()
class FileCoverage(unittest.TestCase):
 def test_file_and_summary(self):
  import csv,os,tempfile
  with tempfile.TemporaryDirectory() as d:
   g.main(rows=[row(),row("espn-2",pid="2",league="La Liga"),
                row("apif:1",source="apif",league="L")],outdir=d,apif_rows=[])
   self.assertTrue(os.path.exists(os.path.join(d,"liga_l.csv")))
   self.assertTrue(os.path.exists(os.path.join(d,"liga_la_liga.csv")))
   with open(os.path.join(d,"uebersicht.csv"),encoding="utf-8") as f:
    rows=list(csv.DictReader(f))
   self.assertEqual({r["historienquelle"] for r in rows},{"espn","apif"})
   self.assertTrue(any(r["statistik"]=="tackles" and r["offen"]=="1" for r in rows))
 def test_season_label(self):
  self.assertEqual(g.season_of("2026-12-01"),"2026/27")
  self.assertEqual(g.season_of("2026-03-01"),"2025/26")
if __name__=="__main__":
 unittest.main(verbosity=2)
