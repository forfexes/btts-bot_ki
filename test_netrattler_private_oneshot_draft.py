from copy import deepcopy
from netrattler_reviewed_result_strip_draft import render_reviewed_result_strip, TEMPLATES
from test_netrattler_reviewed_result_strip_draft import fixture
from netrattler_private_oneshot_draft import (
    execute_once,recover_db_only,_claim_key,digest,sha,
)

def package(score=(0,2)):
    original,k=fixture(sorted(TEMPLATES)[0],score)
    k["tip"]["id"]=123
    k["card"]["card_id"]="synthetic-card"
    preview=render_reviewed_result_strip(original,**k)["preview_png"]
    p=k["proposal"]
    settlement={"settlement_id":"synthetic-existing-id","tip_id":p["tip_id"],
                "market_group":"btts","status":"pending","raw":{},"profit":None,"stake":1,
                "tip_payload":deepcopy(k["tip"])}
    expected={"tip":k.pop("tip"),"card":k.pop("card"),"settlements":[settlement]}
    plan={"expected":expected,**k,"snapshot_sha256":digest(expected),
          "original_sha256":sha(original),"preview_sha256":sha(preview)}
    return plan,original,preview

class FakeIO:
    def __init__(self,plan,mode="ok"):
        self.current=deepcopy(plan["expected"])
        self.mode=mode
        self.claims={}
        self.receipts={}
        self.events=[]
        self.edit_calls=0
        self.committed=False
        self.commits=0
        self.pending=None
        self.p=plan["proposal"]
    def read_committed(self):
        self.events.append("read")
        if self.mode=="bad_readback_db" and self.committed:
            return {}
        return deepcopy(self.current)
    def create_claim(self,k,pd):
        self.events.append("claim")
        if self.mode=="claim_error":raise TimeoutError()
        if k in self.claims or self.mode=="claim_false":return False
        self.claims[k]=pd
        return 1 if self.mode=="claim_int" else True
    def begin_locked(self):
        self.events.append("lock")
        if self.mode=="lock_error":raise TimeoutError()
        if self.mode=="race":
            self.current["tip"]["status"]="loss"
        return self
    def read_snapshot(self):
        self.events.append("locked_read")
        return deepcopy(self.current)
    def edit_original(self,args):
        self.events.append("edit")
        self.edit_calls+=1
        assert self.edit_calls==1
        assert self.claims and set(args)=={"chat_id","message_id","media_type","caption","png"}
        assert args["chat_id"]==self.p["chat_id"] and args["message_id"]==self.p["message_id"]
        assert args["media_type"]=="photo" and args["caption"]=="@prophunter"
        assert sha(args["png"])==self.preview_hash
        if self.mode=="timeout":raise TimeoutError()
        if self.mode=="rate":return {"ok":False,"error_code":429}
        if self.mode=="400":return {"ok":False,"error_code":400}
        ack={"ok":True,"result":{"chat":{"id":int(args["chat_id"])},"message_id":args["message_id"],
             "caption":args["caption"],"photo":[{"file_id":"synthetic-new-photo","file_unique_id":"unique-synthetic",
             "width":727,"height":800}]}}
        if self.mode=="wrong_chat":ack["result"]["chat"]["id"]+=1
        if self.mode=="missing_chat":del ack["result"]["chat"]
        if self.mode=="wrong_message":ack["result"]["message_id"]+=1
        if self.mode=="wrong_caption":ack["result"]["caption"]="wrong"
        if self.mode=="empty_photo":ack["result"]["photo"]=[]
        if self.mode=="bool_photo":ack["result"]["photo"][0]["width"]=True
        if self.mode=="wrong_ack_bool":ack["ok"]=1
        if self.mode=="http200_only":return {"status":200}
        if self.mode=="missing_unique":del ack["result"]["photo"][0]["file_unique_id"]
        return ack
    def create_receipt(self,k,receipt):
        self.events.append("receipt")
        if self.mode=="receipt_false":return False
        if self.mode=="receipt_raise":raise TimeoutError()
        assert k not in self.receipts and k in self.claims
        self.receipts[k]=deepcopy(receipt)
        return True
    def verify_original_readback(self,p,receipt):
        self.events.append("visual_readback")
        assert self.receipts and p==self.p
        if self.mode=="post_ack_race":self.current["tip"]["status"]="loss"
        return False if self.mode=="bad_visual" else True
    def compare_and_set(self,expected,dest):
        self.events.append("cas")
        assert digest(self.current)==expected
        if self.mode=="cas_false":return False
        self.pending=deepcopy(dest)
        return True
    def commit(self):
        self.events.append("commit")
        if self.mode=="commit_unknown":return False
        assert self.pending
        self.current=self.pending
        self.committed=True
        self.commits+=1
        return True
    def close(self):
        self.events.append("close")
        self.pending=None
    def read_claim(self,k):
        self.events.append("read_claim")
        return self.claims.get(k)
    def read_receipt(self,k):
        self.events.append("read_receipt")
        return deepcopy(self.receipts.get(k))

def setup(mode="ok"):
    p,o,v=package();io=FakeIO(p,mode);io.preview_hash=sha(v);return p,o,v,io

def run_tests():
    checks=0
    plan,o,v,io=setup()
    assert execute_once(plan,o,v,io)=="confirmed"
    assert io.events==["read","claim","lock","locked_read","edit","receipt","visual_readback",
                      "locked_read","cas","commit","read","close"]
    assert io.current["tip"]["status"]=="loss" and io.current["card"]["result"]=={"marks":{"0":"loss"},"ft":"0-2"}
    assert io.current["settlements"][0]["status"]=="loss" and io.current["settlements"][0]["profit"] is None
    assert io.current["settlements"][0]["settlement_id"]=="synthetic-existing-id"
    assert io.current["settlements"][0]["raw"]["telegram_image_result_verified"] is True
    assert recover_db_only(plan,o,v,io)=="already_confirmed" and io.edit_calls==1
    assert execute_once(plan,o,v,io)=="preflight_mismatch" and io.edit_calls==1
    checks+=3
    for mode,status in [
        ("claim_false","claim_unavailable"),("claim_int","claim_unavailable"),
        ("claim_error","preflight_blocked"),("lock_error","attempt_consumed_unknown"),
        ("race","claimed_snapshot_changed"),("timeout","attempt_consumed_unknown"),
        ("rate","attempt_consumed_ack_unverified"),("400","attempt_consumed_ack_unverified"),
        ("wrong_chat","attempt_consumed_ack_unverified"),("missing_chat","attempt_consumed_ack_unverified"),
        ("wrong_message","attempt_consumed_ack_unverified"),("wrong_caption","attempt_consumed_ack_unverified"),
        ("empty_photo","attempt_consumed_ack_unverified"),("bool_photo","attempt_consumed_ack_unverified"),
        ("wrong_ack_bool","attempt_consumed_ack_unverified"),("http200_only","attempt_consumed_ack_unverified"),
        ("missing_unique","attempt_consumed_ack_unverified"),("receipt_false","attempt_consumed_receipt_unavailable"),
        ("receipt_raise","attempt_consumed_unknown"),("bad_visual","ack_readback_unverified"),
        ("post_ack_race","post_ack_snapshot_changed"),("cas_false","ack_db_cas_failed"),
        ("commit_unknown","ack_db_commit_unknown"),("bad_readback_db","ack_db_readback_mismatch")]:
        p,o,v,io=setup(mode)
        assert execute_once(p,o,v,io)==status,(mode,io.events)
        assert io.edit_calls in (0,1)
        if mode!="bad_readback_db":assert io.commits==0
        # Any claimed attempt remains consumed on later recovery/execute.
        if io.claims and io.edit_calls:
            prior=io.edit_calls
            io.mode="ok"
            assert execute_once(p,o,v,io) in ("claim_unavailable","preflight_mismatch")
            assert io.edit_calls==prior
        checks+=1
    for mode in ("bad_visual","cas_false","commit_unknown"):
        p,o,v,io=setup(mode)
        assert execute_once(p,o,v,io)!="confirmed"
        assert io.edit_calls==1 and io.receipts and io.commits==0
        io.mode="ok"
        assert recover_db_only(p,o,v,io)=="confirmed"
        assert io.edit_calls==1 and io.commits==1
        checks+=1
    for mode in ("timeout","rate","receipt_false"):
        p,o,v,io=setup(mode);execute_once(p,o,v,io);io.mode="ok"
        assert recover_db_only(p,o,v,io)=="recovery_ack_unverified" and io.edit_calls==1
        checks+=1
    p,o,v,io=setup("cas_false");execute_once(p,o,v,io);io.mode="ok"
    io.current["card"]["entries"][0][1]["odds"]="99"
    assert recover_db_only(p,o,v,io)=="recovery_snapshot_mismatch" and io.edit_calls==1
    checks+=1
    for mutation in [
        lambda p:p.update(snapshot_sha256="0"*64),lambda p:p.update(preview_sha256="0"*64),
        lambda p:p.update(original_sha256="0"*64),lambda p:p["proposal"].update(sporting_status="win"),
        lambda p:p["expected"]["settlements"].clear(),
        lambda p:p["expected"]["settlements"][0]["raw"].update(telegram_edit_attempts=1),
        lambda p:p["expected"]["settlements"][0]["raw"].update(telegram_edit_attempts=False),
        lambda p:p["expected"]["settlements"][0]["raw"].update(telegram_edit_ok=True),
        lambda p:p["expected"]["settlements"][0]["raw"].update(telegram_edit_error="400 message not found"),
        lambda p:p["expected"]["settlements"][0].update(status="win"),
        lambda p:p["expected"]["settlements"][0].pop("tip_payload"),
        lambda p:p["expected"]["settlements"][0]["tip_payload"].update(telegram_msg_id=999),
        lambda p:p["expected"]["card"].update(result={})]:
        p,o,v,io=setup();old_digest=digest(p["expected"]);mutation(p)
        if digest(p["expected"]) != old_digest: p["snapshot_sha256"]=digest(p["expected"])
        assert execute_once(p,o,v,io)=="preflight_blocked" and not io.claims and io.edit_calls==0
        checks+=1
    p,o,v,io=setup();io.current["tip"]["odds"]="2"
    assert execute_once(p,o,v,io)=="preflight_mismatch" and io.edit_calls==0 and not io.claims;checks+=1
    p,o,v,io=setup();assert execute_once(p,o+b"changed",v,io)=="preflight_blocked" and not io.claims;checks+=1
    p,o,v,io=setup();assert execute_once(p,o,v+b"changed",io)=="preflight_blocked" and not io.claims;checks+=1
    p,o,v,io=setup();assert recover_db_only(p,o,v,io)=="recovery_claim_mismatch" and io.edit_calls==0;checks+=1
    p,o,v,io=setup("cas_false");execute_once(p,o,v,io);key=next(iter(io.receipts))
    io.receipts[key]["ack"]["message_id"]+=1;io.mode="ok"
    assert recover_db_only(p,o,v,io)=="recovery_ack_unverified" and io.edit_calls==1;checks+=1
    p,o,v,io=setup();other=deepcopy(p["proposal"]);other["official_url"]="https://example.invalid/changed"
    assert _claim_key(p["proposal"])==_claim_key(other);checks+=1
    print("Synthetic exact one-shot protocol checks passed:",checks)
    return checks
if __name__=="__main__":run_tests()

# A winning sporting proof is never authority to use this synthetic loss-only ledger writer.
win_plan,win_original,win_preview=package((1,1))
win_io=FakeIO(win_plan)
assert execute_once(win_plan,win_original,win_preview,win_io)=="preflight_blocked"
assert not win_io.claims and win_io.edit_calls==0 and win_io.commits==0
assert recover_db_only(win_plan,win_original,win_preview,win_io)=="recovery_blocked"
assert win_io.edit_calls==0 and win_io.commits==0
