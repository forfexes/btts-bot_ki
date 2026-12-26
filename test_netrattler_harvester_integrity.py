"""Harvester health and archive-only schema guard: no network or DB."""
import sys
import types
import unittest
from unittest.mock import patch, Mock
import netrattler_all_source_harvester as h
import netrattler_public_source_features as p
import netrattler_source_probe as probe
import netrattler_source_hub as hub

class Harvester(unittest.TestCase):
    def setUp(self):
        h.COLLECTION_STATUS.clear()

    def test_statsbomb_default_and_legacy_limits_never_fetch_or_archive(self):
        for settings in ({}, {"MAX_STATSBOMB_MATCHES":"10000"}):
            with self.subTest(settings=settings), patch.dict(h.os.environ,settings,clear=True), \
                 patch.object(h,"http_get") as get, patch.object(h.requests,"get") as direct_get, \
                 patch.object(h,"push_lake") as archive, patch.object(h,"lake_insert_pg") as pg, \
                 patch.object(h,"sb_insert") as insert:
                h.collect_statsbomb_open_data()
            for mocked in (get,direct_get,archive,pg,insert):
                mocked.assert_not_called()
            state=h.COLLECTION_STATUS["statsbomb_open_data"]
            self.assertEqual(state["state"],"skipped_rights_unverified")
            for key in ("matches","normalized_candidates","normalized_imported","normalized_deferred",
                        "archive_acknowledged","archive_failed"):
                self.assertEqual(state[key],0)

    def test_main_skips_statsbomb_without_disabling_independent_jobs(self):
        from contextlib import ExitStack
        names = ["collect_known_sources", "collect_github_discovery", "collect_football_data_uk",
                 "collect_openfootball", "collect_openligadb", "collect_thesportsdb",
                 "collect_soccerdata_optional", "write_local_summary", "run_source_hub_v30"]
        with ExitStack() as stack:
            mocked=[stack.enter_context(patch.object(h,name)) for name in names]
            guards=[stack.enter_context(patch.object(h,name)) for name in
                    ("http_get","push_lake","lake_insert_pg","sb_insert")]
            direct_get=stack.enter_context(patch.object(h.requests,"get"))
            stack.enter_context(patch.dict(h.os.environ,{"ALL_SOURCE_INCLUDE_ODDS":"false"}))
            self.assertEqual(h.main(),0)
        self.assertTrue(all(x.call_count==1 for x in mocked))
        self.assertTrue(all(x.call_count==0 for x in guards+[direct_get]))
        self.assertEqual(h.COLLECTION_STATUS["statsbomb_open_data"]["state"],"skipped_rights_unverified")

    def test_statsbomb_synthetic_offline_parser_retains_projection(self):
        events=[{"player":{"name":"P"},"team":{"name":"A"},"type":{"name":"Shot"},"shot":{"outcome":{"name":"Goal"}}}]
        row=h.statbomb_event_to_player_stats(events,{"match_id":3,"home_team":"A","away_team":"B"})[0]
        projection=h.statsbomb_v2_projection(row)
        self.assertNotIn("raw",projection); self.assertNotIn("id",projection)
        self.assertEqual(projection["data_hash"],row["data_hash"])
        self.assertTrue(any(x.get("name")=="StatsBomb Open Data" for x in h.KNOWN_SOURCES))

    def test_archive_failure_not_success(self):
        with patch.dict(h.os.environ,{"DATA_LAKE_DSN":"postgres://fake"}), patch.object(h,"lake_insert_pg",side_effect=RuntimeError("offline")), patch.object(h,"sb_insert") as insert:
            self.assertEqual(h.push_lake([{"a":1}]),(0,1))
        insert.assert_not_called()

    def test_main_reports_statsbomb_failure_after_independent_jobs(self):
        from contextlib import ExitStack
        names = ["collect_known_sources", "collect_github_discovery", "collect_football_data_uk",
                 "collect_openfootball", "collect_openligadb", "collect_thesportsdb",
                 "collect_soccerdata_optional", "write_local_summary", "run_source_hub_v30"]
        with ExitStack() as stack:
            mocked=[stack.enter_context(patch.object(h,name)) for name in names]
            stack.enter_context(patch.object(h,"collect_statsbomb_open_data",side_effect=RuntimeError("source failure")))
            stack.enter_context(patch.dict(h.os.environ,{"ALL_SOURCE_INCLUDE_ODDS":"false"}))
            self.assertEqual(h.main(),1)
        self.assertTrue(all(x.call_count==1 for x in mocked))
        self.assertEqual(h.COLLECTION_STATUS["statsbomb_open_data"]["state"],"source_failed")

    def test_soccerdata_even_legacy_enabled_skips_broken_adapters(self):
        adapter=types.SimpleNamespace(FBref=Mock(),Understat=Mock(),FootballData=Mock())
        with patch.dict(sys.modules,{"soccerdata":adapter}), patch.dict(h.os.environ,{"ENABLE_SOCCERDATA":"1"}), patch.object(h,"push_lake") as archive:
            h.collect_soccerdata_optional()
        adapter.FBref.assert_not_called(); adapter.Understat.assert_not_called(); adapter.FootballData.assert_not_called(); archive.assert_not_called()
        self.assertEqual(h.COLLECTION_STATUS["soccerdata_all_adapters"]["state"],"skipped_unverified")

class Probes(unittest.TestCase):
    def test_access_status_preserved_no_browser_fallback(self):
        for code in (401,403,429,203):
            with self.subTest(code=code), patch.object(p.requests,"get",return_value=Mock(status_code=code,text="a"*2000)) as get, patch.object(p,"USE_BROWSER",True):
                html,mode,status=p.fetch_public("https://example.invalid")
                self.assertEqual(html,""); self.assertEqual(status,code); self.assertEqual(get.call_count,1)
        with patch.object(p.requests,"get",return_value=Mock(status_code=200,text="Verify you are human"+"x"*2000)):
            self.assertEqual(p.fetch_public("https://example.invalid"),("","blocked",200))

    def test_public_probe_does_not_parse_blocked_or_report_data_imported(self):
        structured=types.SimpleNamespace(parse_public_page=Mock(return_value={"sample":True}))
        with patch.dict(sys.modules,{"netrattler_structured_pages":structured}), patch.object(p,"SOURCES",{"blocked":"https://invalid.example","content":"https://content.example","understat":"https://not-requested.example"}), patch.object(p,"fetch_public",side_effect=[("CAPTCHA","playwright",403),("content","requests",200)]) as fetch, patch.object(p,"extract_labelled_tables",return_value=[]), patch.object(p.time,"sleep"):
            rows=p.probe_all()
        self.assertEqual(fetch.call_count,2); self.assertEqual(structured.parse_public_page.call_count,1)
        self.assertFalse(rows[0]["ok"]); self.assertTrue(rows[0]["http_reachable"])
        self.assertTrue(rows[1]["ok"]); self.assertFalse(rows[1]["imported_rows_verified"])
        self.assertEqual(rows[2]["mode"],"skipped")

    def test_api_probe_203_transport_not_ok(self):
        response=Mock(status_code=203,headers={})
        with patch.object(probe,"first",return_value="mock-key"), patch.object(probe,"g",return_value=response):
            self.assertFalse(probe.odds()[0])
            probe.probe("odds",probe.odds)
        row=probe.out["sources"]["odds"]
        self.assertFalse(row["ok"]); self.assertFalse(row["imported_rows_verified"])
        self.assertEqual(row["http_status"],203); response.json.assert_not_called()

    def test_registry_keeps_enabled_status_but_not_row_count(self):
        with patch.object(hub,"source_health_snapshot",return_value=[{"source":"S","repo":"R","role":"role","package_ok":True,"enabled":True,"checked_at":"t"}]), patch.object(hub,"supabase_upsert",return_value=1) as save:
            self.assertEqual(hub.persist_source_health("x","y"),1)
        row=save.call_args.args[1][0]
        self.assertEqual(row["status"],"enabled"); self.assertEqual(row["row_count"],0)
        self.assertIn("registry_only",row["message"])

if __name__=="__main__":
    unittest.main()
