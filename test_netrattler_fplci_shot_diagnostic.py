import copy
import unittest
from datetime import datetime, timezone, timedelta
from netrattler_fplci_shot_diagnostic import plan, PROOF
from netrattler_apif_history import verified_fixture_player_rows

NOW = datetime(2026,12,30,12,tzinfo=timezone.utc)
OBS = NOW - timedelta(minutes=2)
FX = {"fixture":{"id":1,"date":"2026-12-12T12:00:00Z","status":{"short":"FT"}},
      "league":{"id":9,"season":2026,"name":"League"},
      "teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}}}
IDENTITY = (1,9,2026,datetime(2026,12,12,12,tzinfo=timezone.utc),10,20)
def env(endpoint, parameters, rows):
    return {"get":endpoint,"parameters":parameters,"errors":[],
            "paging":{"current":1,"total":1},"results":len(rows),"response":rows}
def data():
    raw=[{"team":{"id":tid},"players":[{"player":{"id":tid*10+i,"name":f"Player{tid*10+i}"},
        "statistics":[{"games":{"minutes":90,"position":"D"},"shots":{"total":0,"on":0},
                       "goals":{"total":0}}]} for i in range(11)]} for tid in (10,20)]
    old = verified_fixture_player_rows(raw,FX)
    old[0]["shots"]=None
    return (env("fixtures",{"id":1,"timezone":"UTC"},[copy.deepcopy(FX)]),
            env("fixtures/players",{"fixture":1},raw),old)
class Tests(unittest.TestCase):
    def setUp(self):
        self.f,self.p,self.old=data()
    def run_plan(self, **kwargs):
        opts=dict(expected_identity=IDENTITY,observed_at=OBS,evaluated_at=NOW,
                  inventory=self.old,inventory_count=len(self.old),proof_columns_absent=True)
        opts.update(kwargs)
        return plan(self.f,200,self.p,200,**opts)
    def test_exact_zero_no_mutation(self):
        before=copy.deepcopy((self.f,self.p,self.old))
        result=self.run_plan()
        self.assertEqual(result["candidates"],[{"match_id":"apif:1","player_id":100,"proposed_null_values":{"shots":0}}])
        self.assertEqual(result["unchanged"],21)
        self.assertFalse(result["provider_signature_verified"])
        self.assertEqual(before,(self.f,self.p,self.old))
    def test_both_null(self):
        self.old[0]["shots_on"]=None
        self.assertEqual(self.run_plan()["candidates"][0]["proposed_null_values"],{"shots":0,"shots_on":0})
    def test_already_complete(self):
        self.old[0]["shots"]=0
        self.assertEqual(self.run_plan()["unchanged"],22)
    def test_conflict(self):
        self.old[0]["goals"]=1
        self.assertEqual(self.run_plan()["held"][0]["reason"],"existing_measurement_not_reproduced")
    def test_null_not_measured(self):
        self.p["response"][0]["players"][0]["statistics"][0]["shots"]["total"]=None
        self.assertEqual(self.run_plan()["held"][0]["reason"],"unmeasured_or_invalid_shot_pair")
    def test_numeric_string_not_explicit(self):
        self.p["response"][0]["players"][0]["statistics"][0]["shots"]["total"]="0"
        self.assertFalse(self.run_plan()["candidates"])
    def test_bool_not_explicit(self):
        self.p["response"][0]["players"][0]["statistics"][0]["shots"]["total"]=False
        with self.assertRaises(ValueError): self.run_plan()
    def test_large_raw_existing_stat_rounding(self):
        self.old[0]["goals"]=9007199254740992
        self.p["response"][0]["players"][0]["statistics"][0]["goals"]["total"]=9007199254740993
        self.assertEqual(self.run_plan()["held"][0]["reason"],"existing_measurement_not_reproduced")
    def test_large_raw_integer_rounding(self):
        self.p["response"][0]["players"][0]["statistics"][0]["shots"]["total"]=9007199254740993
        result=self.run_plan()
        self.assertEqual(result["held"][0]["reason"],"unmeasured_or_invalid_shot_pair")
        self.assertFalse(result["candidates"])
    def test_total_below_sot(self):
        self.old[0]["shots_on"]=None
        self.p["response"][0]["players"][0]["statistics"][0]["shots"]["on"]=1
        self.assertFalse(self.run_plan()["candidates"])
    def test_wrong_echo(self):
        self.p["parameters"]["id"]=1
        with self.assertRaises(ValueError): self.run_plan()
    def test_wrong_fixture(self):
        self.f["response"][0]["fixture"]["id"]=2
        with self.assertRaises(ValueError): self.run_plan()
    def test_non_final(self):
        self.f["response"][0]["fixture"]["status"]["short"]="LIVE"
        with self.assertRaises(ValueError): self.run_plan()
    def test_wrong_teams(self):
        self.f["response"][0]["teams"]["home"]["id"]=99
        with self.assertRaises(ValueError): self.run_plan()
    def test_bad_page(self):
        self.p["paging"]["total"]=2
        with self.assertRaises(ValueError): self.run_plan()
    def test_short_squad(self):
        self.p["response"][0]["players"].pop()
        with self.assertRaises(ValueError): self.run_plan()
    def test_duplicate_participant(self):
        self.p["response"][0]["players"].append(copy.deepcopy(self.p["response"][0]["players"][0]))
        with self.assertRaises(ValueError): self.run_plan()
    def test_duplicate_inventory(self):
        self.old.append(copy.deepcopy(self.old[0]))
        with self.assertRaises(ValueError): self.run_plan()
    def test_inventory_count(self):
        with self.assertRaises(ValueError): self.run_plan(inventory_count=100)
    def test_stale(self):
        with self.assertRaises(ValueError): self.run_plan(observed_at=NOW-timedelta(days=2))
    def test_future(self):
        with self.assertRaises(ValueError): self.run_plan(observed_at=NOW+timedelta(seconds=1))
    def test_conflicting_context(self):
        self.old[0]["is_home"]=False
        self.assertEqual(self.run_plan()["held"][0]["reason"],"native_context_mismatch")
    def test_partial_proof(self):
        self.old[0][PROOF[0]]=10
        self.assertEqual(self.run_plan()["held"][0]["reason"],"compact_proof_present")
    def test_missing_proof_schema_attestation(self):
        res=self.run_plan(proof_columns_absent=False)
        self.assertEqual(len(res["held"]),22)
    def test_proof_schema_all_null(self):
        for row in self.old:
            row.update({k:None for k in PROOF})
        self.assertEqual(len(self.run_plan(proof_columns_absent=False)["candidates"]),1)
    def test_absent_inventory_row(self):
        self.old.pop()
        self.assertEqual(self.run_plan()["missing_roster_ids"],[210])
    def test_old_player_missing_from_roster(self):
        self.old[0]["player_id"]=999
        with self.assertRaises(ValueError): self.run_plan()

if __name__ == "__main__":
    unittest.main()
