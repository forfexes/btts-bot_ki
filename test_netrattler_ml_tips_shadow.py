"""Source-scoped ml_tips shadow labels never become active learning events."""
import json
import unittest
from unittest.mock import patch,Mock
import netrattler_learning_engine as m

def row(i, result="won", settled=True, **kw):
    x={"id":i,"match_id":str(100+i),"settled":settled,"result":result,
       "settled_at":"2026-12-20T22:00:00+00:00","actual_score":"2:1",
       "market":"btts","tip":"YES","odds":2.0,"probability":.6}
    x.update(kw);return x

class T(unittest.TestCase):
    def test_exact_terminal_contract_and_no_fixture_claim(self):
        rows=[row(1),row(2,"lost",actual_score="0-1"),
              row(3,"win",False,settled_at=None,actual_score=None),
              row(4,"loss",False,settled_at=None,actual_score=None),
              row(5,None,False),row(6,"won",True,settled_at=None),
              row(7,"win",True),row(8,"lost",True,actual_score="2:1",market="over25")]
        r=m.ml_tips_terminal_shadow(rows)
        self.assertEqual((r["rows"],r["stored_terminal"],r["won"],r["lost"]),(8,3,1,2))
        self.assertEqual((r["unverified_result"],r["pending"],r["invalid_terminal"]),(2,1,2))
        self.assertEqual(r["score_consistency"],{"checked":3,"disagreement":1})
        self.assertEqual(r["by_market"]["btts"],{"won":1,"lost":1})
        self.assertIsNone(r["independent_fixture_count"])
        self.assertFalse(r["weights_eligible"]);self.assertFalse(r["promotion_eligible"])
        self.assertNotIn("event_id",json.dumps(r))

    def test_duplicate_source_pk_excluded_without_cross_table_dedupe(self):
        r=m.ml_tips_terminal_shadow([row(1),row(1,match_id="different"),row(2,match_id="different")])
        self.assertEqual(r["duplicate_source_id"],2)
        self.assertEqual(r["stored_terminal"],1)

    def test_actual_learning_cycle_reports_ml_only_in_local_shadow(self):
        ml=[row(1),row(2,"lost"),row(3,"win",False)]
        # Same numeric id in different table is independent; ML shadow cannot
        # overwrite or collapse existing active event.
        active={"id":1,"status":"win","date":"2026-12-20","match":"Other vs Different",
                "market":"btts","tip":"YES","odds":2.0,"probability":.6}
        class DB:
            enabled=True
            def __init__(self):self.calls=[];self.writes=[]
            def get(self,table,**kw):
                self.calls.append(table)
                if table=="tips":return [active]
                if table=="ml_tips":return ml
                return []
            def upsert(self,table,rows,key):self.writes.append((table,rows,key))
            def patch(self,*args):pass
        db=DB();shadow_file,policy_file=Mock(),Mock()
        with patch.object(m,"ML_TIPS_SHADOW_FILE",shadow_file),patch.object(m,"POLICY_FILE",policy_file),patch.object(m,"log"):
            policy=m.run_learning_cycle(db)
        shadow=json.loads(shadow_file.write_text.call_args.args[0])
        self.assertEqual(shadow["stored_terminal"],2)
        self.assertEqual(db.calls.count("ml_tips"),1)
        learning=[x for x in db.writes if x[0]=="netrattler_learning_events"][0][1]
        expected=m.build_learning_events([active],[])
        self.assertEqual(len(learning),1);self.assertEqual(learning[0]["event_id"],expected[0]["event_id"])
        self.assertEqual(learning[0]["payload"]["match"],active["match"])
        self.assertNotIn("ml_tips_shadow",policy)
        self.assertNotIn("stored_terminal",json.dumps(policy))

if __name__=="__main__":
    unittest.main()
