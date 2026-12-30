"""Draft private Storage one-shot BTTS original-card repair.
DO NOT deploy until private Storage/REST contract tests and writer-coordination proof.
No real targets, IDs, credentials or plan paths in source.
"""
from __future__ import annotations
from hashlib import sha256
from datetime import datetime,timezone,timedelta
from io import BytesIO
from urllib.parse import urlsplit,quote
from uuid import UUID
from decimal import Decimal
import json,os,re,sys,math
from pathlib import Path
from PIL import Image
from netrattler_private_oneshot_draft import _validate,_strict_ack,exact
from requests import Session
from requests.adapters import HTTPAdapter

BUCKET="netrattler-original-repair-private"
MAX_FILE=1_048_576
MAX_PLAN=100_000
BLOCKED_WORKFLOWS={
    ".github/workflows/netrattler_settlement_v16_final.yml",
    ".github/workflows/netrattler_clv.yml",
    ".github/workflows/netrattler_delete_old_cards.yml",
    ".github/workflows/netrattler_tg_cleanup.yml",
    ".github/workflows/netrattler_ai_master_v35.yml",
}
TIP_WORKFLOW=".github/workflows/btts_tips.yml"

def sha(b):return sha256(b).hexdigest()

def safe_path(path):
    if type(path) is not str or len(path)>160 or not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*",path):
        raise ValueError("private plan path")
    if any(part in {".",".."} for part in path.split("/")):raise ValueError("private plan path")
    return "/".join(quote(x,safe="") for x in path.split("/"))

def owner_dispatch(env):
    owner=env.get("GITHUB_REPOSITORY_OWNER")
    return (type(owner) is str and bool(re.fullmatch(r"[A-Za-z0-9_.-]+",owner))
        and env.get("GITHUB_ACTOR")==owner and env.get("GITHUB_TRIGGERING_ACTOR")==owner
        and env.get("GITHUB_RUN_ATTEMPT")=="1"
        and env.get("GITHUB_REF")=="refs/heads/main"
        and env.get("GITHUB_EVENT_NAME")=="workflow_dispatch")

def _strict_json(raw,precise=False):
    def pairs(items):
        out={}
        for key,value in items:
            if key in out:raise ValueError("duplicate private JSON key")
            out[key]=value
        return out
    def invalid(_):raise ValueError("nonfinite private JSON")
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid,parse_float=Decimal if precise else float)

def _hash(value,n=64):
    return type(value) is str and bool(re.fullmatch(r"[0-9a-f]{"+str(n)+r"}",value))

def _timestamp(value):
    if type(value) is not str:raise ValueError("private timestamp")
    stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
    if stamp.tzinfo is None:raise ValueError("private timestamp zone")
    return stamp

def pointer(raw):
    p=_strict_json(raw)
    if (type(p) is not dict or set(p) not in ({"path","sha256"},{"path","sha256","activation"})
        or not _hash(p["sha256"])):
        raise ValueError("private pointer")
    safe_path(p["path"])
    if "activation" in p and type(p["activation"]) is not dict:raise ValueError("private activation")
    return p

def _ordinary_btts_payload(row):
    if type(row) is not dict:return None
    entries=row.get("entries")
    if type(entries) is not list or len(entries)!=1:return None
    entry=entries[0]
    if type(entry) is not list or len(entry)!=2 or entry[0]!="btts" or type(entry[1]) is not dict:
        return None
    return entry[1]

def _card_numeric_lexemes_exact(parsed,precise):
    """Prove scoped JSON numbers did not round when decoded as Python float."""
    a=_ordinary_btts_payload(parsed);b=_ordinary_btts_payload(precise)
    if a is None or b is None:return a is None and b is None
    for key in ("probability","units"):
        if key not in a or key not in b:
            if (key in a)!=(key in b):return False
            continue
        value,raw=a[key],b[key]
        if type(value) is int:
            if type(raw) is not int or raw!=value:return False
        elif type(value) is float:
            if type(raw) is not Decimal or not raw.is_finite() or not math.isfinite(value) or raw!=Decimal(str(value)):
                return False
        elif type(value) is not type(raw) or value!=raw:return False
    return True

def _validated_card_json(raw):
    # Preserve existing Python types elsewhere. The precise parse only vets
    # these two scoped numeric lexemes before any equality checks can occur.
    parsed=_strict_json(raw);precise=_strict_json(raw,precise=True)
    if type(parsed) is not list or type(precise) is not list or len(parsed)!=len(precise):
        raise ValueError("card response shape")
    if not all(_card_numeric_lexemes_exact(a,b) for a,b in zip(parsed,precise)):
        raise ValueError("card numeric precision changed")
    return parsed

def _card_representation_copy(row):
    """Only the two display-number lexemes in one ordinary BTTS JSONB entry."""
    value=_ordinary_btts_payload(row)
    if value is None:return None
    payload=dict(value)
    for key in ("probability","units"):
        value=payload.get(key)
        if type(value) not in (int,float) or (type(value) is float and not math.isfinite(value)):
            return None
    return {**row,"entries":[["btts",payload]]}

def exact_card_row(actual,expected):
    """Strict first; only equal int/integral-float JSONB lexemes may normalize.
    No tolerance, no string/bool coercion, no mutation or other field relaxation.
    """
    try:
        if exact(actual,expected):return True
        a=_card_representation_copy(actual);b=_card_representation_copy(expected)
        if a is None or b is None:return False
        av=a["entries"][0][1];bv=b["entries"][0][1];changed=False
        for key in ("probability","units"):
            left,right=av[key],bv[key]
            if type(left) is type(right):continue
            integer,floating=(left,right) if type(left) is int else (right,left)
            if not floating.is_integer() or int(floating)!=integer:return False
            av[key]=bv[key]=integer;changed=True
        return changed and exact(a,b)
    except (TypeError,ValueError,OverflowError):
        return False

def exact_snapshot(actual,expected):
    """All source/settlement fields remain exact, including financial/receipt data."""
    try:
        if exact(actual,expected):return True
        keys={"tip","card","settlements"}
        return (type(actual) is dict and type(expected) is dict and set(actual)==set(expected)==keys
            and exact(actual["tip"],expected["tip"]) and exact(actual["settlements"],expected["settlements"])
            and exact_card_row(actual["card"],expected["card"]))
    except (TypeError,ValueError,OverflowError):
        return False

class RequestsIO:
    def __init__(self,env):
        self.env=env
        self.sb=env["SUPABASE_URL"].rstrip("/")
        parsed=urlsplit(self.sb)
        if (parsed.scheme!="https" or not re.fullmatch(r"[a-z0-9]+\.supabase\.co",parsed.hostname or "")
            or parsed.netloc!=parsed.hostname or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("private project URL")
        self.key=env.get("SUPABASE_SERVICE_ROLE_KEY") or env["SUPABASE_KEY"]
        self.session=Session();self.session.trust_env=False
        self.session.mount("https://",HTTPAdapter(max_retries=0))
        self.session.headers.update({"Accept":"application/json"})
        self.sb_headers={"apikey":self.key,"Authorization":"Bearer "+self.key}
    @property
    def token(self):
        # Access only after fresh activation and confirmed one-shot claim.
        return self.env.get("TELEGRAM_TOKEN","")
    def _json(self,method,url,headers=None,**kwargs):
        r=self.session.request(method,url,headers=headers,timeout=(8,25),allow_redirects=False,**kwargs)
        if r.status_code!=200:raise ValueError("bounded request not acknowledged")
        if url==self.sb+"/rest/v1/netrattler_match_cards" and method in ("GET","PATCH"):
            return _validated_card_json(r.content)
        return r.json()
    def _download(self,url,headers,cap):
        with self.session.get(url,headers=headers,timeout=(8,25),allow_redirects=False,stream=True) as r:
            if r.status_code!=200:raise ValueError("private download not acknowledged")
            if r.headers.get("Content-Length") and int(r.headers["Content-Length"])>cap:
                raise ValueError("private file too large")
            data=bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>cap:raise ValueError("private file too large")
            return bytes(data)
    def private_object(self,path,cap):
        return self._download(self.sb+"/storage/v1/object/authenticated/"+BUCKET+"/"+safe_path(path),self.sb_headers,cap)
    def _create_private_object(self,path,body):
        response=self.session.post(self.sb+"/storage/v1/object/"+BUCKET+"/"+safe_path(path),
            headers={**self.sb_headers,"Content-Type":"application/json","x-upsert":"false"},
            data=body,timeout=(8,25),allow_redirects=False)
        # Documented duplicate HTTP400/statusCode409 is not success.
        if response.status_code not in (200,201):return False
        ack=response.json()
        if not isinstance(ack,dict) or ack.get("Key")!=BUCKET+"/"+path or ack.get("error"):
            return False
        return self.private_object(path,16384)==body
    def create_target_claim(self,proposal,plan_sha,activation):
        target=sha(("nr-original-repair-v1:"+proposal["chat_id"]+":"+str(proposal["message_id"])).encode())
        body=json.dumps({"kind":"one-shot-original-claim","target_hash":target,"plan_sha":plan_sha,
                         **_activation_audit(plan_sha,activation)},
                        sort_keys=True,separators=(",",":")).encode()
        return self._create_private_object("claims/"+target+".json",body)
    def append_ack(self,proposal,plan_sha,activation,verified):
        target=sha(("nr-original-repair-v1:"+proposal["chat_id"]+":"+str(proposal["message_id"])).encode())
        receipt={"kind":"verified_edit_ack","target_hash":target,"plan_sha":plan_sha,
                 **_activation_audit(plan_sha,activation),"ack":verified}
        body=json.dumps(receipt,sort_keys=True,separators=(",",":")).encode()
        if len(body)>16384:return False
        return self._create_private_object("outcomes/"+target+".json",body)
    def read_snapshot(self,expected):
        tip=expected["tip"];card=expected["card"]
        # No broad reads. Exact target cardinality; complete row snapshots.
        def read(table,params):
            rows=self._json("GET",self.sb+"/rest/v1/"+table,headers=self.sb_headers,
                            params={"select":"*","limit":"2",**params})
            if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
                raise ValueError("exact row cardinality")
            return rows[0]
        t=read("tips",{"id":"eq."+str(tip["id"]),"tip_id":"eq."+tip["tip_id"]})
        c=read("netrattler_match_cards",{"chat_id":"eq."+card["chat_id"],"message_id":"eq."+str(card["message_id"])})
        settlement=read("netrattler_settlements",{"tip_id":"eq."+tip["tip_id"]})
        return {"tip":t,"card":c,"settlements":[settlement]}
    def card_filters(self,card):
        # Exact card-row CAS; test filter against GET before any media edit.
        columns={"card_id","chat_id","message_id","match","match_key","card_date","entries",
                 "result","created_at","updated_at"}
        if set(card)!=columns or card["result"] is not None:raise ValueError("exact card columns missing")
        def eq(v):
            if v is None:return "is.null"
            if isinstance(v,(dict,list)):
                return "eq."+json.dumps(v,ensure_ascii=False,separators=(",",":"))
            if type(v) not in (str,int):raise ValueError("unexpected original card column")
            return "eq."+str(v)
        return {k:eq(card[k]) for k in sorted(columns)}
    def check_card_cas_filter(self,expected):
        card=expected["card"];filters=self.card_filters(card)
        get=lambda f:self._json("GET",self.sb+"/rest/v1/netrattler_match_cards",headers=self.sb_headers,
                                   params={"select":"*","limit":"2",**f})
        rows=get(filters)
        if not isinstance(rows,list) or len(rows)!=1 or not exact_card_row(rows[0],card):return False
        # Prove the actual hosted filter interpretation before consuming claim:
        # deliberate nonmatching JSONB entries or result must return zero.
        return get({**filters,"entries":"eq.[]"})==[] and get({**filters,"result":"eq.{}"})==[]
    def patch_card_only(self,expected,proposal):
        card=expected["card"];filters=self.card_filters(card)
        result=card_result(proposal)
        out=self._json("PATCH",self.sb+"/rest/v1/netrattler_match_cards",
             headers={**self.sb_headers,"Content-Type":"application/json","Prefer":"return=representation"},
             params=filters,json={"result":result})
        target={**card,"result":result}
        return isinstance(out,list) and len(out)==1 and exact_card_row(out[0],target)
    def writer_exclusion(self):
        # Requires the reviewed guard revision and an explicit temporary owner window.
        e=self.env
        if (e.get("NETRATTLER_PRIVATE_REPAIR_WINDOW")!="true" or
            not owner_dispatch(e)):
            return False
        corner=e.get("TELEGRAM_GROUP_CORNERS") or e.get("TELEGRAM_GROUP_HZ_LIVE")
        if e.get("TELEGRAM_GROUP_CORNERS") and e.get("TELEGRAM_GROUP_HZ_LIVE") and e["TELEGRAM_GROUP_CORNERS"]!=e["TELEGRAM_GROUP_HZ_LIVE"]:
            return False
        groups=[e.get("TELEGRAM_GROUP_BTTS"),e.get("TELEGRAM_GROUP_LATE_GOALS"),corner]
        if any(type(g) is not str or not re.fullmatch(r"-100[0-9]+",g) for g in groups) or len(set(groups))!=3:
            return False
        # Exact coordinated source guard must be present in reviewed main checkout.
        tip_guard="!(vars.NETRATTLER_PRIVATE_REPAIR_WINDOW == 'true' && github.event_name == 'workflow_dispatch' && (inputs.mode == 'settlement' || inputs.mode == 'both'))"
        clv_guard="if: ${{ vars.NETRATTLER_PRIVATE_REPAIR_WINDOW != 'true' }}"
        if tip_guard not in Path(TIP_WORKFLOW).read_text() or clv_guard not in Path(".github/workflows/netrattler_clv.yml").read_text():
            return False
        master=Path(".github/workflows/netrattler_ai_master_v35.yml").read_text()
        if clv_guard not in master or "if: ${{ false }} # PAUSED: no AI tip Telegram dispatch until original cards approved" not in master:
            return False
        for path,marker in (
            (".github/workflows/netrattler_delete_old_cards.yml","if: ${{ false }} # PAUSED: preserve existing Telegram cards during design QA"),
            (".github/workflows/netrattler_tg_cleanup.yml","if: ${{ false }} # PAUSED: do not alter Telegram messages during design QA")):
            if marker not in Path(path).read_text():return False
        # No hidden private plan details in requests/logs; only repository metadata.
        repo=e["GITHUB_REPOSITORY"];own=e.get("GITHUB_RUN_ID")
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repo)
            or type(own) is not str or not re.fullmatch(r"[1-9][0-9]*",own)):return False
        headers={"Authorization":"Bearer "+e["GITHUB_TOKEN"],"Accept":"application/vnd.github+json"}
        for status in ("in_progress","queued","waiting","pending","requested"):
            result=self._json("GET","https://api.github.com/repos/"+repo+"/actions/runs",headers=headers,
                              params={"status":status,"per_page":100})
            if type(result) is not dict:return False
            count=result.get("total_count");runs=result.get("workflow_runs")
            if type(count) is not int or not 0<=count<=100 or type(runs) is not list or count!=len(runs):
                return False
            seen=set()
            for run in runs:
                if type(run) is not dict:return False
                rid=run.get("id");raw_path=run.get("path");event=run.get("event")
                if (type(rid) is not int or rid<=0 or rid in seen or type(raw_path) is not str
                    or not re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.(?:yml|yaml)(?:@[A-Za-z0-9_./-]+)?",raw_path)
                    or type(event) is not str or event not in {
                        "branch_protection_rule","check_run","check_suite","create","delete","deployment","deployment_status",
                        "discussion","discussion_comment","fork","gollum","issue_comment","issues","label","merge_group",
                        "milestone","page_build","public","pull_request","pull_request_review","pull_request_review_comment",
                        "pull_request_target","push","registry_package","release","repository_dispatch","schedule","status",
                        "watch","workflow_call","workflow_dispatch","workflow_run"}):
                    return False
                seen.add(rid)
                if str(rid)==e.get("GITHUB_RUN_ID"):continue
                path=raw_path.split("@",1)[0]
                if path in BLOCKED_WORKFLOWS or (path==TIP_WORKFLOW and event=="workflow_dispatch"):
                    return False
        # Other external/manual DB writers need separate verified operational exclusion.
        return True
    def edit_original(self,p,png):
        if not self.token or p["chat_id"]!=self.env.get("TELEGRAM_GROUP_BTTS"):
            raise ValueError("original group mismatch")
        # Exactly one call. 400/429/timeouts are never retried; no alternate route.
        return self._json("POST","https://api.telegram.org/bot"+self.token+"/editMessageMedia",
            data={"chat_id":p["chat_id"],"message_id":p["message_id"],
                  "media":json.dumps({"type":"photo","media":"attach://card","caption":"@prophunter"})},
            files={"card":("result.png",png,"image/png")})
    def exact_photo_readback(self,verified,preview):
        # Telegram may recompress. Byte/pixel uncertainty defers DB mark for
        # independent human visual readback, NOT another media edit.
        largest=max(verified["photo"],key=lambda x:x["width"]*x["height"])
        result=self._json("POST","https://api.telegram.org/bot"+self.token+"/getFile",json={"file_id":largest["file_id"]})
        file=result.get("result")
        if (result.get("ok") is not True or type(file) is not dict or
            type(file.get("file_id")) is not str or file["file_id"]!=largest["file_id"] or
            type(file.get("file_unique_id")) is not str or file["file_unique_id"]!=largest["file_unique_id"]):
            return None
        path=file.get("file_path")
        if type(path) is not str:return None
        data=self._download("https://api.telegram.org/file/bot"+self.token+"/"+safe_path(path),{},MAX_FILE)
        with Image.open(BytesIO(data)) as returned,Image.open(BytesIO(preview)) as expected:
            if returned.size!=expected.size or returned.convert("RGB").tobytes()!=expected.convert("RGB").tobytes():
                return None
        return sha(data)

def card_result(proposal):
    if type(proposal) is not dict or proposal.get("market")!="btts":
        raise ValueError("card result market")
    hs,aw=proposal.get("home_score"),proposal.get("away_score")
    if any(type(x) is not int or not 0<=x<=99 for x in (hs,aw)):
        raise ValueError("card result score")
    status="win" if hs>0 and aw>0 else "loss"
    if proposal.get("sporting_status")!=status:
        raise ValueError("contradictory sporting status")
    return {"marks":{"0":status},"ft":str(hs)+"-"+str(aw),"ht":""}

def _static_manifest(raw):
    """Immutable evidence. Legacy timing fields remain hash-bound but are not authority."""
    data=_strict_json(raw)
    legacy={"kind","nonce","expires_utc","reviewed_head","all_writer_exclusion_reviewed",
            "writer_window_started_utc","original_observed_utc","plan","objects"}
    static={"kind","static_version","prepared_head","plan","objects"}
    if type(data) is not dict or data.get("kind")!="reviewed-btts-original-card-only-v1":
        raise ValueError("private manifest")
    if set(data)==legacy:
        if type(data["nonce"]) is not str or str(UUID(data["nonce"]))!=data["nonce"]:
            raise ValueError("legacy nonce")
        if type(data["all_writer_exclusion_reviewed"]) is not bool:raise ValueError("legacy review flag")
        for key in ("expires_utc","writer_window_started_utc","original_observed_utc"):
            _timestamp(data[key])
        prepared=data["reviewed_head"]
    elif set(data)==static and type(data["static_version"]) is int and data["static_version"]==2:
        prepared=data["prepared_head"]
    else:raise ValueError("private static manifest shape")
    if not _hash(prepared,40):raise ValueError("static prepared revision")
    if type(data["plan"]) is not dict:raise ValueError("private plan")
    precise=_strict_json(raw,precise=True)
    if not _card_numeric_lexemes_exact(data["plan"]["expected"]["card"],precise["plan"]["expected"]["card"]):
        raise ValueError("static card numeric precision changed")
    if type(data["objects"]) is not dict or set(data["objects"])!={"original","preview"}:
        raise ValueError("private object manifest")
    for row in data["objects"].values():
        if type(row) is not dict or set(row)!={"path","sha256"} or not _hash(row["sha256"]):
            raise ValueError("private object manifest")
        safe_path(row["path"])
    for key in ("original","preview"):
        if data["plan"].get(key+"_sha256")!=data["objects"][key]["sha256"]:
            raise ValueError("static object digest mismatch")
    if not _hash(data["plan"].get("snapshot_sha256")):raise ValueError("static snapshot digest")
    return {"prepared_head":prepared,"plan":data["plan"],"objects":data["objects"]}

def _uuid4(value):
    if type(value) is not str:return False
    parsed=UUID(value)
    return parsed.version==4 and str(parsed)==value

def _activation_audit(plan_sha,activation):
    if type(activation) is not dict or activation.get("static_sha256")!=plan_sha:
        raise ValueError("activation audit binding")
    if not _uuid4(activation.get("nonce")) or not _hash(activation.get("reviewed_head"),40):
        raise ValueError("activation audit identity")
    canonical=json.dumps(activation,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    return {"nonce":activation["nonce"],"activation_sha256":sha(canonical),
            "reviewed_head":activation["reviewed_head"]}

def _activation(p,static,env):
    """Fresh private owner-window envelope. It may attest, never edit static evidence."""
    x=p.get("activation")
    keys={"kind","static_sha256","static_prepared_head","reviewed_head","nonce",
          "expires_utc","all_writer_exclusion_reviewed","writer_window_started_utc",
          "original_observed_utc","original_sha256","preview_sha256","snapshot_sha256"}
    if type(x) is not dict or set(x)!=keys or x["kind"]!="reviewed-btts-original-activation-v2":
        raise ValueError("fresh private activation required")
    if not _uuid4(x["nonce"]):raise ValueError("activation UUIDv4 nonce")
    if (not _hash(x["static_sha256"]) or x["static_sha256"]!=p["sha256"]
        or not _hash(x["static_prepared_head"],40) or x["static_prepared_head"]!=static["prepared_head"]
        or not _hash(x["reviewed_head"],40) or x["reviewed_head"]!=env.get("GITHUB_SHA")):
        raise ValueError("activation revision or static digest changed")
    for k in ("original_sha256","preview_sha256","snapshot_sha256"):
        if not _hash(x[k]) or x[k]!=static["plan"][k]:raise ValueError("activation proof digest changed")
    if x["all_writer_exclusion_reviewed"] is not True:raise ValueError("writer exclusion not approved")
    expires=_timestamp(x["expires_utc"]);observed=_timestamp(x["original_observed_utc"])
    window=_timestamp(x["writer_window_started_utc"]);now=datetime.now(timezone.utc)
    if not now-timedelta(minutes=15)<=window<=observed<=now<expires<=window+timedelta(minutes=15):
        raise ValueError("activation expired or original not freshly reviewed")
    return x

def _activation_is_fresh(p,static,env):
    try:_activation(p,static,env)
    except (TypeError,ValueError,KeyError,OverflowError):return False
    return True

def run_once(io,env,apply=False):
    claimed=False;claim_attempted=False
    try:
        if not owner_dispatch(env):return "owner_dispatch_required"
        p=pointer(env["NETRATTLER_PRIVATE_REPAIR_PLAN"])
        if apply and "activation" not in p:return "fresh_activation_required"
        raw=io.private_object(p["path"],MAX_PLAN)
        if sha(raw)!=p["sha256"]:return "private_plan_hash_mismatch"
        if not _hash(env.get("GITHUB_SHA"),40):return "preflight_blocked"
        manifest=_static_manifest(raw)
        activation=_activation(p,manifest,env) if "activation" in p else None
        objects=manifest["objects"]
        original=io.private_object(objects["original"]["path"],MAX_FILE)
        preview=io.private_object(objects["preview"]["path"],MAX_FILE)
        if sha(original)!=objects["original"]["sha256"] or sha(preview)!=objects["preview"]["sha256"]:
            return "private_asset_hash_mismatch"
        plan=manifest["plan"];proposal=_validate(plan,original,preview,card_only=True)
        if proposal["chat_id"]!=env.get("TELEGRAM_GROUP_BTTS"):return "original_group_mismatch"
        if not exact_snapshot(io.read_snapshot(plan["expected"]),plan["expected"]):
            return "snapshot_changed"
        if io.check_card_cas_filter(plan["expected"]) is not True:return "card_cas_filter_unverified"
        if not apply:return "validated_no_mutations" if activation else "static_validated_no_mutations"
        if not io.writer_exclusion():return "writer_exclusion_unverified"
        if not exact_snapshot(io.read_snapshot(plan["expected"]),plan["expected"]):
            return "preclaim_snapshot_changed"
        if not io.writer_exclusion():return "preclaim_writer_exclusion_unverified"
        if not _activation_is_fresh(p,manifest,env):return "activation_expired_before_claim"
        # The create request can burn the claim even if its response is lost.
        claim_attempted=True
        if io.create_target_claim(proposal,p["sha256"],activation) is not True:
            return "claim_attempt_unknown"
        claimed=True
        if not io.writer_exclusion():return "claimed_writer_exclusion_unverified"
        if not exact_snapshot(io.read_snapshot(plan["expected"]),plan["expected"]):
            return "claimed_snapshot_changed"
        if not _activation_is_fresh(p,manifest,env):return "claimed_activation_expired"
        ack=io.edit_original(proposal,preview)
        verified=_strict_ack(proposal,ack)
        if verified is None:return "consumed_ack_unverified"
        if io.append_ack(proposal,p["sha256"],activation,verified) is not True:
            return "consumed_receipt_unavailable"
        readback_sha=io.exact_photo_readback(verified,preview)
        if type(readback_sha) is not str or not re.fullmatch(r"[0-9a-f]{64}",readback_sha):
            return "acknowledged_photo_readback_needs_review"
        if not io.writer_exclusion():return "ack_writer_exclusion_unverified"
        if not exact_snapshot(io.read_snapshot(plan["expected"]),plan["expected"]):
            return "ack_snapshot_changed"
        if not _activation_is_fresh(p,manifest,env):return "ack_activation_expired"
        if io.patch_card_only(plan["expected"],proposal) is not True:
            return "ack_card_cas_failed"
        # Post-write full source/card/settlement state, no source/finance change.
        expected=plan["expected"]
        after={**expected,"card":{**expected["card"],"result":card_result(proposal)}}
        if not exact_snapshot(io.read_snapshot(expected),after):
            return "ack_card_readback_mismatch"
        return "card_only_confirmed"
    except Exception:
        # Never print exception bodies, request URLs, payloads, IDs or private paths.
        if claimed:return "consumed_unknown"
        return "claim_attempt_unknown" if claim_attempted else "preflight_blocked"

def main():
    env=os.environ
    apply=env.get("NR_REPAIR_APPLY")=="true"
    try:
        result=run_once(RequestsIO(env),env,apply=apply)
    except Exception:
        result="preflight_blocked"
    print("ORIGINAL_REPAIR_STATUS="+result,flush=True)
    if result not in ("static_validated_no_mutations","validated_no_mutations","card_only_confirmed"):
        raise SystemExit(1)
if __name__=="__main__":main()
