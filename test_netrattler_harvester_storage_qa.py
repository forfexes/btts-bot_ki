import json
import os
import unittest
from unittest.mock import patch
import netrattler_all_source_harvester as h

class StorageTest(unittest.TestCase):
    env = {"NETRATTLER_ROUTE_TABLES": "player_match_stats", 
           "V2_SUPABASE_URL":"https://archive.example","V2_SUPABASE_SERVICE_KEY":"mock-archive"}

    def test_routed_write_projects_only_wire_payload_and_uses_safe_duplicate_policy(self):
        rows = [{"source":"StatsBombOpenData", "raw":{"keep":True}, "data_hash":"abc", "shots":2}]
        with patch.dict(os.environ,self.env,clear=True), patch.object(h,"SUPABASE_URL","https://main.example"), patch.object(h.requests,"post") as post:
            post.return_value.status_code=201
            self.assertEqual(h.sb_insert("player_match_stats",rows,on_conflict="data_hash"),(1,0))
        args,kw=post.call_args
        self.assertEqual(args[0],"https://archive.example/rest/v1/player_match_stats")
        self.assertEqual(kw["headers"]["apikey"],"mock-archive")
        self.assertIn("ignore-duplicates",kw["headers"]["Prefer"])
        self.assertNotIn("raw",json.loads(kw["data"])[0])
        self.assertEqual(rows[0]["raw"],{"keep":True})

    def test_configured_archive_without_key_never_falls_back(self):
        with patch.dict(os.environ,{"NETRATTLER_ROUTE_TABLES":"player_match_stats"},clear=True),patch.object(h,"SUPABASE_URL","https://main.example"),patch.object(h,"SUPABASE_KEY","mock-main"),patch.object(h.requests,"post") as post:
            self.assertEqual(h.sb_insert("player_match_stats",[{"shots":2}]),(0,1))
            post.assert_not_called()

    def test_discovery_stays_on_main(self):
        with patch.dict(os.environ,self.env,clear=True),patch.object(h,"SUPABASE_URL","https://main.example"),patch.object(h,"SUPABASE_KEY","mock-main"),patch.object(h.requests,"post") as post:
            post.return_value.status_code=201
            self.assertEqual(h.sb_insert("netrattler_source_discovery",[{"name":"demo"}]),(1,0))
        self.assertEqual(post.call_args.args[0],"https://main.example/rest/v1/netrattler_source_discovery")
        self.assertEqual(post.call_args.kwargs["headers"]["apikey"],"mock-main")

    def test_lake_invalid_or_credential_bearing_error_does_not_leak_or_fallback(self):
        for dsn,called in [("postgresql://user:pass@unsafe@archive.example/db",False),("postgresql://user:pass%40x@archive.example/db",True)]:
            with self.subTest(called=called),patch.dict(os.environ,{"DATA_LAKE_DSN":dsn,"DATA_LAKE_MAIN_FALLBACK":"1"},clear=True),patch.object(h,"lake_insert_pg",side_effect=RuntimeError("leaked-marker")) as insert,patch.object(h,"sb_insert") as fallback,patch.object(h,"log") as log:
                h.push_lake([{"data_hash":"abc"}])
                self.assertEqual(insert.called,called)
                fallback.assert_not_called()
                self.assertNotIn("leaked-marker",str(log.call_args))
                self.assertNotIn(dsn,str(log.call_args))

if __name__=="__main__":
    unittest.main()
