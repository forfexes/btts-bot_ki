import unittest
from unittest.mock import patch, Mock
import netrattler_health_check as health


class GitHubWorkflowTests(unittest.TestCase):
    @patch.object(health, 'GITHUB_TOKEN', 'test-token')
    @patch.object(health, 'check_tips_schedule', return_value=[])
    @patch.object(health.requests, 'get')
    def test_latest_failed_run_alerts_even_after_success(self, get, _tips):
        get.return_value = Mock(ok=True, json=lambda: {"workflow_runs": [
            {"name": "NETRATTLER Offline Sandbox Hardtest", "created_at": "2026-10-17T14:00:00Z",
             "status": "completed", "conclusion": "failure"},
            {"name": "NETRATTLER Offline Sandbox Hardtest", "created_at": "2026-10-17T13:00:00Z",
             "status": "completed", "conclusion": "success"},
        ]})
        issues = health.check_github()
        self.assertTrue(any("letzter Lauf fehlgeschlagen" in issue for issue in issues))


class HealthSourceTests(unittest.TestCase):
    @patch.object(health, 'SUPABASE_URL', '')
    @patch.object(health, 'SUPABASE_KEY', '')
    def test_missing_credentials_returns_consistent_shape(self):
        issues, size, total, sources = health.check_supabase()
        self.assertIn('Supabase-Zugang fehlt', issues)
        self.assertIsNone(size)
        self.assertIsNone(total)
        self.assertEqual(sources, 0)

    @patch.object(health, 'SUPABASE_URL', 'https://example.supabase.co')
    @patch.object(health, 'SUPABASE_KEY', 'test-only-key')
    @patch.object(health, '_sb')
    @patch.object(health, '_count', return_value=0)
    @patch.object(health, '_newest', return_value='2026-10-17T00:00:00Z')
    def test_source_health_http_error_reported(self, newest, count, sb):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        newest.return_value = now
        sb.side_effect = [Mock(ok=False, status_code=404), Mock(ok=False, status_code=503)]
        issues, _, _, _ = health.check_supabase()
        self.assertTrue(any('source_health: HTTP 503' in x for x in issues))

    @patch.object(health, 'SUPABASE_URL', 'https://example.supabase.co')
    @patch.object(health, 'SUPABASE_KEY', 'test-only-key')
    @patch.object(health, '_sb')
    @patch.object(health, '_count', return_value=0)
    @patch.object(health, '_newest')
    def test_source_health_empty_success_not_http_error(self, newest, count, sb):
        from datetime import datetime, timezone
        newest.return_value = datetime.now(timezone.utc).isoformat()
        sb.side_effect = [Mock(ok=False, status_code=404), Mock(ok=True, json=lambda: [])]
        issues, _, _, _ = health.check_supabase()
        self.assertFalse(any('source_health: HTTP' in x for x in issues))



class TipsScheduleWatchdogTests(unittest.TestCase):
    from datetime import datetime, timezone

    NOW = datetime(2026, 12, 26, 9, 46, tzinfo=timezone.utc)

    def row(self, stamp="2026-12-26T08:18:00Z", **overrides):
        return {
            "workflow_id": health.TIPS_WORKFLOW_ID, "event": "schedule", "head_branch": "main",
            "id": 42, "created_at": stamp, "status": "completed", "conclusion": "success",
            **overrides,
        }

    def test_schedule_constants_match_actual_workflow(self):
        import re
        from pathlib import Path
        lines = (Path(__file__).parent / ".github/workflows/btts_tips.yml").read_text()
        daily, weekend = set(), set()
        for minute, hour, days in re.findall(
                r'^\s*-\s+cron:\s*"(\d+) (\d+) \* \* (\*|6,0)"', lines, re.M):
            (daily if days == "*" else weekend).add((int(hour), int(minute)))
        self.assertEqual(daily, set(health.TIPS_DAILY_UTC))
        self.assertEqual(weekend, set(health.TIPS_WEEKEND_UTC))

    def test_utc_slot_before_and_after_grace(self):
        from datetime import datetime, timezone
        dt = lambda hour, minute: datetime(2026, 12, 26, hour, minute, tzinfo=timezone.utc)
        self.assertEqual(health.expected_tips_slot(dt(9, 16)),
                         datetime(2026, 12, 25, 19, 0, tzinfo=timezone.utc))
        self.assertEqual(health.expected_tips_slot(dt(9, 17)), dt(8, 17))
        self.assertEqual(health.expected_tips_slot(dt(14, 0)), dt(13, 0))
        self.assertEqual(health.expected_tips_slot(dt(15, 43)), dt(13, 0))
        self.assertEqual(health.expected_tips_slot(dt(15, 44)), dt(14, 44))

    def test_missing_due_slot_despite_previous_green_run(self):
        issues, message = health.classify_tips_schedule(
            {"workflow_runs": [self.row("2026-12-25T23:36:00Z")]}, self.NOW)
        self.assertTrue(issues)
        self.assertIn("fälliger Slot 26.12. 08:17 UTC fehlt", message)

    def test_empty_schedule_is_not_green(self):
        issues, message = health.classify_tips_schedule({"workflow_runs": []}, self.NOW)
        self.assertTrue(issues)
        self.assertIn("kein geplanter Main-Lauf", message)

    def test_fresh_green_workflow_does_not_claim_delivery(self):
        issues, message = health.classify_tips_schedule(
            {"workflow_runs": [self.row()]}, self.NOW)
        self.assertEqual(issues, [])
        self.assertIn("Produktionsjob und Telegram-Versand separat zu prüfen", message)

    def test_in_progress_current_vs_old_and_cancelled(self):
        from datetime import timedelta
        row = self.row(status="in_progress", conclusion=None)
        issues, msg = health.classify_tips_schedule({"workflow_runs": [row]}, self.NOW)
        self.assertEqual(issues, [])
        self.assertIn("noch nicht belegt", msg)
        row = self.row("2026-12-25T23:36:00Z", status="queued", conclusion=None)
        issues, msg = health.classify_tips_schedule({"workflow_runs": [row]}, self.NOW)
        self.assertTrue(issues)
        self.assertIn("älterer Lauf", msg)
        for conclusion in ("skipped", "cancelled", "action_required", "failure"):
            issues, msg = health.classify_tips_schedule(
                {"workflow_runs": [self.row(conclusion=conclusion)]}, self.NOW)
            self.assertTrue(issues)
            self.assertIn(conclusion, msg)

    def test_reject_bad_identity_or_timestamp(self):
        for changes in ({"event": "push"}, {"head_branch": "dev"},
                        {"workflow_id": 1}, {"id": True}, {"created_at": "2026-12-26T08:17:00"},
                        {"created_at": "2026-12-26T10:00:00Z"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                health.classify_tips_schedule({"workflow_runs": [self.row(**changes)]}, self.NOW)
        with self.assertRaises(ValueError):
            health.classify_tips_schedule({"workflow_runs": [self.row(), self.row()]}, self.NOW)

    @patch.object(health, "GITHUB_TOKEN", "offline-test")
    @patch.object(health.requests, "get")
    def test_single_bounded_read_on_existing_health_check(self, get):
        get.return_value = Mock(status_code=200, json=lambda: {"workflow_runs": []})
        self.assertTrue(health.check_tips_schedule(self.NOW))
        get.assert_called_once()
        args, kwargs = get.call_args
        self.assertTrue(args[0].endswith(f"/actions/workflows/{health.TIPS_WORKFLOW_ID}/runs"))
        self.assertEqual(kwargs["params"], {"branch": "main", "event": "schedule", "per_page": 20})
        self.assertEqual(kwargs["timeout"], 10)
        self.assertFalse(kwargs["allow_redirects"])

    @patch.object(health, "GITHUB_TOKEN", "offline-test")
    @patch.object(health.requests, "get")
    def test_transport_failure_is_unverified_not_green(self, get):
        get.side_effect = health.requests.Timeout("offline")
        issues = health.check_tips_schedule(self.NOW)
        self.assertIn("nicht prüfbar", issues[0])
        get.assert_called_once()


    def test_late_scheduled_run_cannot_verify_due_slot(self):
        from datetime import datetime, timezone
        # Identical run list can be a late 13:00 primary or the 14:44 backup.
        now = datetime(2026, 12, 27, 16, 4, tzinfo=timezone.utc)
        for stamp, status, conclusion in (
            ("2026-12-27T15:20:00Z", "completed", "success"),
            ("2026-12-27T15:20:00Z", "in_progress", None),
            ("2026-12-27T14:44:00Z", "completed", "success"),
        ):
            with self.subTest(stamp=stamp, status=status):
                issues, msg = health.classify_tips_schedule(
                    {"workflow_runs": [self.row(stamp, status=status, conclusion=conclusion)]}, now)
                self.assertEqual(issues, [])
                self.assertIn("fälliger Slot 27.12. 14:44 UTC nicht verifiziert", msg)
                self.assertIn("Telegram-Versand", msg)
                self.assertNotIn("Slot 27.12. 14:44 UTC bestätigt", msg)
        # A delayed primary before the due backup cannot hide the missing visible run.
        issues, msg = health.classify_tips_schedule(
            {"workflow_runs": [self.row("2026-12-27T14:43:59Z")]}, now)
        self.assertTrue(issues)
        self.assertIn("fälliger Slot 27.12. 14:44 UTC fehlt", msg)
        self.assertIn("Versand nicht belegt", msg)

    def test_failed_run_still_warns_without_cron_attribution(self):
        issues, msg = health.classify_tips_schedule(
            {"workflow_runs": [self.row(conclusion="failure")]}, self.NOW)
        self.assertTrue(issues)
        self.assertIn("fälliger Slot 26.12. 08:17 UTC nicht verifiziert", msg)
        self.assertIn("Telegram-Versand nicht belegt", msg)

    def test_malformed_created_at_never_returns_clean_status(self):
        for stamp in (None, "", "garbage", "2026-12-26T08:18:00", "2026-12-26T09:47:00Z"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                health.classify_tips_schedule({"workflow_runs": [self.row(stamp)]}, self.NOW)

    @patch.object(health, 'check_github', return_value=[])
    @patch.object(health, 'check_supabase', return_value=([], None, None, 0))
    @patch.object(health, 'check_clv', return_value='')
    @patch.object(health, 'send')
    def test_aggregate_clean_does_not_certify_slot_or_delivery(self, send, clv, sb, gh):
        self.assertEqual(health.main(), 0)
        message = send.call_args.args[0]
        self.assertNotIn("Alles ok", message)
        self.assertIn("ℹ️ Keine erkannten Auffälligkeiten", message)
        self.assertIn("Tips-Slot und Telegram-Versand nicht bestätigt", message)

    @patch.object(health, 'check_github', return_value=['GitHub-Token fehlt'])
    @patch.object(health, 'check_supabase', return_value=(['source health error'], None, None, 0))
    @patch.object(health, 'check_clv', return_value='')
    @patch.object(health, 'send')
    def test_aggregate_errors_never_claim_clean(self, send, clv, sb, gh):
        self.assertEqual(health.main(), 0)
        message = send.call_args.args[0]
        self.assertIn("2 Auffälligkeiten", message)
        self.assertIn("GitHub-Token fehlt", message)
        self.assertIn("source health error", message)
        self.assertNotIn("Keine erkannten Auffälligkeiten", message)


if __name__ == '__main__':
    unittest.main()
