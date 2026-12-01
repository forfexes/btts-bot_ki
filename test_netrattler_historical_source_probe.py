import unittest
from copy import deepcopy
from netrattler_historical_source_probe import parse_history, probe

FX = {"fixtureId":"id123","sportId":10,"statusId":2,"hasOdds":True,
      "startTime":"2026-01-02T16:00:00Z"}
S = {"price":1.8,"createdAt":"2026-01-02T15:00:00Z","active":True}
def payload(snaps):
    return {"fixtureId":"id123","bookmakers":{"22bet":{"markets":{"101":{"outcomes":{
      "101":{"players":{"0":snaps,"42":[S]}}}}}}}}

class HistoryTest(unittest.TestCase):
    def test_duplicate_and_player_identity(self):
        rows, stats = parse_history(FX,payload([S,S]))
        self.assertEqual(len(rows),2)
        self.assertEqual(stats["duplicates"],1)
        self.assertEqual({r["player_id"] for r in rows},{"0","42"})
    def test_no_future_leak_or_state_loss(self):
        later = {**S,"createdAt":"2026-01-02T17:00:00Z","active":False}
        rows,_ = parse_history(FX,payload([S,later]))
        self.assertEqual(len(rows),3)
        self.assertEqual(sum(not r["pre_match"] for r in rows),1)
        self.assertEqual(sum(not r["active"] for r in rows),1)
    def test_invalid_prices_and_timestamps(self):
        rows, stats = parse_history(FX,payload([{**S,"price":"NaN"},{**S,"price":True},{**S,"price":1},{**S,"createdAt":"2026-01-02"}]))
        self.assertEqual(len(rows),1)
        self.assertEqual(stats["invalid"],4)
    def test_wrong_fixture_and_live_rejected(self):
        bad = deepcopy(FX); bad["statusId"]=1
        with self.assertRaises(ValueError): parse_history(bad,payload([S]))
        data=payload([S]); data["fixtureId"]="id456"
        with self.assertRaises(ValueError): parse_history(FX,data)
    def test_live_shape_not_history(self):
        with self.assertRaises(ValueError): parse_history(FX,{"fixtureId":"id123","bookmakerOdds":{}})
    def test_max_two_provider_calls(self):
        calls=[]
        def get(path,params):
            calls.append((path,params))
            return [FX] if path=="fixtures" else payload([S])
        result=probe("2026-01-02",get)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0][1]["statusId"],2)
        self.assertEqual(calls[1][1]["bookmakers"],"22bet,1xbet,pinnacle")
        self.assertEqual(result["rows"],2)
    def test_no_finished_fixture_no_history_request(self):
        calls=[]
        def get(path,params):
            calls.append(path)
            return [{**FX,"statusId":1}]
        with self.assertRaises(ValueError): probe("2026-01-02",get)
        self.assertEqual(calls,["fixtures"])

if __name__=="__main__": unittest.main()
