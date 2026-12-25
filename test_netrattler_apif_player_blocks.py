import unittest
from unittest.mock import Mock,patch
from copy import deepcopy
import netrattler_apif_history as m

FX={"fixture":{"id":7,"date":"2025-06-01T10:00:00Z","status":{"short":"FT"}},"teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}},"league":{"id":39,"name":"League","season":2024}}
def sample():
    return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+p,"name":str(p)},
        "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for p in range(11)]} for tid in (10,20)]

class PlayerBlocks(unittest.TestCase):
    def test_squad_two_sides(self):
        rows=m.verified_fixture_player_rows(sample(),FX)
        self.assertEqual(len(rows),22)
        self.assertTrue(all(r["shots"]==0 and r["shots_on"] is None for r in rows))
    def test_partial_and_duplicate(self):
        a=sample();self.assertEqual(m.verified_fixture_player_rows(a[:1],FX),[])
        a[1]["players"].pop();self.assertEqual(m.verified_fixture_player_rows(a,FX),[])
        a=sample();a[1]["players"][0]["player"]["id"]=a[0]["players"][0]["player"]["id"]
        self.assertEqual(m.verified_fixture_player_rows(a,FX),[])
    def test_per_stat_unique_15(self):
        base=m.verified_fixture_player_rows(sample(),FX)[0]
        rows=[dict(base,match_id=f"apif:{i}") for i in range(15)]
        self.assertEqual(m.observed_player_stat_coverage(rows+rows)["shots"],1)
        self.assertEqual(m.observed_player_stat_coverage(rows)["shots_on"],0)
        self.assertEqual(m.observed_player_stat_coverage(rows+[dict(rows[0],shots=2)])["shots"],0)
        self.assertEqual(m.observed_player_stat_coverage([dict(r,minutes=0) for r in rows])["shots"],0)
    def test_retry_actual_budget(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=1;imp.api_key="test"
        with patch.object(m.requests,"get",side_effect=m.requests.exceptions.Timeout()) as get:
            self.assertEqual(imp.api("/fixtures",{}),[])
            self.assertEqual(get.call_count,1);self.assertEqual(imp.calls,1)
    def test_existing_marker_no_repeat_request(self):
        imp=m.Importer.__new__(m.Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100
        future=deepcopy(FX);future["fixture"]["status"]["short"]="NS"
        def api(path,params):
            imp.calls+=1
            if path=="/fixtures":return [FX] if "team" in params else [future]
            raise AssertionError("Existing exact fixture must not refetch")
        imp.api=Mock(side_effect=api);imp.rest=Mock(return_value=[{"player_id":1000}]);imp.capacity=Mock(return_value=100)
        imp.save=Mock(side_effect=AssertionError("No writes expected"))
        report=imp.run()
        self.assertEqual(report["player_calls"],0);self.assertEqual(report["existing_coverage_unknown"],1)
        self.assertEqual(report["newly_inserted_sample_at_least15_by_stat"]["shots"],0)
if __name__=="__main__":unittest.main()
