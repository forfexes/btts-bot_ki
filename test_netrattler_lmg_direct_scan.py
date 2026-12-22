import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import netrattler_lmg_direct_scan as runner


class DirectScanTest(unittest.TestCase):
    def test_default_entry_point_has_no_send_even_with_inherited_flag(self):
        out = subprocess.check_output(
            [sys.executable, str(runner.ROOT / "netrattler_lmg_direct_scan.py")],
            env=dict(os.environ, LMG_SEND="true", TELEGRAM_TOKEN="mock-secret"),
            text=True,
        )
        self.assertEqual(json.loads(out)["goal_interval_seconds"], 180)
        self.assertFalse(json.loads(out)["send"])
        self.assertNotIn("mock-secret", out)

    def test_live_cli_fails_closed_when_approval_missing(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(runner, "ROOT", Path(directory)), \
                contextlib.redirect_stdout(io.StringIO()) as stdout, \
                patch.object(runner, "check_release", return_value=False), \
                patch.object(runner, "command") as command:
            self.assertEqual(runner.main(["--live"]), 1)
        command.assert_not_called()
        self.assertEqual(json.loads(stdout.getvalue())["reason"], "owner_release_unverified")

    def _run_live_mock(self, *, owner="true", global_switch="true",
                       remote="abc", init_error=False, sportscore_due=False):
        records = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / ".lmg-state"
            (state / "data").mkdir(parents=True)
            (state / ".git").write_text("gitdir: /unused\n")
            (state / "data" / "goal_hunter.sqlite3").touch()

            def command(argv, **options):
                if argv[0] == "gh":
                    self.assertEqual(options["env"]["LMG_SEND"], "false")
                    rows = f"{runner.OWNER_SWITCH}\t{owner}\n"
                    if global_switch is not None:
                        rows += f"{runner.PROD_SWITCH}\t{global_switch}\n"
                    return rows
                if argv[0] == "git":
                    tail = argv[1:]
                    if tail[0] == "ls-remote":
                        return f"{remote}\trefs/heads/{runner.STATE_BRANCH}"
                    if tail[0] == "status":
                        return ""
                    if tail[1] == "--path-format=absolute":
                        return "/same/git/root"
                    return "HEAD" if tail[1] == "--abbrev-ref" else "abc"
                env = options["env"]
                if argv[1] == "netrattler_lmg_sportscore_shadow.py":
                    self.assertNotIn("TELEGRAM_TOKEN", env)
                    self.assertNotIn("TELEGRAM_GROUP_LATE_GOALS", env)
                    self.assertNotIn("API_FOOTBALL_KEY", env)
                    self.assertEqual(env["LMG_SPORTSCORE_SHADOW"], "true")
                records.append((argv[1:], env["LMG_SEND"], env["LMG_SQLITE_SYNC"],
                                env["LMG_SQLITE_PATH"], options["timeout"]))
                if init_error:
                    raise runner.GateError("init_failed")
                return ""

            with patch.object(runner, "ROOT", root), \
                    patch.object(runner, "check_release", return_value=True), \
                    patch.object(runner, "command", side_effect=command), \
                    patch.object(runner.time, "time", return_value=720 if sportscore_due else 900), \
                    patch.dict(os.environ, {
                        "TELEGRAM_TOKEN": "mock-secret",
                        "API_FOOTBALL_KEY": "not-for-shadow",
                        "TELEGRAM_GROUP_LATE_GOALS": "mock-room",
                        "LMG_SQLITE_PATH": "/wrong/path",
                        "LMG_SQLITE_SYNC": "false",
                    }), contextlib.redirect_stdout(io.StringIO()) as stdout:
                result = runner.main(["--live"])
            self.assertNotIn("mock-secret", stdout.getvalue())
            return result, records, json.loads(stdout.getvalue())

    def test_real_entry_point_sequence_and_flags(self):
        result, records, out = self._run_live_mock()
        self.assertEqual(result, 0)
        self.assertEqual(out["status"], "cycle_completed")
        self.assertEqual([r[0][0] for r in records], [
            "netrattler_lmg_store.py", "netrattler_lmg_fotmob.py",
            "netrattler_lmg_settle.py", "netrattler_lmg_shadow.py",
            "netrattler_lmg_store.py",
        ])
        self.assertEqual([r[1] for r in records], ["false", "true", "true", "false", "false"])
        self.assertTrue(all(r[2] == "true" and "/.lmg-state/data/" in r[3] and
                            0 < r[4] <= runner.CYCLE_SECONDS for r in records))

    def test_due_sportscore_is_non_sending_and_after_the_live_scan(self):
        result, records, out = self._run_live_mock(sportscore_due=True)
        self.assertEqual(result, 0)
        self.assertEqual(out["status"], "cycle_completed")
        self.assertEqual(records[-1][0], ["netrattler_lmg_sportscore_shadow.py"])
        self.assertEqual(records[-1][1], "false")

    def test_denied_external_owner_production_kill_switch_or_state_drift(self):
        for overrides, reason in (
            ({"owner": "false"}, "external_ownership_not_approved"),
            ({"global_switch": "false"}, "production_send_disabled"),
            ({"global_switch": None}, "production_send_disabled"),
            ({"global_switch": "TRUE"}, "production_send_disabled"),
            ({"remote": "diff"}, "state_not_at_remote_head"),
        ):
            with self.subTest(overrides=overrides):
                result, records, out = self._run_live_mock(**overrides)
                self.assertEqual(result, 1)
                self.assertEqual(records, [])
                self.assertEqual(out["reason"], reason)

    def test_failed_init_stops_before_scan(self):
        result, records, out = self._run_live_mock(init_error=True)
        self.assertEqual(result, 1)
        self.assertEqual(out["reason"], "init_failed")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][1], "false")

    def test_parallel_local_run_refused_and_lock_released(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "scan.lock"
            with runner.local_lock(lock):
                with self.assertRaisesRegex(runner.GateError, "scan_already_running"):
                    with runner.local_lock(lock):
                        self.fail("duplicate lock granted")
            with runner.local_lock(lock):
                pass

    def test_timeout_fails_with_safe_reason(self):
        start = time.monotonic()
        with self.assertRaisesRegex(runner.GateError, "^mock_timeout$"):
            runner.command([sys.executable, "-c", "import time; time.sleep(10)"],
                           root=runner.ROOT, timeout=.1, env=os.environ,
                           code="mock", capture=True)
        self.assertLess(time.monotonic() - start, 2)


if __name__ == "__main__":
    unittest.main()


class BackupWorkflowGuardQA(unittest.TestCase):
    def test_backup_stays_disabled_and_respects_external_runner(self):
        text = (Path(__file__).resolve().parent / ".github" / "workflows" / "netrattler_lmg_backup.yml").read_text()
        guard = [line.strip() for line in text.splitlines() if line.strip().startswith("if:")]
        self.assertEqual(len(guard), 1)
        self.assertIn("false &&", guard[0])
        self.assertIn("vars.NETRATTLER_LMG_EXTERNAL_RUNNER != 'true'", guard[0])
        self.assertNotIn("schedule", text)
