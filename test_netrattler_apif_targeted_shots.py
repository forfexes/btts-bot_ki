"""Offline integration test of the exact history quota guard and targeted repair."""
import datetime as dt, copy, os
from unittest.mock import Mock, patch
import netrattler_apif_targeted_shots as T, netrattler_apif_history as H
TODAY=dt.date(2026,12,30); DAY="2026-12-27"
IDS=(1,2,3,4)
def fixture(fid):
 return {"fixture":{"id":fid,"date":DAY+"T19:00:00+00:00","status":{"short":"FT"}},"league":{"id":39},"teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}}}
def blocks():
 return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+i,"name":f"Player {i}"},"statistics":[{"games":{"minutes":90},"shots":{"total":0,"on":0}}]} for i in range(11)]} for tid in (10,20)]
def inventory(fid):
 n=14 if fid!=4 else 13
 players=[(1000+i,"Home",i) for i in range(11)]+[(2000+i,"Away",i) for i in range(n-11)]
 return [{"fixture_id":fid,"player_id":pid,"league_id":39,"match_date":DAY,"team":team,"player_name":f"Player {i}","minutes":90,"shots_on":0,"shots":None} for pid,team,i in players]
def response(body,remaining=74000,code=200,ch=None):
 headers={"x-ratelimit-requests-limit":"75000","x-ratelimit-requests-remaining":str(remaining),"x-ratelimit-limit":"450","x-ratelimit-remaining":"449"}
 if ch is not None:headers["Content-Range"]=ch
 return Mock(status_code=code,ok=code==200,json=lambda:copy.deepcopy(body),headers=headers)
class Session:
 def __init__(self,mode):
  self.cookies=Mock();self.calls=[];self.mode=mode;self.closed=False
 def get(self,url,headers,params,timeout,allow_redirects):
  assert not allow_redirects and timeout==H.HistoryQuotaGuard.TIMEOUT
  p=url.split("v3.football.api-sports.io")[1];self.calls.append(p)
  if p=="/status":
   left=10000 if self.mode=="reserve" else 74000
   return response({"get":"status","errors":[],"response":{"subscription":{"active":True},"requests":{"current":75000-left,"limit_day":75000}}},left)
  n=len(self.calls)
  remaining=74000-(n-1)
  if self.mode=="counter" and n==4:remaining=74000
  if self.mode=="equal" and n==3:remaining=73999
  if p=="/fixtures":
   rows=[fixture(params["id"])]; key="id"
  else:
   rows=blocks();key="fixture"
   if self.mode=="null":rows[0]["players"][0]["statistics"][0]["shots"]["total"]=None
   if self.mode=="name":rows[0]["players"][0]["player"]["name"]="Conflict"
   if self.mode=="bad_teams": rows=rows[:1]
  return response({"get":p[1:],"response":rows,"errors":[],"parameters":{key:str(params[key])},"results":len(rows),"paging":{"current":1,"total":1}},remaining)
 def close(self):self.closed=True
def run(mode="ok",apply=True,ids=IDS):
 session=Session(mode); writes=[]
 def dbget(url,headers,params,timeout):
  assert url.endswith("/apif_player_match")
  fid=int(params["fixture_id"].split(".")[1])
  rows=inventory(fid)
  ch=f"0-{len(rows)-1}/{len(rows)}"
  if mode=="truncated":ch=f"0-{len(rows)-1}/{len(rows)+1}"
  if mode=="duplicate":rows[-1]=rows[0]
  return response(rows,ch=ch)
 def dbpatch(url,headers,params,json,timeout):
  assert params["shots"]=="is.null" and json=={"shots":0}
  fid=int(params["fixture_id"].split(".")[1]);pid=int(params["player_id"].split(".")[1])
  row=next(r for r in inventory(fid) if r["player_id"]==pid)
  assert params["player_name"]=="eq."+row["player_name"]
  writes.append((fid,pid))
  if mode=="race":return response([])
  return response([dict(row,shots=0)])
 env={"SUPABASE_URL":"https://offline.invalid","SUPABASE_KEY":"offline","API_FOOTBALL_KEYS":"first,second"}
 with patch.dict(os.environ,env,clear=True),patch.object(T.requests,"get",dbget),patch.object(T.requests,"patch",dbpatch),patch.object(H.requests,"post",return_value=response({"mb":100})),patch.object(H.requests,"Session",return_value=session):
  try:r=T.run(ids,apply,TODAY);error=None
  except (ValueError,H.HistoryQuotaPaused) as e:r=None;error=str(e)
 return r,error,session,writes
def test_targeted_end_to_end():
    assert T.fixture_ids("1, 2,3,4")==IDS
    for raw in ["","1,1","0","-1","1,2,3,4,5","1;2","true","1,,2"]:
     try:T.fixture_ids(raw)
     except ValueError:pass
     else:raise AssertionError(raw)
    r,e,s,w=run("ok",False)
    assert (r,e,s.calls,w)==(0,None,[],[])
    r,e,s,w=run()
    assert r==55 and e is None and len(w)==55 and len(s.calls)==9 and s.closed,(r,e,s.calls,len(w))
    for mode in ["reserve","counter","equal","truncated","duplicate"]:
     r,e,s,w=run(mode)
     assert r is None and e and not w,(mode,r,e,s.calls,w)
     if mode in ("truncated","duplicate"):assert not s.calls
     if mode=="reserve":assert s.calls==["/status"]
     if mode in ("counter","equal"):assert "quota_changed_reset_or_stale" in e
    for mode,expected in [("null",51),("name",51),("bad_teams",0),("race",0)]:
     r,e,s,w=run(mode)
     assert r==expected and e is None,(mode,r,e,s.calls,w)
     if mode=="race":assert len(w)==55
    print("PASS: exact 55-row 4-fixture cohort, 9 total provider attempts incl status, dry-run no provider, strict counter equal/increase, reserve, truncated, duplicate, zero/NULL/name/team, and CAS lost race.")


if __name__ == "__main__":
    test_targeted_end_to_end()
