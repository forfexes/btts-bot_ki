from copy import deepcopy
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import json
from hashlib import sha256
from netrattler_private_storage_repair_worker import run_once,safe_path,RequestsIO
from test_netrattler_private_oneshot_draft import package
def sha(b):return sha256(b).hexdigest()
class Fake:
    def __init__(self,mode):
        self.mode=mode;self.plan,self.original,self.preview=package()
        self.claim=False;self.storage_claim=False;self.edits=0;self.ack=False;self.commits=0
        self.state=deepcopy(self.plan["expected"])
        self.env={"GITHUB_SHA":"a"*40,"TELEGRAM_GROUP_BTTS":self.plan["proposal"]["chat_id"],
                  "GITHUB_REPOSITORY_OWNER":"synthetic-owner","GITHUB_ACTOR":"synthetic-owner",
                  "GITHUB_TRIGGERING_ACTOR":"synthetic-owner","GITHUB_RUN_ATTEMPT":"1",
                  "GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"workflow_dispatch"}
        self.snapshot_reads=0;self.writer_checks=0
        m={"kind":"reviewed-btts-original-card-only-v1","nonce":str(uuid4()),
           "expires_utc":(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),"reviewed_head":"a"*40,
           "all_writer_exclusion_reviewed":True,"writer_window_started_utc":(datetime.now(timezone.utc)-timedelta(seconds=2)).isoformat(),
           "original_observed_utc":(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(),"plan":self.plan,
           "objects":{"original":{"path":"synthetic/original.jpg","sha256":sha(self.original)},
                      "preview":{"path":"synthetic/preview.png","sha256":sha(self.preview)}}}
        if mode=="wrong_head":m["reviewed_head"]="b"*40
        if mode=="unknown_writer":m["all_writer_exclusion_reviewed"]=False
        if mode=="expired":m["expires_utc"]="2000-01-01T00:00:00Z"
        if mode=="stale_original":m["original_observed_utc"]="2000-01-01T00:00:00Z"
        if mode=="future_window":m["writer_window_started_utc"]="2099-01-01T00:00:00Z"
        raw=json.dumps(m).encode()
        self.paths={"synthetic/plan.json":raw,"synthetic/original.jpg":self.original,"synthetic/preview.png":self.preview}
        self.env["NETRATTLER_PRIVATE_REPAIR_PLAN"]=json.dumps({"path":"synthetic/plan.json","sha256":sha(raw)})
        if mode=="bad_manifest":self.paths["synthetic/plan.json"]+=b"x"
        if mode=="bad_preview":self.paths["synthetic/preview.png"]+=b"x"
        if mode=="wrong_destination":self.env["TELEGRAM_GROUP_BTTS"]="-123"
        if mode=="not_owner":self.env["GITHUB_ACTOR"]="other"
        if mode=="not_trigger_owner":self.env["GITHUB_TRIGGERING_ACTOR"]="other"
        if mode=="rerun":self.env["GITHUB_RUN_ATTEMPT"]="2"
    def private_object(self,path,cap):
        assert len(self.paths[path])<=cap;return self.paths[path]
    def writer_exclusion(self):
        self.writer_checks+=1
        return not (self.mode=="preclaim_writer" and self.writer_checks==2 or self.mode=="writer_active" or self.mode=="writer_after_claim" and self.claim or self.mode=="writer_after_ack" and self.ack)
    def create_target_claim(self,proposal,plan_sha,nonce):
        if self.storage_claim or self.mode=="storage_duplicate":return False
        self.storage_claim=True;self.claim=True
        if self.mode=="storage_ambiguous":return False
        return True
    def read_snapshot(self,expected):
        out=deepcopy(self.state);self.snapshot_reads+=1
        if (self.mode=="preclaim_changed" and self.snapshot_reads==2) or self.mode=="snapshot_changed" or (self.mode=="claimed_snapshot_changed" and self.claim) or (self.mode=="ack_snapshot_changed" and self.ack) or (self.mode=="db_readback_fail" and self.commits):
            out["tip"]["unverified"]=True
        return out
    def check_card_cas_filter(self,expected):
        return self.mode!="bad_cas_filter"
    def append_ack(self,p,plan_sha,nonce,verified):
        assert self.claim and self.edits==1
        if self.mode=="ack_store_fail":return False
        self.ack=True;return True
    def patch_card_only(self,expected,proposal):
        assert self.ack
        if self.mode=="cas_fail":return False
        assert self.state==expected
        self.state["card"]["result"]={"marks":{"0":"loss"},"ft":"0-2","ht":""};self.commits+=1;return True
    def edit_original(self,p,png):
        assert self.claim and self.edits==0 and png==self.preview
        self.edits+=1
        if self.mode=="timeout":raise TimeoutError()
        if self.mode=="429":return {"ok":False,"error_code":429}
        return {"ok":True,"result":{"chat":{"id":int(p["chat_id"])},"message_id":p["message_id"]+(self.mode=="wrong_ack"),
             "caption":"@prophunter","photo":[{"file_id":"synthetic","file_unique_id":"synthetic_u","width":727,"height":800}]}}
    def exact_photo_readback(self,ack,preview):
        return None if self.mode=="recompressed" else "1"*64
cases=[
("ok","card_only_confirmed",1,1),("not_owner","owner_dispatch_required",0,0),("not_trigger_owner","owner_dispatch_required",0,0),("rerun","owner_dispatch_required",0,0),("preclaim_changed","preclaim_snapshot_changed",0,0),("preclaim_writer","preclaim_writer_exclusion_unverified",0,0),("bad_manifest","private_plan_hash_mismatch",0,0),
("bad_preview","private_asset_hash_mismatch",0,0),("wrong_head","preflight_blocked",0,0),
("unknown_writer","preflight_blocked",0,0),("expired","preflight_blocked",0,0),("stale_original","preflight_blocked",0,0),("future_window","preflight_blocked",0,0),
("wrong_destination","original_group_mismatch",0,0),("writer_active","writer_exclusion_unverified",0,0),
("writer_after_claim","claimed_writer_exclusion_unverified",0,0),("snapshot_changed","snapshot_changed",0,0),("claimed_snapshot_changed","claimed_snapshot_changed",0,0),("ack_snapshot_changed","ack_snapshot_changed",1,0),("bad_cas_filter","card_cas_filter_unverified",0,0),("storage_duplicate","storage_claim_unavailable",0,0),("storage_ambiguous","storage_claim_unavailable",0,0),
("timeout","consumed_unknown",1,0),("429","consumed_ack_unverified",1,0),("wrong_ack","consumed_ack_unverified",1,0),
("ack_store_fail","consumed_receipt_unavailable",1,0),("recompressed","acknowledged_photo_readback_needs_review",1,0),
("writer_after_ack","ack_writer_exclusion_unverified",1,0),("cas_fail","ack_card_cas_failed",1,0),
("db_readback_fail","ack_card_readback_mismatch",1,1)]
for mode,want,edits,commits in cases:
    io=Fake(mode);assert run_once(io,io.env,apply=True)==want,(mode,want)
    assert io.edits==edits and io.commits==commits
    assert io.state["tip"]==io.plan["expected"]["tip"] and io.state["settlements"]==io.plan["expected"]["settlements"]
    if io.storage_claim:run_once(io,io.env,apply=True);assert io.edits==edits
io=Fake("ok");assert run_once(io,io.env,apply=False)=="validated_no_mutations" and not io.claim and not io.edits
for path in ("../x","a/../x","/x","a%2fx","a//b","https://evil","a\\b"):
    try:safe_path(path)
    except ValueError:pass
    else:raise AssertionError("unsafe path accepted")
from PIL import Image
from io import BytesIO
im=Image.new("RGB",(727,800),"navy");p=BytesIO();im.save(p,format="PNG");png=p.getvalue()
wrong=Image.new("RGB",(727,800),"red");q=BytesIO();wrong.save(q,format="PNG")
class Readback:
    exact_photo_readback=RequestsIO.exact_photo_readback
    token="synthetic"
    def _json(self,*a,**k):return {"ok":True,"result":{"file_path":"photos/example.png","file_id":self.file_id,"file_unique_id":self.file_unique_id}}
    def _download(self,*a,**k):return self.data
r=Readback();r.data=png;r.file_id="synthetic";r.file_unique_id="unique"
ack={"photo":[{"file_id":"synthetic","file_unique_id":"unique","width":727,"height":800}]}
assert r.exact_photo_readback(ack,png)==sha(png)
r.data=q.getvalue();assert r.exact_photo_readback(ack,png) is None
r.data=png;r.file_id="wrong";assert r.exact_photo_readback(ack,png) is None
r.file_id="synthetic";r.file_unique_id="wrong";assert r.exact_photo_readback(ack,png) is None
r.file_unique_id=None;assert r.exact_photo_readback(ack,png) is None
# Actual create-only Storage adapter, documented HTTP400/statusCode409 & ambiguity.
class ClaimMock:
    create_target_claim=RequestsIO.create_target_claim
    _create_private_object=RequestsIO._create_private_object
    sb="https://synthetic.supabase.co"
    sb_headers={"apikey":"test","Authorization":"Bearer test"}
    def __init__(self,status=200,ambiguous=False,mismatch=False):
        self.session=self;self.status=status;self.ambiguous=ambiguous;self.mismatch=mismatch;self.calls=[]
    def post(self,url,headers,data,**kw):
        assert headers["x-upsert"]=="false" and kw["allow_redirects"] is False
        self.calls.append((url,data));self.status_code=self.status
        return self
    def json(self):
        if self.status==400:return {"statusCode":"409","message":"The resource already exists"}
        return {"Key":"wrong" if self.ambiguous else self.calls[-1][0].split("/object/",1)[1]}
    def private_object(self,path,cap):
        return b"x" if self.mismatch else self.calls[-1][1]
prop={"chat_id":"-100123","message_id":10};nonce=str(uuid4())
m=ClaimMock();assert m.create_target_claim(prop,"1"*64,nonce)
n=ClaimMock();assert n.create_target_claim(prop,"2"*64,str(uuid4()))
assert m.calls[0][0]==n.calls[0][0] # target invariant across different plan/nonce
for c in (ClaimMock(400),ClaimMock(429),ClaimMock(200,True),ClaimMock(200,mismatch=True)):
    assert c.create_target_claim(prop,"1"*64,nonce) is False and len(c.calls)==1
from netrattler_private_storage_repair_worker import card_result
class RestMock:
    card_filters=RequestsIO.card_filters
    check_card_cas_filter=RequestsIO.check_card_cas_filter
    patch_card_only=RequestsIO.patch_card_only
    sb="https://synthetic.supabase.co"
    sb_headers={"Authorization":"Bearer test"}
    def __init__(self):
        self.calls=[];self.mode="ok"
        self.card={"card_id":"synthetic","chat_id":"-100123","message_id":10,"match":"A vs B","match_key":"a:b","card_date":"2026-01-01","entries":[["btts",{"tip":"YES"}]],"result":None,"created_at":"2026-01-01T00:00:00+00:00","updated_at":"2026-01-01T00:00:00+00:00"}
    def _json(self,method,url,**kwargs):
        assert url.endswith("/rest/v1/netrattler_match_cards")
        self.calls.append((method,kwargs))
        f=kwargs["params"]
        if method=="GET":
            if f["entries"]=="eq.[]" or f["result"]=="eq.{}":return [] if self.mode!="bad_filter" else [self.card]
            return [self.card]
        assert method=="PATCH" and set(kwargs["json"])=={"result"}
        assert f==self.card_filters(self.card) and len(f)==10 and f["result"]=="is.null"
        assert kwargs["headers"]["Prefer"]=="return=representation"
        assert kwargs["json"]["result"]=={"marks":{"0":"loss"},"ft":"0-2","ht":""}
        if self.mode=="empty":return []
        row={**self.card,**kwargs["json"]}
        if self.mode=="wrong":row["result"]={}
        return [row,row] if self.mode=="duplicate" else [row]
r=RestMock();expected={"card":r.card};proposal={"home_score":0,"away_score":2}
assert r.check_card_cas_filter(expected) and len(r.calls)==3
assert r.patch_card_only(expected,proposal)
for mode in ("empty","wrong","duplicate"):
    r.mode=mode;assert not r.patch_card_only(expected,proposal)
r.mode="bad_filter";assert not r.check_card_cas_filter(expected)
# Actual writer gate, simulated reviewed checked-out files and GitHub run list.
from unittest.mock import patch
from types import SimpleNamespace
from netrattler_private_storage_repair_worker import TIP_WORKFLOW
class WriterMock:
    writer_exclusion=RequestsIO.writer_exclusion
    def __init__(self):
        self.env={**Fake("ok").env,"NETRATTLER_PRIVATE_REPAIR_WINDOW":"true",
                  "TELEGRAM_GROUP_BTTS":"-100123","TELEGRAM_GROUP_LATE_GOALS":"-100124",
                  "TELEGRAM_GROUP_CORNERS":"-100125","GITHUB_REPOSITORY":"synthetic-owner/demo",
                  "GITHUB_TOKEN":"synthetic","GITHUB_RUN_ID":"1"}
        self.active=[]
        self.files={TIP_WORKFLOW:"!(vars.NETRATTLER_PRIVATE_REPAIR_WINDOW == 'true' && github.event_name == 'workflow_dispatch' && (inputs.mode == 'settlement' || inputs.mode == 'both'))",
          ".github/workflows/netrattler_clv.yml":"if: ${{ vars.NETRATTLER_PRIVATE_REPAIR_WINDOW != 'true' }}",
          ".github/workflows/netrattler_ai_master_v35.yml":"if: ${{ vars.NETRATTLER_PRIVATE_REPAIR_WINDOW != 'true' }}\nif: ${{ false }} # PAUSED: no AI tip Telegram dispatch until original cards approved",
          ".github/workflows/netrattler_delete_old_cards.yml":"if: ${{ false }} # PAUSED: preserve existing Telegram cards during design QA",
          ".github/workflows/netrattler_tg_cleanup.yml":"if: ${{ false }} # PAUSED: do not alter Telegram messages during design QA"}
    def _json(self,method,url,**kwargs):
        assert method=="GET" and url.startswith("https://api.github.com/")
        return {"total_count":len(self.active),"workflow_runs":self.active}
    def check(self):
        with patch("netrattler_private_storage_repair_worker.Path",side_effect=lambda name:SimpleNamespace(read_text=lambda:self.files[name])):
            return self.writer_exclusion()
m=WriterMock();assert m.check()
for path in m.files:
    s=m.files[path];m.files[path]="unverified";assert not m.check();m.files[path]=s
for path,event in (("netrattler_ai_master_v35.yml","workflow_dispatch"),("netrattler_delete_old_cards.yml","workflow_dispatch"),("netrattler_tg_cleanup.yml","workflow_dispatch"),("netrattler_clv.yml","workflow_dispatch"),("netrattler_settlement_v16_final.yml","schedule"),("btts_tips.yml","workflow_dispatch")):
    m.active=[{"id":2,"path":".github/workflows/"+path,"event":event}]
    assert not m.check()
m.active=[];m.env["TELEGRAM_GROUP_CORNERS"]=m.env["TELEGRAM_GROUP_BTTS"];assert not m.check()
m.env["TELEGRAM_GROUP_CORNERS"]="";m.env["TELEGRAM_GROUP_HZ_LIVE"]="-100125";assert m.check()
m.env["TELEGRAM_GROUP_CORNERS"]="-100125";assert m.check()
m.env["TELEGRAM_GROUP_HZ_LIVE"]="-100126";assert not m.check()
m.env["TELEGRAM_GROUP_CORNERS"]="";m.env["TELEGRAM_GROUP_HZ_LIVE"]=m.env["TELEGRAM_GROUP_BTTS"];assert not m.check()
print("Private Storage one-shot synthetic:",len(cases)+42,"checks passed")
