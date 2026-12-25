from unittest.mock import Mock,patch
from copy import deepcopy
from datetime import datetime,timezone
import unittest
import netrattler_apif_history as m

FX={"fixture":{"id":7,"date":"2025-06-01T10:00:00Z","status":{"short":"FT"}},"teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}},"league":{"id":39,"name":"League","season":2024}}
def sample():
    return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+p,"name":str(p)},
        "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for p in range(11)]} for tid in (10,20)]

class Tests(unittest.TestCase):
    def test_compact_source_ids_and_nulls(self):
        rows=m.verified_fixture_player_rows(sample(),FX)
        proof=m.compact_fixture_observations(rows,FX,"2025-06-02")
        self.assertEqual(len(proof),22); self.assertTrue(all(m.compact_receipt_valid(r) for r in proof))
        self.assertEqual({(r["apif_team_id"],r["apif_opponent_team_id"]) for r in proof},{(10,20),(20,10)})
        self.assertTrue(all(r["shots"]==0 and r["shots_on"] is None for r in proof))
        self.assertTrue(m.compact_receipt_valid(dict(proof[0],apif_kickoff_utc="2025-06-01T10:00:00Z")))
        self.assertFalse(m.compact_receipt_valid(dict(proof[0],shots=1)))
        self.assertFalse(m.compact_receipt_valid(dict(proof[0],apif_team_id=20)))
    def test_invalid_fixture_side_and_recent(self):
        rows=m.verified_fixture_player_rows(sample(),FX)
        self.assertEqual(m.compact_fixture_observations(rows,FX,"2025-06-01"),[])
        self.assertEqual(m.compact_fixture_observations([dict(rows[0],is_home=False)],FX,"2025-06-02"),[])
        self.assertEqual(m.compact_fixture_observations([dict(rows[0],match_id="apif:8")],FX,"2025-06-02"),[])
    def test_runner_existing_transport_and_insert_only(self):
        for enabled in ("0","1"):
            imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100
            future=deepcopy(FX);future["fixture"]["status"]["short"]="NS";future["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
            def api(path,params):
                imp.calls+=1
                if path=="/fixtures":return [FX] if "team" in params else [future]
                if path=="/fixtures/players":return sample()
                raise AssertionError("No extra provider call")
            imp.api=Mock(side_effect=api)
            imp.rest=Mock(side_effect=lambda table,params: [] if table=="fplci_player_match" else [{"fixture_id":7}])
            imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
            imp.capacity=Mock(return_value=100)
            with patch.dict("os.environ",{"APIF_CAPTURE_COMPACT_PROOF":enabled}):
                result=imp.run()
            self.assertEqual(result["player_calls"],1);self.assertEqual(result["api_calls"],6);self.assertEqual(len(imp.save.call_args_list),2)
            inserted=imp.save.call_args_list[0].args[1]
            self.assertEqual("apif_observation_sha256" in inserted[0],enabled=="1")
            self.assertEqual(result["inserted_valid_compact_observations"],22 if enabled=="1" else 0)
    def test_missing_columns_pauses_before_player_fetch(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100
        future=deepcopy(FX);future["fixture"]["status"]["short"]="NS";future["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
        def api(path,params):
            imp.calls+=1
            if path=="/fixtures":return [FX] if "team" in params else [future]
            raise AssertionError("Schema missing; no player request allowed")
        response=Mock(status_code=400)
        response.json.return_value={"code":"42703","message":"column apif_team_id does not exist"}
        error=m.requests.HTTPError(response=response)
        imp.api=Mock(side_effect=api)
        def rest(table,params):
            if table=="fplci_player_match":
                self.assertIn("apif_team_id",params["select"])
                raise error
            return [{"fixture_id":7}]
        imp.rest=Mock(side_effect=rest);imp.save=Mock(side_effect=AssertionError("No writes"))
        imp.capacity=Mock(return_value=100)
        with patch.dict("os.environ",{"APIF_CAPTURE_COMPACT_PROOF":"1"}):
            result=imp.run()
        self.assertTrue(result["compact_capture_schema_unavailable"])
        self.assertEqual(result["player_calls"],0);self.assertEqual(result["api_calls"],5)
        self.assertEqual(imp.rest.call_count,2)
        response.json.return_value={"code":"42501","message":"permission denied"}
        self.assertFalse(m.compact_columns_missing(error))
    def test_native_player_source_team_type(self):
        wrong=sample();wrong[0]["team"]["id"]=10.0
        self.assertEqual(m.verified_fixture_player_rows(wrong,FX),[])
if __name__=="__main__":unittest.main()
