"""Exact receipt-only AutoML promotion with later untouched evaluation."""
import copy
import unittest
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import netrattler_autolearn_v36 as m

def event(i, y=None, fixture=None):
    kickoff=datetime(2026,1,1,15,tzinfo=timezone.utc)+timedelta(days=i)
    issue=kickoff-timedelta(hours=10)
    settle=kickoff+timedelta(hours=2)
    y=i%2 if y is None else y
    fid=str(10000+i if fixture is None else fixture)
    return {"event_id":f"{i+1:040x}", "tip_date":kickoff.date().isoformat(),
            "legs":1,"builder_type":"single","outcome":y,"settled_at":settle.isoformat(),"odds":2.0,
            "probability":.7 if i%2 else .3,"market":"btts","league":"A",
            "payload":{"created_at":issue.isoformat(),"issued_at":issue.isoformat(),"settled_at":settle.isoformat(),
                       "legs_payload":[{"result_source":"apifootball_settlement",
                                        "result_fixture_id":fid,"status":"win" if y else "loss",
                                        "result_evidence_kind":"score",
                                        "result_native_receipt":{"provider":"api-football","fixture_id":fid,"home_id":"10","away_id":"20","kickoff":kickoff.isoformat(),"status":"FT","observed_measurement":{"ft":[2,1] if y else [0,1]}},
                                        "leg":{"fixture_id":fid,"fixture_provider":"api-football","home_id":"10","away_id":"20","quote_id":"quote:"+fid,"category":"btts","selection":"YES","bookmaker":"pinnacle","odds":2.0,"quote_observed":True,"price_estimated":False,
                                               "kickoff":kickoff.isoformat(),
                                               "quote_observed_at":(issue-timedelta(hours=1)).isoformat()}}]}}

def rows(n=140):
    return [m._canonical_event(event(i)) for i in range(n)]

class T(unittest.TestCase):
    def test_exact_receipt_preissue_and_early_tip(self):
        e=event(0)
        e["tip_date"]="2025-12-31"
        row=m._canonical_event(e)
        self.assertEqual(row["promotion_receipt"]["fixture_day"],"2026-01-01")
        self.assertEqual(row["promotion_receipt"]["fixtures"],["api-football:10000"])

    def test_missing_mismatch_outcome_and_timestamps_never_promotable(self):
        for variant in ("no_legs","wrong_id","generic_source","no_quote","late_issue","wrong_outcome","no_settle","no_provider","wrong_native_team","player_unproven","no_native"):
            e=event(0); p=e["payload"]; leg=p["legs_payload"][0]
            if variant=="no_legs": p["legs_payload"]=[]
            if variant=="wrong_id": leg["result_fixture_id"]="999"
            if variant=="generic_source": leg["result_source"]="match_results"
            if variant=="no_quote": leg["leg"].pop("quote_observed_at")
            if variant=="late_issue": p["issued_at"]=leg["leg"]["kickoff"]
            if variant=="wrong_outcome": leg["status"]="win"
            if variant=="no_settle": p.pop("settled_at")
            if variant=="no_provider": leg["leg"].pop("fixture_provider")
            if variant=="wrong_native_team": leg["result_native_receipt"]["away_id"]="90"
            if variant=="player_unproven": leg["result_evidence_kind"]="player"
            if variant=="no_native": leg.pop("result_native_receipt")
            with self.subTest(variant=variant):
                self.assertIsNone(m._canonical_event(e)["promotion_receipt"])

    def test_immutable_issue_and_complete_single_observed_price_required(self):
        for variant in ("created_only","unverified_quote","estimated","price_mismatch","formula","combo","bad_category","bad_measurement"):
            e=event(0);p=e["payload"]; item=p["legs_payload"][0];leg=item["leg"]
            if variant=="created_only": p.pop("issued_at")
            if variant=="unverified_quote": leg["quote_observed"]=False
            if variant=="estimated": leg["price_estimated"]=True
            if variant=="price_mismatch": e["odds"]=3.0
            if variant=="formula": p["formula_only"]=True
            if variant=="combo": e["legs"]=2;e["builder_type"]="builder";p["legs_payload"].append(copy.deepcopy(item))
            if variant=="bad_category":leg.pop("category")
            if variant=="bad_measurement":item["result_native_receipt"]["observed_measurement"]={"ft":[1,1]}
            with self.subTest(variant=variant):
                self.assertIsNone(m._canonical_event(e)["promotion_receipt"])

    def test_closing_move_neutral_in_training_vector_and_runtime_policy_path(self):
        import netrattler_runtime_policy as policy
        e=event(0);e["payload"]["closing_move"]=.9
        learned=m._canonical_event(e)
        idx=m.NUMERIC_FEATURES.index("closing_move")
        self.assertEqual(learned["closing_move"],0)
        self.assertEqual(m._vector({**learned,"closing_move":.9})[idx],0)
        with patch.object(policy,"_v36_automl_predict",return_value=None) as predict, \
             patch.object(policy,"calibration_probability",return_value=.5), \
             patch.object(policy,"source_weight",return_value=1), \
             patch.object(policy,"market_weight",return_value=1), \
             patch.object(policy,"league_weight",return_value=1), \
             patch.object(policy,"builder_weight",return_value=1):
            policy.adjust_probability(.5,market="btts",odds=2)
        raw=predict.call_args.args[0]
        self.assertNotIn("closing_move",raw)
        self.assertEqual(m._runtime_row({**raw,"closing_move":.99})["closing_move"],0)
        self.assertEqual(m._vector(m._runtime_row(raw))[idx],0)

    def test_duplicate_fixture_overlap_removed_without_label_choice(self):
        r=rows(5)
        dup=m._canonical_event(event(10,fixture=10000))
        r.append(dup)
        self.assertEqual(len(m._independent_receipt_rows(r)),4)
        self.assertTrue(all("api-football:10000" not in x["promotion_receipt"]["fixtures"] for x in m._independent_receipt_rows(r)))

    def test_exact_event_dedupe_not_odds_or_outcome(self):
        e=event(2); other=event(3); other["tip_date"]=e["tip_date"]; other["outcome"]=e["outcome"];other["probability"]=e["probability"]
        other["payload"]["legs_payload"][0]["status"]="loss"
        other["payload"]["legs_payload"][0]["result_native_receipt"]["observed_measurement"]={"ft":[0,1]}
        class DB:
            enabled=True
            def get(self,*args,**kw):return [e,copy.deepcopy(e),other]
        got=m.load_training_rows(DB())
        self.assertEqual(len(got),2)
        self.assertEqual(len(m._independent_receipt_rows(got)),2)

    def test_eval_labels_never_change_serialized_fit_or_calibration(self):
        original=rows()
        c=m._fit_candidate(original)
        self.assertIsNotNone(c)
        metrics=c["metrics"]
        self.assertEqual(metrics["evaluation_scheme"],m.PROMOTION_EVALUATION)
        self.assertGreaterEqual(metrics["evaluation_samples"],10)
        self.assertLess(metrics["fit_last_fixture_day"],metrics["evaluation_start_day"])
        self.assertLess(m._aware_time(metrics["fit_last_settlement"]),m._aware_time(metrics["evaluation_cutoff"]))
        modified=copy.deepcopy(original)
        for row in modified:
            if row["promotion_receipt"]["fixture_day"]>=metrics["evaluation_start_day"]:
                row["y"]=1-row["y"]
        d=m._fit_candidate(modified)
        for key in ("coef","intercept","calibration_coef","calibration_intercept","mean","scale"):
            self.assertEqual(c[key],d[key])
        self.assertNotEqual(c["metrics"]["brier"],d["metrics"]["brier"])
        evaluation=[row for row in original if row["promotion_receipt"]["fixture_day"]>=metrics["evaluation_start_day"]]
        runtime=m._metrics([row["y"] for row in evaluation],[m._predict_model(c,m._vector(row)) for row in evaluation])
        self.assertEqual(runtime["brier"],metrics["brier"])
        self.assertEqual(runtime["logloss"],metrics["logloss"])

    def test_delayed_historical_outcomes_excluded_before_issuance(self):
        r=rows()
        r[0]["promotion_receipt"]["settled_at"]="2026-12-31T00:00:00+00:00"
        c=m._fit_candidate(r)
        self.assertIsNotNone(c)
        r[0]["y"]=1-r[0]["y"]
        d=m._fit_candidate(r)
        for key in ("coef","intercept","calibration_coef","calibration_intercept","mean","scale"):
            self.assertEqual(c[key],d[key])

    def test_missing_proof_does_not_promote_or_write(self):
        class DB:
            enabled=True
            def get(self,table,**kw):
                if table=="netrattler_learning_events":
                    es=[event(i) for i in range(100)]
                    for e in es:e["payload"]={}
                    return es
                return []
            def upsert(self,*args): raise AssertionError("must not promote")
        with patch.object(m,"_safe_json_load",return_value={}),patch.object(m,"_atomic_json_write") as write:
            report=m.train_and_promote(DB())
        self.assertEqual(report["groups"]["global"]["status"],"not_trainable")
        self.assertEqual(report["groups"]["global"]["independent_receipt_rows"],0)
        self.assertEqual(write.call_count,2)

    def test_new_single_champion_not_applied_to_combos(self):
        champ={"metrics":{"evaluation_scheme":m.PROMOTION_EVALUATION}}
        with patch.object(m,"_load_runtime_registry",return_value={"models":{"global":champ}}),patch.object(m,"_predict_model",return_value=.6) as runtime:
            self.assertIsNone(m.predict_probability({"probability":.5,"odds":2,"legs":2,"builder_type":"builder"}))
            runtime.assert_not_called()
            self.assertEqual(m.predict_probability({"probability":.5,"odds":2,"legs":1,"builder_type":"single"}),.6)

    def test_promotion_requires_comparable_legacy_champion(self):
        metrics={"evaluation_scheme":m.PROMOTION_EVALUATION,"evaluation_fingerprint":"proof",
                 "brier":.1,"logloss":.2,"baseline_brier":.2,"baseline_logloss":.4}
        self.assertEqual(m._promote({"metrics":metrics},None),(True,"first-champion"))
        self.assertEqual(m._promote({"metrics":metrics},{"metrics":{"brier":.4}}),(False,"champion-comparable-holdout-unavailable"))
        self.assertEqual(m._promote({"metrics":{"brier":.1}},None),(False,"independent-fixture-evaluation-unavailable"))
        metrics.update(champion_same_holdout_brier=.2,champion_same_holdout_logloss=.4)
        self.assertTrue(m._promote({"metrics":metrics},{"metrics":{}})[0])

if __name__=="__main__":
    unittest.main()
