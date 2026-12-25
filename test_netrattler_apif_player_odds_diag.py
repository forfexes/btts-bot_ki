"""Offline regression of bounded capture in the existing APIF odds diagnostic."""
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

import requests


class PlayerOddsDiagnosticQA(unittest.TestCase):
    def test_same_existing_requests_collect_bounded_original_values(self):
        source = Path(__file__).with_name("netrattler_apif_player_odds_diag.py").read_text()
        fx = [{"fixture":{"id":i,"status":{"short":"NS"}},
               "league":{"id":39},"teams":{"home":{"name":"Home"},"away":{"name":"Away"}}}
              for i in (11,12,13)]
        label = "Home Player Shots"
        def market(fid):
            return {"fixture":{"id":fid},"update":"2026-12-25T08:15:00Z",
                    "bookmakers":[{"id":2,"name":"Offline book","bets":[
                       {"id":1234,"name":label,"values":[
                           {"value":"Test Player - Over 1.5","odd":"1.95"},
                           {"value":"Other Player - Under 1.5","odd":"2.10","suspended":False},
                           {"value":"Third Player - Over 2.5","odd":"2.35"},
                       ]},{"id":1235,"name":"Unrelated Market","values":[
                           {"value":"Ignore me","odd":"1.95"}]}]}]}
        calls = []
        class Response:
            def __init__(self,payload): self.payload=payload
            def json(self): return {"response":self.payload}
        def get(url,params,**kwargs):
            calls.append((url,dict(params)))
            if url.endswith("/odds/bets"): return Response([])
            if url.endswith("/fixtures"): return Response(fx)
            if url.endswith("/odds"):
                fid=params["fixture"]
                return Response([market(999),market(fid),market(fid)])
            raise AssertionError("Unexpected HTTP call")
        priority=types.SimpleNamespace(PRIORITY={39})
        scorers=types.SimpleNamespace(observed_scorer_quotes=lambda *a,**k:[])
        with patch.dict("os.environ",{"API_FOOTBALL_KEYS":"offline-test","SUPABASE_URL":"",
                                       "SUPABASE_KEY":"","SUPABASE_SERVICE_ROLE_KEY":""}), \
             patch.dict(sys.modules,{"netrattler_apifootball_players":priority,
                                    "netrattler_apif_scorer_quotes":scorers}), \
             patch.object(requests,"get",side_effect=get), \
             patch.object(requests,"post") as post:
            exec(compile(source,"netrattler_apif_player_odds_diag.py","exec"),{})
        self.assertEqual(len(calls),9)  # 1 catalogue, 2 fixture days, 6 existing odds calls
        self.assertEqual(post.call_count,1)
        payload=post.call_args.kwargs["json"]["info"]
        samples=payload["player_market_samples"]
        self.assertEqual(set(samples),{label.casefold()})
        self.assertEqual([x["fixture_id"] for x in samples[label.casefold()]],[11,12])
        first=samples[label.casefold()][0]
        self.assertEqual(first["bookmaker_id"],2)
        self.assertEqual(first["market_id"],1234)
        self.assertEqual(first["provider_update"],"2026-12-25T08:15:00Z")
        self.assertEqual(first["values"],[
            {"value":"Test Player - Over 1.5","odd":"1.95"},
            {"value":"Other Player - Under 1.5","odd":"2.10","suspended":False}])
        self.assertNotIn("player_id",first["values"][0])


if __name__=="__main__":
    unittest.main()
