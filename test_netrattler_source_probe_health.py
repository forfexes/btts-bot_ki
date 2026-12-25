"""Offline source probe health and diagnostic acknowledgement tests."""
import json
import unittest
from unittest.mock import Mock, patch
import netrattler_source_probe as probe


class ProbeTests(unittest.TestCase):
    def response(self, data=None, status=200, invalid_json=False):
        r = Mock(status_code=status)
        r.json.side_effect = ValueError("no JSON") if invalid_json else None
        r.json.return_value = data
        return r

    def api(self, r):
        with patch.object(probe, "first", return_value="mock-token"), patch.object(probe, "g", return_value=r):
            return probe.apif()

    def test_http_and_json_errors_are_not_ok(self):
        for code in (203, 401, 402, 403, 429, 500):
            r = self.response(status=code)
            ok, _, meta = self.api(r)
            self.assertFalse(ok)
            self.assertFalse(meta["http_ok"])
            self.assertEqual(meta["status"], "http_not_ok")
            r.json.assert_not_called()
        ok, _, meta = self.api(self.response(invalid_json=True))
        self.assertFalse(ok)
        self.assertTrue(meta["http_ok"])
        self.assertFalse(meta["schema_valid"])
        self.assertEqual(meta["status"], "invalid_json")

    def test_http_200_error_envelopes_missing_or_wrong_schema(self):
        for body in ({"errors": {"quota": "exceeded"}, "response": [{"fixture":{"id":123}}]},
                     {"status": 401, "response": [{"fixture":{"id":123}}]},
                     {"success": False, "response": [{"fixture":{"id":123}}]},
                     {"message":"API quota exceeded"}, {}, {"response": {}}, {"response": None}, []):
            with self.subTest(body=body):
                ok, _, meta = self.api(self.response(body))
                self.assertFalse(ok)
                self.assertTrue(meta["http_ok"])
                self.assertFalse(meta["schema_valid"])
                self.assertFalse(meta["imported_rows_verified"])
                self.assertFalse(meta["measured_rows_verified"])

    def test_valid_empty_vs_structural_rows_without_measured_claim(self):
        ok, _, meta = self.api(self.response({"errors": [], "response": []}))
        self.assertFalse(ok)
        self.assertTrue(meta["schema_valid"])
        self.assertEqual(meta["observed_response_rows"], 0)
        self.assertEqual(meta["status"], "schema_valid_empty")
        ok, _, meta = self.api(self.response({"errors": [], "response":[{"fixture":{"id":123}}]}))
        self.assertTrue(ok)
        self.assertEqual(meta["observed_response_rows"], 1)
        self.assertEqual(meta["evidence_scope"], "response_schema_probe")
        self.assertFalse(meta["imported_rows_verified"])
        self.assertFalse(meta["measured_rows_verified"])
        for body in ([{"fixture":{"id":True}}], [{"fixture":{"id":None}}], [{"fixture":{"id":"oops"}}], [{"fixture":{"id":0}}], [{}], [1], [{"fixture":{"id":123}}, {}]):
            self.assertFalse(self.api(self.response({"response":body}))[0])

    def test_keyless_unknown_configuration_and_other_shapes(self):
        with patch.object(probe, "first", return_value=""), patch.object(probe, "g") as g:
            self.assertEqual(probe.apif()[2]["status"], "not_configured")
            g.assert_not_called()
        with patch.object(probe, "first", return_value="key"), patch.object(probe, "g", return_value=self.response([{"key":"soccer_epl"}])):
            self.assertTrue(probe.odds()[0])
        with patch.object(probe, "first", return_value="key"), patch.object(probe, "g", return_value=self.response({"data":[{"id":3}]})):
            self.assertFalse(probe.sdb()[0])
            self.assertEqual(probe.tsa()[2]["status"], "schema_unverified")
        with patch.object(probe, "g", return_value=self.response([{"id":1}])):
            self.assertTrue(probe.pin()[0])
            self.assertFalse(probe.forebet()[0])

    def test_csv_shape_requires_header_and_rows(self):
        good = "date,home_team,away_team,home_score,away_score\n2026-01-01,Home,Away,0,1\n"
        with patch.object(probe, "g", return_value=Mock(status_code=200,text=good)):
            self.assertTrue(probe.m42()[0])
        for txt in ("<html>Forbidden</html>", good.splitlines()[0], "date,home_team,away_team,home_score,away_score\n2026-01-01,Home,Away,,1"):
            with patch.object(probe, "g", return_value=Mock(status_code=200,text=txt)):
                self.assertFalse(probe.m42()[0])

    def test_exception_message_not_exposed(self):
        probe.probe("secret_test", Mock(side_effect=RuntimeError("secret token")))
        row = probe.out["sources"]["secret_test"]
        self.assertFalse(row["ok"])
        self.assertNotIn("secret token", str(row))

    def test_single_diagnostic_post_acknowledgement(self):
        with patch.multiple(probe, U="", K=""), patch.object(probe.requests, "post") as post:
            self.assertFalse(probe.save_diagnostic()["acknowledged"])
            post.assert_not_called()
        with patch.multiple(probe, U="https://example.invalid", K="key"):
            for code in (201, 204, 402, 403, 429, 500):
                with patch.object(probe.requests, "post", return_value=Mock(status_code=code)) as post:
                    x = probe.save_diagnostic()
                    self.assertEqual(x["acknowledged"], code in (201,204))
                    self.assertEqual(x["http_status"], code)
                    post.assert_called_once()
                    self.assertIn("return=minimal", post.call_args.kwargs["headers"]["Prefer"])
            with patch.object(probe.requests, "post", side_effect=probe.requests.RequestException("secret")) as post:
                self.assertEqual(probe.save_diagnostic()["status"], "request_failed")
                post.assert_called_once()

    def test_main_writes_local_report_and_returns_nonzero_on_failed_diagnostic(self):
        names = ("apif","fd","sm","fs","allsp","sdb","tsa","odds","pin","fm","m42","fpl","forebet")
        verdict = probe.verdict("schema_valid_empty",code=200,schema=True,rows=0)
        for code, expected in ((201,0),(402,1)):
            with patch.multiple(probe, **{name: Mock(return_value=verdict) for name in names}), \
                 patch.multiple(probe, U="https://example.invalid", K="key"), patch.dict("os.environ", {"NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY":"0"}), \
                 patch.object(probe.requests, "post", return_value=Mock(status_code=code)) as post, \
                 patch.object(probe.Path, "write_text") as artifact, patch("builtins.print"):
                self.assertEqual(probe.main(), expected)
                post.assert_called_once()
                artifact.assert_called_once()
                report = json.loads(artifact.call_args.args[0])
                self.assertEqual(len(report["sources"]), 13)
                self.assertEqual(report["diagnostic_write"]["acknowledged"], code == 201)
                self.assertNotIn("diagnostic_write", post.call_args.kwargs["json"]["info"])
                self.assertTrue(all(not row["imported_rows_verified"] for row in report["sources"].values()))


    def test_artifact_only_never_posts_and_requires_saved_artifact(self):
        names = ("apif","fd","sm","fs","allsp","sdb","tsa","odds","pin","fm","m42","fpl","forebet")
        verdict = probe.verdict("schema_valid_empty",code=200,schema=True,rows=0)
        for creds in ({"U":"", "K":""}, {"U":"https://example.invalid", "K":"key"}):
            for saved in (True, False):
                with patch.multiple(probe, **{name: Mock(return_value=verdict) for name in names}), \
                     patch.multiple(probe, **creds), patch.dict("os.environ", {"NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY": "1"}), \
                     patch.object(probe.requests, "post") as post, \
                     patch.object(probe.Path, "write_text", side_effect=None if saved else OSError("disk full")) as artifact, patch("builtins.print"):
                    self.assertEqual(probe.main(), 0 if saved else 1)
                    post.assert_not_called()
                    report = json.loads(artifact.call_args.args[0])
                    self.assertEqual(report["diagnostic_write"], {"status":"not_requested", "acknowledged":False, "http_status":None})

    def test_default_missing_db_config_stays_failure_even_if_report_saved(self):
        names = ("apif","fd","sm","fs","allsp","sdb","tsa","odds","pin","fm","m42","fpl","forebet")
        verdict = probe.verdict("schema_valid_empty", code=200, schema=True, rows=0)
        with patch.multiple(probe, **{name:Mock(return_value=verdict) for name in names}), \
             patch.multiple(probe, U="", K=""), patch.dict("os.environ", {"NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY":"0"}), \
             patch.object(probe.requests, "post") as post, patch.object(probe.Path, "write_text") as artifact, patch("builtins.print"):
            self.assertEqual(probe.main(), 1)
            post.assert_not_called()
            self.assertEqual(json.loads(artifact.call_args.args[0])["diagnostic_write"]["status"], "not_configured")


class WorkflowGateTests(unittest.TestCase):
    def test_source_and_browser_probes_are_manual_only(self):
        from pathlib import Path
        import yaml
        workflow = Path(__file__).parent / ".github/workflows/netrattler_public_sources_ci.yml"
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        triggers = data.get("on", data.get(True))
        self.assertIn("workflow_dispatch", triggers)
        for trigger in ("push", "pull_request"):
            self.assertIn("netrattler_source_probe.py", triggers[trigger]["paths"])
            self.assertIn("test_netrattler_source_probe_health.py", triggers[trigger]["paths"])
        steps = data["jobs"]["probe"]["steps"]
        manual_probes = {"Install browser probe", "Probe keyless bookmaker feeds",
                         "Inspect reachable OddsPortal and Flashscore HTML structure", "Probe public football and odds websites"}
        self.assertEqual({s["name"] for s in steps if s.get("if") == "github.event_name == 'workflow_dispatch'" and "name" in s}, manual_probes)
        for step in steps:
            if step.get("name") not in manual_probes:
                command = step.get("run", "")
                self.assertNotIn("playwright install", command)
                for script in ("netrattler_source_probe.py", "netrattler_quote_source_probe.py", "netrattler_web_odds_diag.py", "netrattler_public_source_features.py"):
                    self.assertNotIn("python " + script, command)
        manual = next(s for s in steps if s.get("name") == "Probe public football and odds websites")
        self.assertEqual(manual["env"]["NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY"], "1")
        self.assertNotIn("NETRATTLER_SOURCE_PROBE_ARTIFACT_ONLY", data.get("env", {}))
        offline = next(s for s in steps if s.get("name") == "Validate live odds fallback safety")
        self.assertNotIn("if", offline)
        self.assertIn("python -m unittest -v test_netrattler_source_probe_health", offline["run"])
        self.assertEqual(next(s["if"] for s in steps if s.get("uses") == "actions/upload-artifact@v4"), "always() && github.event_name == 'workflow_dispatch'")


if __name__ == "__main__":
    unittest.main()
