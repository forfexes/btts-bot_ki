"""Offline aggregate-only scorer evidence coverage, never a learning gate."""
import copy
import json
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch
import netrattler_learning_engine as E

def scorer(i,proof=None):
    return {"settlement_id":str(i),"tip_id":str(i),"market_group":"scorer","status":"loss",
            "odds":2.,"stake":1.,"profit":-1.,"tip_date":"2026-12-10","settled_at":"2026-12-10T21:00:00Z",
            "leg_count":1,"raw":{} if proof is None else {"native_scorer_result":proof},
            "tip_payload":{"tip_id":str(i),"market":"scorer","league":"Test League","player_name":"Synthetic Athlete",
                           "source":"Synthetic Source","date":"2026-12-10","probability":70,"odds":2.,"units":1}}
def team():
    return {"tip_id":"team","market":"btts","league":"Test League","source":"Synthetic Source",
            "date":"2026-12-09","probability":70,"odds":2.,"units":1,"status":"win",
            "settled_at":"2026-12-09T21:00:00Z"}
class FakeDB:
    enabled=True
    def __init__(self,rows):self.rows=rows;self.trace=[]
    def get(self,table,**kwargs):
        self.trace.append(("get",table,copy.deepcopy(kwargs)))
        return [team()] if table=="tips" else self.rows if table=="netrattler_settlements" else []
    def upsert(self,table,rows,key):self.trace.append(("upsert",table,copy.deepcopy(rows),key))
    def patch(self,table,filters,body):self.trace.append(("patch",table,copy.deepcopy(filters),copy.deepcopy(body)))
class Frozen(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,12,29,17,0,0,tzinfo=timezone.utc)
class ScorerShadow(TestCase):
    def test_shadow_aggregate_only(self):
        rows=[scorer(1),scorer(2,{"unvalidated":True}),scorer(2,{"unvalidated":True}),scorer(3),
              {**scorer(4),"status":"pending"},{**scorer(5,{"unvalidated":True}),"market_group":"btts","tip_payload":team()}]
        tips=[team(),{**scorer(1)["tip_payload"],"status":"win"}]
        initial=copy.deepcopy((tips,rows))
        converted=[E.settlement_as_tip(r) for r in rows]
        events=list({e["event_id"]:e for e in E.build_learning_events(tips+converted,[])}.values())
        report=E.scorer_receipt_shadow(tips,zip(rows,converted),events)
        hypothetical=report.pop("hypothetical_missing_object_omission_only")
        self.assertEqual(report,{"terminal_scorer_event_keys":3,"terminal_scorer_settlement_rows":4,
            "keys_with_retained_native_scorer_object":1,"keys_without_retained_native_scorer_object":2,
            "keys_with_conflicting_outcomes":1})
        self.assertEqual(hypothetical,{"actual_deduped_events":5,"actual_deduped_scorer_events":3,
            "events_if_omitted":3,"scorer_events_if_omitted":1,"removed_win_labels":0,"removed_loss_labels":2,
            "other_market_global_bins_sharing_removed_labels":1,"other_market_league_bins_sharing_removed_labels":1,
            "other_market_sources_sharing_removed_labels":1,"risk_input_event_count_delta":-2})
        self.assertEqual((tips,rows),initial)
        self.assertNotIn("Synthetic",str(hypothetical))
    def _run(self, *, fail_log=False):
        db=FakeDB([scorer(i) for i in range(1,9)])
        logs=[]
        def log(message,level="INFO"):
            if fail_log and message.startswith("Scorer evidence shadow"):
                raise OSError("synthetic diagnostic-only logger failure")
            logs.append(message)
        with TemporaryDirectory() as p,patch.object(E,"POLICY_FILE",Path(p)/"policy.json"),patch.object(E,"ML_TIPS_SHADOW_FILE",Path(p)/"ml.json"),patch.object(E,"UTC_NOW",return_value="2026-12-29T17:00:00Z"),patch.object(E,"datetime",Frozen),patch.object(E,"log",side_effect=log):
            policy=E.run_learning_cycle(db)
            stored=json.loads((Path(p)/"policy.json").read_text())
        self.assertEqual(stored,policy)
        return db.trace,policy,logs
    def test_normal_and_failed_diagnostic_have_same_policy_and_db_trace(self):
        trace,policy,logs=self._run()
        self.assertEqual(policy["weights"]["market"]["scorer"]["samples"],8)
        self.assertEqual(policy["weights"]["market"]["btts"]["samples"],1)
        self.assertEqual(policy["calibration"]["global|all|0.70"]["samples"],9)
        self.assertEqual(policy["risk"]["mode"],"protect")
        operations=[(a,b) for a,b,*_ in trace]
        self.assertEqual(operations,[("get","tips"),("get","ml_tips"),("get","prop_picks"),
            ("get","netrattler_builder_picks"),("get","netrattler_settlements"),("get","netrattler_clv_events"),
            ("get","netrattler_source_candidates"),("get","netrattler_learning_events"),
            ("upsert","netrattler_learning_events"),("upsert","netrattler_learning_weights"),
            ("upsert","netrattler_calibration_bins"),("upsert","netrattler_risk_state"),
            ("upsert","netrattler_policy_snapshots"),("patch","netrattler_policy_snapshots"),("patch","netrattler_policy_snapshots")])
        self.assertTrue(any("object presence NOT proof" in x for x in logs))
        self.assertEqual((trace,policy),self._run(fail_log=True)[:2])
        with patch.object(E,"scorer_receipt_shadow",side_effect=RuntimeError("synthetic diagnostic failure")):
            self.assertEqual((trace,policy),self._run()[:2])
            self.assertEqual((trace,policy),self._run(fail_log=True)[:2])
if __name__=="__main__":main()
