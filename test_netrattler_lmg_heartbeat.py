"""Heartbeat/health for the external Last Minute runner: controlled clock, fake transport."""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

import netrattler_lmg_direct_scan as runner
import netrattler_lmg_heartbeat as hb

T0 = 1_800_000_000.0


class HeartbeatFileQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / hb.STATUS_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_private_status_without_secrets(self):
        hb.record_start(self.path, T0)
        hb.record_end(self.path, T0 + 40, result="failed",
                      reason="scan_failed token=123:ABC", state="local_ahead_unpushed")
        self.assertFalse(self.path.with_name(self.path.name + ".tmp").exists())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        raw = self.path.read_text()
        self.assertNotIn("123:ABC", raw)
        data = json.loads(raw)
        self.assertEqual(data["last_reason"], "unknown")
        self.assertEqual(data["last_state"], "local_ahead_unpushed")
        self.assertEqual(data["consecutive_failures"], 1)

    def test_unknown_state_code_is_not_stored_verbatim(self):
        hb.record_end(self.path, T0, result="failed", reason="scan_failed", state="ghp_secret")
        self.assertEqual(json.loads(self.path.read_text())["last_state"], "unknown")

    def test_success_resets_failures_and_records_success(self):
        hb.record_end(self.path, T0, result="failed", reason="scan_failed")
        hb.record_end(self.path, T0 + 180, result="failed", reason="scan_failed")
        hb.record_end(self.path, T0 + 360, result="ok", elapsed=41.234)
        data = hb.read_status(self.path)
        self.assertEqual(data["consecutive_failures"], 0)
        self.assertEqual(data["last_success_at"], T0 + 360)
        self.assertEqual(data["last_elapsed_seconds"], 41.234)


class HealthClassificationQA(unittest.TestCase):
    def status(self, **kw):
        base = {"schema": hb.SCHEMA, "running": False, "last_started_at": T0,
                "last_finished_at": T0 + 40, "last_result": "ok", "last_reason": "",
                "last_state": "", "consecutive_failures": 0, "last_success_at": T0 + 40}
        base.update(kw)
        return base

    def test_never_ran_and_unreadable(self):
        self.assertEqual(hb.health(None, T0)["condition"], "never_ran")
        self.assertEqual(hb.health({"corrupt": True}, T0)["condition"], "status_unreadable")

    def test_ok_within_two_cycles_plus_grace(self):
        r = hb.health(self.status(), T0 + 40 + 2 * 180 + 60)
        self.assertTrue(r["healthy"])
        self.assertEqual(r["condition"], "ok")

    def test_missing_cycles_after_timer_stops(self):
        r = hb.health(self.status(), T0 + 40 + 2 * 180 + 61)
        self.assertFalse(r["healthy"])
        self.assertEqual(r["condition"], "cycles_missing")
        self.assertEqual(r["missed_cycles"], 2)

    def test_running_and_hung(self):
        s = self.status(running=True, last_started_at=T0 + 200)
        self.assertEqual(hb.health(s, T0 + 260)["condition"], "running")
        r = hb.health(s, T0 + 200 + hb.SERVICE_TIMEOUT + hb.MISSED_GRACE + 1)
        self.assertEqual(r["condition"], "cycle_hung_or_killed")
        self.assertFalse(r["healthy"])

    def test_drift_push_failure_and_plain_failure_are_distinct(self):
        drift = hb.health(self.status(last_result="failed", last_reason="state_not_at_remote_head",
                                      last_state="remote_ahead"), T0 + 60)
        push = hb.health(self.status(last_result="failed", last_reason="scan_failed",
                                     last_state="local_ahead_unpushed"), T0 + 60)
        plain = hb.health(self.status(last_result="failed", last_reason="scan_timeout",
                                      last_state="in_sync"), T0 + 60)
        self.assertEqual(drift["condition"], "state_drift")
        self.assertEqual(push["condition"], "state_push_failed")
        self.assertEqual(plain["condition"], "cycle_failed")
        self.assertTrue(drift["manual_action_required"] and push["manual_action_required"])
        self.assertFalse(plain["manual_action_required"])


class RunnerIntegrationQA(unittest.TestCase):
    """Fake transport for gh/git/steps; the real runner flow writes the heartbeat."""

    def run_live(self, *, head="aaa", remote="aaa", ancestors=(), known=True,
                 fail_step=None, head_after_step=None, now=T0):
        calls = []
        cur = {"head": head}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / ".lmg-state"
            (state / "data").mkdir(parents=True)
            (state / ".git").write_text("gitdir: /unused\n")
            (state / "data" / "goal_hunter.sqlite3").touch()

            def fake(argv, **options):
                calls.append(list(argv))
                if argv[0] == "gh":
                    return f"{runner.OWNER_SWITCH}\ttrue\n{runner.PROD_SWITCH}\ttrue\n"
                if argv[0] == "git":
                    sub = argv[1]
                    if sub == "ls-remote":
                        return f"{remote}\trefs/heads/{runner.STATE_BRANCH}"
                    if sub == "status":
                        return ""
                    if sub == "cat-file":
                        if not known:
                            raise runner.GateError("state_git_unavailable")
                        return ""
                    if sub == "merge-base":
                        if (argv[3], argv[4]) in ancestors:
                            return ""
                        raise runner.GateError("state_git_unavailable")
                    if sub in {"fetch", "reset", "push", "pull", "checkout"}:
                        raise AssertionError("diagnosis must stay read-only: " + sub)
                    if argv[2] == "--path-format=absolute":
                        return "/same/git/root"
                    return "HEAD" if argv[2] == "--abbrev-ref" else cur["head"]
                if fail_step and argv[1] == fail_step:
                    if head_after_step:
                        cur["head"] = head_after_step  # local commit, push rejected
                    raise runner.GateError("scan_failed")
                return ""

            with patch.object(runner, "ROOT", root), \
                    patch.object(runner, "check_release", return_value=True), \
                    patch.object(runner, "command", side_effect=fake), \
                    patch.dict(os.environ, {"TELEGRAM_TOKEN": "mock-secret-token",
                                            "TELEGRAM_GROUP_LATE_GOALS": "mock-room"}), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                code = runner.main(["--live"], now=lambda: now)
            status_file = root / hb.STATUS_NAME
            raw = status_file.read_text()
            with patch.object(runner, "ROOT", root), \
                    contextlib.redirect_stdout(io.StringIO()) as hout:
                hcode = runner.main(["--health"], now=lambda: now + 30)
            self.assertNotIn("mock-secret-token", raw + out.getvalue() + hout.getvalue())
            return code, json.loads(raw), json.loads(hout.getvalue()), hcode, calls

    def test_successful_cycle_is_healthy(self):
        code, status, health, hcode, _ = self.run_live()
        self.assertEqual((code, hcode), (0, 0))
        self.assertEqual(status["last_result"], "ok")
        self.assertEqual(health["condition"], "ok")

    def test_unpushed_local_commit_after_step_is_push_failure(self):
        code, status, health, hcode, calls = self.run_live(
            fail_step="netrattler_lmg_fotmob.py", head_after_step="bbb",
            ancestors={("aaa", "bbb")})
        self.assertEqual((code, hcode), (1, 1))
        self.assertEqual(status["last_state"], "local_ahead_unpushed")
        self.assertEqual(health["condition"], "state_push_failed")
        # No retry: the failed step ran exactly once and nothing ran after it.
        steps = [c[1] for c in calls if c[0] != "git" and c[0] != "gh"]
        self.assertEqual(steps.count("netrattler_lmg_fotmob.py"), 1)
        self.assertNotIn("netrattler_lmg_settle.py", steps)

    def test_preflight_drift_is_classified_without_sending(self):
        code, status, health, _, calls = self.run_live(head="aaa", remote="ccc",
                                                       ancestors={("aaa", "ccc")})
        self.assertEqual(code, 1)
        self.assertEqual(status["last_reason"], "state_not_at_remote_head")
        self.assertEqual(status["last_state"], "remote_ahead")
        self.assertEqual(health["condition"], "state_drift")
        self.assertFalse([c for c in calls if c[0] not in {"git", "gh"}])

    def test_remote_commit_unknown_locally_and_diverged(self):
        _, status, health, _, _ = self.run_live(head="aaa", remote="zzz", known=False)
        self.assertEqual((status["last_state"], health["condition"]),
                         ("remote_unknown_locally", "state_drift"))
        _, status, health, _, _ = self.run_live(head="aaa", remote="ddd")
        self.assertEqual((status["last_state"], health["condition"]), ("diverged", "state_drift"))

    def test_ordinary_step_failure_in_sync_is_plain_failure(self):
        _, status, health, _, _ = self.run_live(fail_step="netrattler_lmg_settle.py")
        self.assertEqual(status["last_state"], "in_sync")
        self.assertEqual(health["condition"], "cycle_failed")

    def test_health_cli_reports_missing_cycles_and_never_ran(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(runner, "ROOT", root), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(runner.main(["--health"], now=lambda: T0), 1)
            self.assertEqual(json.loads(out.getvalue())["condition"], "never_ran")
            hb.record_end(root / hb.STATUS_NAME, T0, result="ok", elapsed=30)
            with patch.object(runner, "ROOT", root), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(runner.main(["--health"], now=lambda: T0 + 3600), 1)
            report = json.loads(out.getvalue())
            self.assertEqual(report["condition"], "cycles_missing")
            self.assertEqual(report["missed_cycles"], 20)

    def test_unwritable_status_does_not_change_cycle_result(self):
        with patch.object(hb, "write_status", side_effect=OSError("disk")), \
                tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / ".lmg-state"
            (state / "data").mkdir(parents=True)
            (state / ".git").write_text("gitdir: /unused\n")
            (state / "data" / "goal_hunter.sqlite3").touch()

            def fake(argv, **options):
                if argv[0] == "gh":
                    return f"{runner.OWNER_SWITCH}\ttrue\n{runner.PROD_SWITCH}\ttrue\n"
                if argv[0] == "git":
                    if argv[1] == "ls-remote":
                        return f"aaa\trefs/heads/{runner.STATE_BRANCH}"
                    if argv[1] == "status":
                        return ""
                    if argv[2] == "--path-format=absolute":
                        return "/same"
                    return "HEAD" if argv[2] == "--abbrev-ref" else "aaa"
                return ""

            with patch.object(runner, "ROOT", root), \
                    patch.object(runner, "check_release", return_value=True), \
                    patch.object(runner, "command", side_effect=fake), \
                    patch.dict(os.environ, {"TELEGRAM_TOKEN": "x", "TELEGRAM_GROUP_LATE_GOALS": "y"}), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(runner.main(["--live"], now=lambda: T0), 0)
            self.assertIn("cycle_completed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
