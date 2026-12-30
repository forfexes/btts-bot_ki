from copy import deepcopy
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import json
from hashlib import sha256
from netrattler_private_storage_repair_worker import run_once,safe_path,RequestsIO,exact_card_row,exact_snapshot
from netrattler_private_oneshot_draft import digest,exact
from test_netrattler_private_oneshot_draft import package
def sha(b):return sha256(b).hexdigest()
class Fake:
    def __init__(self,mode,score=(0,2)):
        self.mode=mode;self.plan,self.original,self.preview=package(score)
        self.want_card_result={"marks":{"0":"win" if score[0]>0 and score[1]>0 else "loss"},"ft":f"{score[0]}-{score[1]}","ht":""}
        self.claim=False;self.storage_claim=False;self.edits=0;self.ack=False;self.commits=0
        self.plan["expected"]["card"]["entries"][0][1].update(probability=62,units=2)
        self.plan["snapshot_sha256"]=digest(self.plan["expected"])
        self.state=deepcopy(self.plan["expected"])
        if mode.startswith("numeric_"):
            self.state["card"]["entries"][0][1].update(probability=62.0,units=2.0)
        self.env={"GITHUB_SHA":"a"*40,"TELEGRAM_GROUP_BTTS":self.plan["proposal"]["chat_id"],
                  "GITHUB_REPOSITORY_OWNER":"synthetic-owner","GITHUB_ACTOR":"synthetic-owner",
                  "GITHUB_TRIGGERING_ACTOR":"synthetic-owner","GITHUB_RUN_ATTEMPT":"1",
                  "GITHUB_REF":"refs/heads/main","GITHUB_EVENT_NAME":"workflow_dispatch"}
        self.snapshot_reads=0;self.writer_checks=0;self.private_reads=0;self.claim_activation=None;self.ack_activation=None
        # The private upload is deliberately older than five hours; the
        # encrypted pointer alone supplies the fresh short owner window.
        m={"kind":"reviewed-btts-original-card-only-v1","nonce":str(uuid4()),
           "expires_utc":"2000-01-01T00:15:00Z","reviewed_head":"b"*40,
           "all_writer_exclusion_reviewed":True,"writer_window_started_utc":"2000-01-01T00:00:00Z",
           "original_observed_utc":"2000-01-01T00:01:00Z","plan":self.plan,
           "objects":{"original":{"path":"synthetic/original.jpg","sha256":sha(self.original)},
                      "preview":{"path":"synthetic/preview.png","sha256":sha(self.preview)}}}
        if mode=="new_static":
            m={"kind":m["kind"],"static_version":2,"prepared_head":m["reviewed_head"],"plan":m["plan"],"objects":m["objects"]}
        if mode=="bad_legacy_timestamp":m["expires_utc"]="malformed"
        if mode=="bad_static_asset_binding":m["objects"]["preview"]["sha256"]="0"*64
        raw=json.dumps(m).encode()
        if mode=="duplicate_static_key":raw=raw[:-1]+b',"kind":"reviewed-btts-original-card-only-v1"}'
        self.paths={"synthetic/plan.json":raw,"synthetic/original.jpg":self.original,"synthetic/preview.png":self.preview}
        now=datetime.now(timezone.utc)
        activation={"kind":"reviewed-btts-original-activation-v2","static_sha256":sha(raw),
           "static_prepared_head":"b"*40,"reviewed_head":"a"*40,"nonce":str(uuid4()),
           "expires_utc":(now+timedelta(minutes=5)).isoformat(),
           "all_writer_exclusion_reviewed":True,"writer_window_started_utc":(now-timedelta(seconds=2)).isoformat(),
           "original_observed_utc":(now-timedelta(seconds=1)).isoformat(),
           "original_sha256":sha(self.original),"preview_sha256":sha(self.preview),
           "snapshot_sha256":self.plan["snapshot_sha256"]}
        if mode=="wrong_head":activation["reviewed_head"]="c"*40
        if mode=="prepared_is_not_current":activation["reviewed_head"]="b"*40
        if mode=="wrong_prepared_head":activation["static_prepared_head"]="c"*40
        if mode=="wrong_static_digest":activation["static_sha256"]="0"*64
        if mode=="unknown_writer":activation["all_writer_exclusion_reviewed"]=False
        if mode=="expired":activation["expires_utc"]="2000-01-01T00:00:00Z"
        if mode=="stale_original":activation["original_observed_utc"]="2000-01-01T00:00:00Z"
        if mode=="future_window":activation["writer_window_started_utc"]="2099-01-01T00:00:00Z"
        if mode=="long_activation":activation["expires_utc"]=(now+timedelta(minutes=16)).isoformat()
        if mode=="original_digest_changed":activation["original_sha256"]="0"*64
        if mode=="preview_digest_changed":activation["preview_sha256"]="0"*64
        if mode=="snapshot_digest_changed":activation["snapshot_sha256"]="0"*64
        if mode=="activation_target_override":activation["message_id"]=99
        if mode=="activation_nonce_bad":activation["nonce"]="not-uuid"
        if mode=="activation_nonce_v1":activation["nonce"]="f47ac10b-58cc-11cf-a447-001122334455"
        if mode=="activation_null":activation=None
        p={"path":"synthetic/plan.json","sha256":sha(raw)}
        if mode not in ("no_activation","static_dry"):p["activation"]=activation
        pointer_text=json.dumps(p)
        if mode=="duplicate_pointer_key":pointer_text=pointer_text[:-1]+',"sha256":"'+sha(raw)+'"}'
        self.env["NETRATTLER_PRIVATE_REPAIR_PLAN"]=pointer_text
        if mode=="bad_manifest":self.paths["synthetic/plan.json"]+=b"x"
        if mode=="bad_preview":self.paths["synthetic/preview.png"]+=b"x"
        if mode=="wrong_destination":self.env["TELEGRAM_GROUP_BTTS"]="-123"
        if mode=="not_owner":self.env["GITHUB_ACTOR"]="other"
        if mode=="not_trigger_owner":self.env["GITHUB_TRIGGERING_ACTOR"]="other"
        if mode=="rerun":self.env["GITHUB_RUN_ATTEMPT"]="2"
    def private_object(self,path,cap):
        self.private_reads+=1
        assert len(self.paths[path])<=cap;return self.paths[path]
    def writer_exclusion(self):
        self.writer_checks+=1
        if self.mode=="expiry_before_claim" and self.writer_checks==2:SimulatedDatetime.shift=timedelta(minutes=16)
        if self.mode=="expiry_after_claim" and self.claim:SimulatedDatetime.shift=timedelta(minutes=16)
        if self.mode=="expiry_after_ack" and self.ack:SimulatedDatetime.shift=timedelta(minutes=16)
        return not (self.mode=="preclaim_writer" and self.writer_checks==2 or self.mode=="writer_active" or self.mode=="writer_after_claim" and self.claim or self.mode=="writer_after_ack" and self.ack)
    def create_target_claim(self,proposal,plan_sha,activation):
        if self.storage_claim or self.mode=="storage_duplicate":return False
        assert activation["static_sha256"]==plan_sha
        self.claim_activation=deepcopy(activation)
        self.storage_claim=True;self.claim=True
        if self.mode=="storage_exception_after_claim":raise TimeoutError()
        if self.mode=="storage_ambiguous":return False
        return True
    def read_snapshot(self,expected):
        out=deepcopy(self.state);self.snapshot_reads+=1
        if (self.mode=="preclaim_changed" and self.snapshot_reads==2) or self.mode=="snapshot_changed" or (self.mode=="claimed_snapshot_changed" and self.claim) or (self.mode=="ack_snapshot_changed" and self.ack) or (self.mode=="db_readback_fail" and self.commits):
            out["tip"]["unverified"]=True
        if self.mode=="numeric_initial_value" and self.snapshot_reads==1:out["card"]["entries"][0][1]["probability"]=63.0
        if self.mode=="numeric_preclaim_value" and self.snapshot_reads==2:out["card"]["entries"][0][1]["probability"]=63.0
        if self.mode=="numeric_preclaim_source" and self.snapshot_reads==2:out["tip"]["id"]=float(out["tip"]["id"])
        if self.mode=="numeric_claimed_finance" and self.claim:out["settlements"][0]["stake"]=float(out["settlements"][0]["stake"])
        if self.mode=="numeric_claimed_units" and self.claim:out["card"]["entries"][0][1]["units"]=2.25
        if self.mode=="numeric_ack_receipt" and self.ack:out["settlements"][0]["raw"]["telegram_edit_ok"]=True
        if self.mode=="numeric_ack_other_entry" and self.ack:out["card"]["entries"][0][1]["odds"]=1.742
        if self.mode=="numeric_final_receipt" and self.commits:out["settlements"][0]["raw"]["telegram_edit_ok"]=True
        if self.mode=="numeric_final_result" and self.commits:out["card"]["result"]["ft"]="9-9"
        return out
    def check_card_cas_filter(self,expected):
        return self.mode!="bad_cas_filter"
    def append_ack(self,p,plan_sha,activation,verified):
        assert self.claim and self.edits==1 and activation==self.claim_activation and activation["static_sha256"]==plan_sha
        self.ack_activation=deepcopy(activation)
        if self.mode=="ack_store_fail":return False
        self.ack=True;return True
    def patch_card_only(self,expected,proposal):
        assert self.ack
        if self.mode=="cas_fail":return False
        assert self.state==expected
        self.state["card"]["result"]=deepcopy(self.want_card_result);self.commits+=1;return True
    def edit_original(self,p,png):
        assert self.claim and self.edits==0 and png==self.preview
        self.edits+=1
        if self.mode=="timeout":raise TimeoutError()
        if self.mode=="429":return {"ok":False,"error_code":429}
        return {"ok":True,"result":{"chat":{"id":int(p["chat_id"])},"message_id":p["message_id"]+(self.mode=="wrong_ack"),
             "caption":"@prophunter","photo":[{"file_id":"synthetic","file_unique_id":"synthetic_u","width":727,"height":800}]}}
    def exact_photo_readback(self,ack,preview):
        return None if self.mode=="recompressed" else "1"*64
from unittest.mock import patch
class SimulatedDatetime(datetime):
    shift=timedelta(0)
    @classmethod
    def now(cls,tz=None):return datetime.now(tz)+cls.shift
cases=[
("ok","card_only_confirmed",1,1),("numeric_lexemes","card_only_confirmed",1,1),("numeric_initial_value","snapshot_changed",0,0),("numeric_preclaim_value","preclaim_snapshot_changed",0,0),("numeric_preclaim_source","preclaim_snapshot_changed",0,0),("numeric_claimed_finance","claimed_snapshot_changed",0,0),("numeric_claimed_units","claimed_snapshot_changed",0,0),("numeric_ack_receipt","ack_snapshot_changed",1,0),("numeric_ack_other_entry","ack_snapshot_changed",1,0),("numeric_final_receipt","ack_card_readback_mismatch",1,1),("numeric_final_result","ack_card_readback_mismatch",1,1),("new_static","card_only_confirmed",1,1),("no_activation","fresh_activation_required",0,0),("prepared_is_not_current","preflight_blocked",0,0),("activation_nonce_v1","preflight_blocked",0,0),("storage_exception_after_claim","claim_attempt_unknown",0,0),("bad_legacy_timestamp","preflight_blocked",0,0),("bad_static_asset_binding","preflight_blocked",0,0),("duplicate_static_key","preflight_blocked",0,0),("duplicate_pointer_key","preflight_blocked",0,0),("wrong_prepared_head","preflight_blocked",0,0),("wrong_static_digest","preflight_blocked",0,0),("long_activation","preflight_blocked",0,0),("original_digest_changed","preflight_blocked",0,0),("preview_digest_changed","preflight_blocked",0,0),("snapshot_digest_changed","preflight_blocked",0,0),("activation_target_override","preflight_blocked",0,0),("activation_nonce_bad","preflight_blocked",0,0),("activation_null","preflight_blocked",0,0),("expiry_before_claim","activation_expired_before_claim",0,0),("expiry_after_claim","claimed_activation_expired",0,0),("expiry_after_ack","ack_activation_expired",1,0),("not_owner","owner_dispatch_required",0,0),("not_trigger_owner","owner_dispatch_required",0,0),("rerun","owner_dispatch_required",0,0),("preclaim_changed","preclaim_snapshot_changed",0,0),("preclaim_writer","preclaim_writer_exclusion_unverified",0,0),("bad_manifest","private_plan_hash_mismatch",0,0),
("bad_preview","private_asset_hash_mismatch",0,0),("wrong_head","preflight_blocked",0,0),
("unknown_writer","preflight_blocked",0,0),("expired","preflight_blocked",0,0),("stale_original","preflight_blocked",0,0),("future_window","preflight_blocked",0,0),
("wrong_destination","original_group_mismatch",0,0),("writer_active","writer_exclusion_unverified",0,0),
("writer_after_claim","claimed_writer_exclusion_unverified",0,0),("snapshot_changed","snapshot_changed",0,0),("claimed_snapshot_changed","claimed_snapshot_changed",0,0),("ack_snapshot_changed","ack_snapshot_changed",1,0),("bad_cas_filter","card_cas_filter_unverified",0,0),("storage_duplicate","claim_attempt_unknown",0,0),("storage_ambiguous","claim_attempt_unknown",0,0),
("timeout","consumed_unknown",1,0),("429","consumed_ack_unverified",1,0),("wrong_ack","consumed_ack_unverified",1,0),
("ack_store_fail","consumed_receipt_unavailable",1,0),("recompressed","acknowledged_photo_readback_needs_review",1,0),
("writer_after_ack","ack_writer_exclusion_unverified",1,0),("cas_fail","ack_card_cas_failed",1,0),
("db_readback_fail","ack_card_readback_mismatch",1,1)]
for score in ((0,2),(1,1)):
    for mode,want,edits,commits in cases:
        io=Fake(mode,score);SimulatedDatetime.shift=timedelta(0)
        with patch("netrattler_private_storage_repair_worker.datetime",SimulatedDatetime):
            assert run_once(io,io.env,apply=True)==want,(mode,want)
            assert io.edits==edits and io.commits==commits
            if commits: assert io.state["card"]["result"]==io.want_card_result
            assert io.state["tip"]==io.plan["expected"]["tip"] and io.state["settlements"]==io.plan["expected"]["settlements"]
            if mode=="no_activation":assert io.private_reads==io.writer_checks==0 and not io.storage_claim
            if mode=="storage_exception_after_claim":assert io.storage_claim and not io.edits
            if mode=="ok":assert io.claim_activation==io.ack_activation
            if mode=="numeric_lexemes":
                assert type(io.state["card"]["entries"][0][1]["probability"]) is float
                assert type(io.plan["expected"]["card"]["entries"][0][1]["probability"]) is int
                assert io.plan["snapshot_sha256"]==digest(io.plan["expected"])
            if mode=="expiry_before_claim":assert not io.storage_claim
            if mode=="expiry_after_claim":assert io.storage_claim and not io.edits
            if mode=="expiry_after_ack":assert io.ack and not io.commits
            if io.storage_claim:run_once(io,io.env,apply=True);assert io.edits==edits
        SimulatedDatetime.shift=timedelta(0)
io=Fake("ok");assert run_once(io,io.env,apply=False)=="validated_no_mutations" and not io.claim and not io.edits
io=Fake("static_dry");assert run_once(io,io.env,apply=False)=="static_validated_no_mutations" and not io.claim and not io.edits
for mode,want in (("ok","validated_no_mutations"),("static_dry","static_validated_no_mutations")):
    io=Fake(mode,(1,1));assert run_once(io,io.env,apply=False)==want and not io.claim and not io.edits and not io.commits
# Renewing activation after uncertain edit does not renew the target-invariant claim.
io=Fake("timeout");assert run_once(io,io.env,apply=True)=="consumed_unknown" and io.edits==1
p=json.loads(io.env["NETRATTLER_PRIVATE_REPAIR_PLAN"]);key=p["sha256"];p["activation"]["nonce"]=str(uuid4());p["activation"]["reviewed_head"]="c"*40;io.env["GITHUB_SHA"]="c"*40
io.env["NETRATTLER_PRIVATE_REPAIR_PLAN"]=json.dumps(p)
assert p["sha256"]==key and run_once(io,io.env,apply=True)=="claim_attempt_unknown" and io.edits==1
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
    append_ack=RequestsIO.append_ack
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
prop={"chat_id":"-100123","message_id":10}
activation=json.loads(Fake("ok").env["NETRATTLER_PRIVATE_REPAIR_PLAN"])["activation"]
a1={**activation,"static_sha256":"1"*64}
a2={**activation,"static_sha256":"2"*64,"nonce":str(uuid4()),"reviewed_head":"c"*40}
m=ClaimMock();assert m.create_target_claim(prop,"1"*64,a1)
n=ClaimMock();assert n.create_target_claim(prop,"2"*64,a2)
assert m.calls[0][0]==n.calls[0][0] # invariant target across different plan/nonce/head
audit=json.loads(m.calls[0][1]);want_sha=sha(json.dumps(a1,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode())
assert audit["nonce"]==a1["nonce"] and audit["reviewed_head"]==a1["reviewed_head"] and audit["activation_sha256"]==want_sha
assert m.append_ack(prop,"1"*64,a1,{"synthetic":True})
ack_audit=json.loads(m.calls[1][1])
assert all(ack_audit[k]==audit[k] for k in ("nonce","reviewed_head","activation_sha256","plan_sha","target_hash"))
assert "/outcomes/" in m.calls[1][0] and "/claims/" in m.calls[0][0]
for c in (ClaimMock(400),ClaimMock(429),ClaimMock(200,True),ClaimMock(200,mismatch=True)):
    assert c.create_target_claim(prop,"1"*64,a1) is False and len(c.calls)==1
# Actual adapter construction must not touch Telegram token before activation.
class NoTokenEnv(dict):
    def get(self,k,default=None):
        if k=="TELEGRAM_TOKEN":raise AssertionError("early Telegram token access")
        return super().get(k,default)
lazy=RequestsIO(NoTokenEnv(SUPABASE_URL="https://synthetic.supabase.co",SUPABASE_KEY="synthetic"))
assert lazy.sb=="https://synthetic.supabase.co"
from netrattler_private_storage_repair_worker import card_result
class RestMock:
    card_filters=RequestsIO.card_filters
    check_card_cas_filter=RequestsIO.check_card_cas_filter
    patch_card_only=RequestsIO.patch_card_only
    sb="https://synthetic.supabase.co"
    sb_headers={"Authorization":"Bearer test"}
    def __init__(self):
        self.calls=[];self.mode="ok"
        self.expected_result={"marks":{"0":"loss"},"ft":"0-2","ht":""}
        self.card={"card_id":"synthetic","chat_id":"-100123","message_id":10,"match":"A vs B","match_key":"a:b","card_date":"2026-01-01","entries":[["btts",{"tip":"YES","probability":62,"units":2}]],"result":None,"created_at":"2026-01-01T00:00:00+00:00","updated_at":"2026-01-01T00:00:00+00:00"}
    def _json(self,method,url,**kwargs):
        assert url.endswith("/rest/v1/netrattler_match_cards")
        self.calls.append((method,kwargs))
        f=kwargs["params"]
        actual=deepcopy(self.card)
        if self.mode.startswith("numeric"):
            actual["entries"][0][1].update(probability=62.0,units=2.0)
        if self.mode=="numeric_changed":actual["entries"][0][1]["units"]=2.25
        if method=="GET":
            if f["entries"]=="eq.[]" or f["result"]=="eq.{}":return [] if self.mode!="bad_filter" else [actual]
            return [actual]
        assert method=="PATCH" and set(kwargs["json"])=={"result"}
        assert f==self.card_filters(self.card) and len(f)==10 and f["result"]=="is.null"
        assert kwargs["headers"]["Prefer"]=="return=representation"
        assert kwargs["json"]["result"]==self.expected_result
        if self.mode=="empty":return []
        row={**actual,**kwargs["json"]}
        if self.mode=="wrong":row["result"]={}
        return [row,row] if self.mode=="duplicate" else [row]
r=RestMock();expected={"card":r.card};proposal={"market":"btts","sporting_status":"loss","home_score":0,"away_score":2}
assert r.check_card_cas_filter(expected) and len(r.calls)==3
assert r.patch_card_only(expected,proposal)
for mode in ("empty","wrong","duplicate"):
    r.mode=mode;assert not r.patch_card_only(expected,proposal)
r.mode="bad_filter";assert not r.check_card_cas_filter(expected)
r.mode="numeric";assert r.check_card_cas_filter(expected) and r.patch_card_only(expected,proposal)
r.mode="numeric_changed";assert not r.check_card_cas_filter(expected) and not r.patch_card_only(expected,proposal)
r=RestMock();expected={"card":r.card}
r.expected_result={"marks":{"0":"win"},"ft":"1-1","ht":""}
win_proposal={"market":"btts","sporting_status":"win","home_score":1,"away_score":1}
assert r.patch_card_only(expected,win_proposal)
assert [kw["json"] for m,kw in r.calls if m=="PATCH"]==[{"result":r.expected_result}]
from netrattler_private_storage_repair_worker import card_result
for bad in (dict(win_proposal,sporting_status="loss"),dict(win_proposal,away_score=0),
            dict(win_proposal,home_score=True),dict(win_proposal,market="over25"),
            dict(win_proposal,sporting_status="push"),dict(win_proposal,home_score=-1)):
    try:card_result(bad)
    except ValueError:pass
    else:raise AssertionError("accepted contradictory/non-BTTS proposal")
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
        self.active=[];self.by_status={}
        self.files={TIP_WORKFLOW:"!(vars.NETRATTLER_PRIVATE_REPAIR_WINDOW == 'true' && github.event_name == 'workflow_dispatch' && (inputs.mode == 'settlement' || inputs.mode == 'both'))",
          ".github/workflows/netrattler_clv.yml":"if: ${{ vars.NETRATTLER_PRIVATE_REPAIR_WINDOW != 'true' }}",
          ".github/workflows/netrattler_ai_master_v35.yml":"if: ${{ vars.NETRATTLER_PRIVATE_REPAIR_WINDOW != 'true' }}\nif: ${{ false }} # PAUSED: no AI tip Telegram dispatch until original cards approved",
          ".github/workflows/netrattler_delete_old_cards.yml":"if: ${{ false }} # PAUSED: preserve existing Telegram cards during design QA",
          ".github/workflows/netrattler_tg_cleanup.yml":"if: ${{ false }} # PAUSED: do not alter Telegram messages during design QA"}
    def _json(self,method,url,**kwargs):
        assert method=="GET" and url.startswith("https://api.github.com/")
        return self.by_status.get(kwargs["params"]["status"],{"total_count":len(self.active),"workflow_runs":self.active})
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
# Hosted list completeness and native metadata are required for every status.
m=WriterMock()
healthy={"id":2,"path":".github/workflows/harmless.yml@refs/heads/main","event":"schedule"}
assert m.check()
m.active=[healthy];assert m.check()
m.active=[{"id":1,"path":".github/workflows/repair.yml","event":"workflow_dispatch"}];assert m.check()
m.active=[];m.env["GITHUB_RUN_ID"]="";assert not m.check();m.env["GITHUB_RUN_ID"]="1"
bad_pages=[
    {"total_count":1,"workflow_runs":[]},
    {"total_count":0,"workflow_runs":[healthy]},
    {"total_count":-1,"workflow_runs":[]},
    {"total_count":True,"workflow_runs":[healthy]},
    {"total_count":101,"workflow_runs":[]},
    {"total_count":1,"workflow_runs":None},
    {"total_count":2,"workflow_runs":[healthy,healthy]},
    {"workflow_runs":[]},
    {"total_count":0},
    None,
]
statuses=("in_progress","queued","waiting","pending","requested")
for status in statuses:
    for bad in bad_pages:
        m.by_status={status:bad};assert not m.check(),(status,bad)
m.by_status={}
bad_runs=[
    None,{},{"id":2,"event":"schedule"},{"id":2,"path":healthy["path"]},
    {"path":healthy["path"],"event":"schedule"},
    {**healthy,"id":"2"},{**healthy,"id":0},{**healthy,"id":True},
    {**healthy,"path":""},{**healthy,"path":2},{**healthy,"path":"not-a-workflow"},
    {**healthy,"path":".github/workflows/harmless.yml@"},
    {**healthy,"path":".github/workflows/harmless.yml@refs/heads/main\n"},
    {**healthy,"event":""},{**healthy,"event":2},{**healthy,"event":"unknown_event"},
    {"id":1,"path":"","event":"workflow_dispatch"}, # even own run must have valid metadata
]
for bad in bad_runs:
    m.active=[bad];assert not m.check(),bad
m.active=[]
# Narrow comparator: immutable snapshot hash and every other native field remain exact.
e={"tip":{"units":1,"id":12},"card":{"entries":[["btts",{"probability":62,"units":2,"odds":1.84,"raw":{"units":2}}]],
   "message_id":19,"result":None},"settlements":[{"stake":1,"raw":{"telegram_edit_ok":False}}]}
a=deepcopy(e);a["card"]["entries"][0][1].update(probability=62.0,units=2.0)
prior=digest(e);actual_prior=digest(a)
assert not exact(a,e) and exact_snapshot(a,e) and exact_snapshot(e,a)
assert exact_card_row(a["card"],e["card"]) and digest(e)==prior and digest(a)==actual_prior
single=deepcopy(e);single["card"]["entries"][0][1]["probability"]=62.0;assert exact_snapshot(single,e)
single=deepcopy(e);single["card"]["entries"][0][1]["units"]=2.0;assert exact_snapshot(single,e)
def mutate_path(obj,path,val):
    row=obj
    for key in path[:-1]:row=row[key]
    row[path[-1]]=val
mutations=[
 (("card","entries",0,1,"probability"),62.0000000001),
 (("card","entries",0,1,"probability"),"62"),(("card","entries",0,1,"units"),True),
 (("card","entries",0,1,"units"),"2"),(("card","entries",0,1,"units"),float("nan")),
 (("card","entries",0,1,"units"),float("inf")),(("card","entries",0,1,"units"),1.999999999999),
 (("card","entries",0,1,"odds"),"1.84"),(("card","entries",0,1,"raw","units"),2.0),
 (("card","entries",0,0),"candidate_v1"),(("card","message_id"),19.0),(("card","result"),{}),
 (("tip","units"),1.0),(("tip","id"),12.0),(("settlements",0,"stake"),1.0),
 (("settlements",0,"raw","telegram_edit_ok"),True),(("settlements",0,"raw","telegram_edit_ok"),0),
]
for path,val in mutations:
    bad=deepcopy(a);mutate_path(bad,path,val);assert not exact_snapshot(bad,e),path
bad=deepcopy(a);bad["card"]["entries"].append(deepcopy(bad["card"]["entries"][0]));assert not exact_snapshot(bad,e)
bad=deepcopy(a);bad["card"]["entries"][0][1].pop("units");assert not exact_snapshot(bad,e)
bad=deepcopy(a);bad["card"]["entries"][0][1].pop("probability");assert not exact_snapshot(bad,e)
large=deepcopy(e);large["card"]["entries"][0][1]["probability"]=9007199254740993
rounded=deepcopy(large);rounded["card"]["entries"][0][1]["probability"]=float(9007199254740993)
assert not exact_snapshot(rounded,large)
# Raw Decimal parse: high precision differences must never round into equality.
from netrattler_private_storage_repair_worker import _validated_card_json,_static_manifest
normal=b'[{"entries":[["btts",{"probability":62.0,"units":1.0}]]}]'
high=normal.replace(b'"units":1.0',b'"units":1.00000000000000001')
assert json.loads(normal)==json.loads(high) # demonstrates ordinary decoder ambiguity
assert _validated_card_json(normal)==json.loads(normal)
for bad in (high,normal.replace(b'62.0',b'62.00000000000000001'),
            normal.replace(b'1.0',b'NaN'),normal.replace(b'1.0',b'1e400'),
            normal.replace(b'1.0',b'1e-400')):
    try:_validated_card_json(bad)
    except ValueError:pass
    else:raise AssertionError("raw precision ambiguity accepted")
# Actual card REST adapter uses raw JSON validation on both GET and PATCH.
class ResponseMock:
    status_code=200
    def __init__(self,content):self.content=content
    def json(self):return json.loads(self.content)
class DecimalRest:
    _json=RequestsIO._json
    sb="https://synthetic.supabase.co"
    def __init__(self,raw):self.raw=raw;self.session=self
    def request(self,*args,**kwargs):return ResponseMock(self.raw)
for method in ("GET","PATCH"):
    target="https://synthetic.supabase.co/rest/v1/netrattler_match_cards"
    assert DecimalRest(normal)._json(method,target)==json.loads(normal)
    try:DecimalRest(high)._json(method,target)
    except ValueError:pass
    else:raise AssertionError("actual REST adapter rounded value")
# Non-card response path remains exactly the previous parser.
assert DecimalRest(high)._json("GET","https://synthetic.supabase.co/rest/v1/tips")==json.loads(high)
# Static uploaded proof also preserves exact numeric value before digest comparison.
f=Fake("ok");raw=f.paths["synthetic/plan.json"];obj=json.loads(raw)
obj["plan"]["expected"]["card"]["entries"][0][1]["units"]=1.0
obj["plan"]["snapshot_sha256"]=digest(obj["plan"]["expected"])
good=json.dumps(obj).encode();bad=good.replace(b'"units": 1.0',b'"units": 1.00000000000000001')
assert good!=bad and json.loads(good)==json.loads(bad)
assert _static_manifest(good)["plan"]["snapshot_sha256"]==obj["plan"]["snapshot_sha256"]
try:_static_manifest(bad)
except ValueError as err:assert str(err)=="static card numeric precision changed"
else:raise AssertionError("static raw high precision accepted")
print("Private Storage one-shot synthetic:",len(cases)+45+4+len(statuses)*len(bad_pages)+len(bad_runs)+7+len(mutations)+10+15,"checks passed")
