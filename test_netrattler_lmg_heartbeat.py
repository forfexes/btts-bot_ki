"""Heartbeat/health for the external Last Minute runner.

Controlled clock, fake transport, real overlapping processes, malformed and
foreign status values, exhausted cycle budget. Offline only.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import netrattler_lmg_direct_scan as runner
import netrattler_lmg_heartbeat as hb

T0 = 1_800_000_060.0  # int(T0)//180 % 4 != 0: no SportScore slot
HERE = Path(__file__).resolve().parent


def make_state(root: Path):
    state = root / ".lmg-state"
    (state / "data").mkdir(parents=True)
    (state / ".git").write_text("gitdir: /unused\n")
    (state / "data" / "goal_hunter.sqlite3").touch()


class HeartbeatFileQA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / hb.STATUS_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_private_unique_temp_and_no_secrets(self):
        hb.record_start(self.path, T0)
        hb.record_end(self.path, T0 + 40, result="failed",
                      reason="scan_failed token=123:ABC", state="local_ahead_unpushed")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [hb.STATUS_NAME])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        raw = self.path.read_text()
        self.assertNotIn("123:ABC", raw)
        data = json.loads(raw)
        self.assertEqual((data["last_reason"], data["last_state"]), ("unknown", "local_ahead_unpushed"))

    def test_existing_shared_tmp_name_is_neither_used_nor_truncated(self):
        decoy = self.dir / (hb.STATUS_NAME + ".tmp")
        decoy.write_text("keep")
        hb.record_end(self.path, T0, result="ok", elapsed=1)
        self.assertEqual(decoy.read_text(), "keep")

    def test_failed_write_leaves_previous_status_and_no_temp(self):
        hb.record_end(self.path, T0, result="ok", elapsed=1)
        before = self.path.read_bytes()
        with patch.object(hb.os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                hb.record_end(self.path, T0 + 180, result="ok", elapsed=1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.dir.iterdir()], [hb.STATUS_NAME])

    def test_success_resets_failures(self):
        hb.record_end(self.path, T0, result="failed", reason="scan_failed")
        hb.record_end(self.path, T0 + 180, result="failed", reason="scan_failed_timeout")
        self.assertEqual(hb.read_status(self.path)["consecutive_failures"], 2)
        hb.record_end(self.path, T0 + 360, result="ok", elapsed=41.234)
        data = hb.read_status(self.path)
        self.assertEqual((data["consecutive_failures"], data["last_success_at"]), (0, T0 + 360))


class MalformedStatusQA(unittest.TestCase):
    GOOD = {"schema": 1, "running": False, "last_started_at": T0, "last_finished_at": T0 + 40,
            "last_success_at": T0 + 40, "last_result": "ok", "last_reason": "", "last_state": "",
            "last_elapsed_seconds": 40.0, "consecutive_failures": 0}

    def check(self, raw_bytes):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / hb.STATUS_NAME
            p.write_bytes(raw_bytes)
            status = hb.read_status(p)
            report = hb.health(status, T0 + 60)
            json.dumps(report)  # always serialisable
            return report

    def test_good_status_is_healthy(self):
        self.assertEqual(self.check(json.dumps(self.GOOD).encode())["condition"], "ok")

    def test_malformed_values_fail_closed_without_echo(self):
        secret = "ghp_SECRET_VALUE"
        cases = [
            b"", b"{", b"[]", b"null", b"\xff\xfe", b"9" * 5000,
            json.dumps(dict(self.GOOD, schema=True)).encode(),
            json.dumps(dict(self.GOOD, schema=2)).encode(),
            json.dumps(dict(self.GOOD, last_started_at="1800000000")).encode(),
            json.dumps(dict(self.GOOD, last_finished_at=True)).encode(),
            json.dumps(dict(self.GOOD, last_finished_at=-5)).encode(),
            json.dumps(dict(self.GOOD, last_finished_at=[1])).encode(),
            json.dumps(dict(self.GOOD, last_elapsed_seconds={"x": 1})).encode(),
            json.dumps(dict(self.GOOD, consecutive_failures=True)).encode(),
            json.dumps(dict(self.GOOD, consecutive_failures=-1)).encode(),
            json.dumps(dict(self.GOOD, consecutive_failures=1.5)).encode(),
            json.dumps(dict(self.GOOD, consecutive_failures=10**9)).encode(),
            json.dumps(dict(self.GOOD, running="yes")).encode(),
            json.dumps(dict(self.GOOD, last_result="maybe")).encode(),
            json.dumps(dict(self.GOOD, last_result="failed", last_reason=secret)).encode(),
            json.dumps(dict(self.GOOD, last_result="failed", last_state=secret)).encode(),
            json.dumps(dict(self.GOOD, extra=secret)).encode(),
            b'{"schema": 1, "last_finished_at": NaN}',
            b'{"schema": 1, "last_finished_at": Infinity}',
            json.dumps({"schema": 1}).encode(),
        ]
        for raw in cases:
            with self.subTest(raw=raw[:60]):
                report = self.check(raw)
                self.assertFalse(report["healthy"])
                self.assertEqual(report["condition"], "status_unreadable")
                self.assertNotIn(secret, json.dumps(report))

    def test_health_rejects_foreign_dict_and_bad_clock(self):
        self.assertEqual(hb.health({"schema": 1, "last_reason": object()}, T0)["condition"],
                         "status_unreadable")
        self.assertEqual(hb.health(dict(self.GOOD), "now")["condition"], "clock_unavailable")
        self.assertEqual(hb.health(dict(self.GOOD), float("nan"))["condition"], "clock_unavailable")

    def test_symlinked_status_is_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "elsewhere.json"
            target.write_text(json.dumps(self.GOOD))
            link = Path(d) / hb.STATUS_NAME
            link.symlink_to(target)
            self.assertEqual(hb.health(hb.read_status(link), T0 + 60)["condition"],
                             "status_unreadable")


class HealthClassificationQA(unittest.TestCase):
    def status(self, **kw):
        return dict(MalformedStatusQA.GOOD, **kw)

    def test_never_ran(self):
        self.assertEqual(hb.health(None, T0)["condition"], "never_ran")

    def test_ok_boundary_and_missing_cycles(self):
        self.assertEqual(hb.health(self.status(), T0 + 40 + 420)["condition"], "ok")
        r = hb.health(self.status(), T0 + 40 + 421)
        self.assertEqual((r["condition"], r["missed_cycles"]), ("cycles_missing", 2))

    def test_running_and_hung(self):
        s = self.status(running=True, last_started_at=T0 + 200)
        self.assertEqual(hb.health(s, T0 + 260)["condition"], "running")
        self.assertEqual(hb.health(s, T0 + 200 + 236)["condition"], "cycle_hung_or_killed")

    def test_drift_push_and_plain_failure(self):
        f = dict(last_result="failed")
        self.assertEqual(hb.health(self.status(**f, last_reason="state_not_at_remote_head",
                                               last_state="remote_ahead"), T0 + 60)["condition"],
                         "state_drift")
        r = hb.health(self.status(**f, last_reason="scan_failed",
                                  last_state="local_ahead_unpushed"), T0 + 60)
        self.assertEqual((r["condition"], r["manual_action_required"]), ("state_push_failed", True))
        r = hb.health(self.status(**f, last_reason="scan_failed_timeout",
                                  last_state="diagnosis_skipped"), T0 + 60)
        self.assertEqual((r["condition"], r["manual_action_required"]), ("cycle_failed", False))


class FakeTransport:
    """gh/git/steps; any mutating git command aborts the test."""

    def __init__(self, *, head="aaa", remote="aaa", ancestors=(), known=True,
                 fail_step=None, head_after_step=None, clock_jump=None):
        self.head, self.remote, self.ancestors, self.known = head, remote, set(ancestors), known
        self.fail_step, self.head_after_step, self.clock_jump = fail_step, head_after_step, clock_jump
        self.calls, self.timeouts = [], []

    def __call__(self, argv, **options):
        self.calls.append(list(argv))
        self.timeouts.append(options.get("timeout"))
        if argv[0] == "gh":
            return f"{runner.OWNER_SWITCH}\ttrue\n{runner.PROD_SWITCH}\ttrue\n"
        if argv[0] == "git":
            sub = argv[1]
            if sub in {"fetch", "reset", "push", "pull", "checkout", "commit", "clean"}:
                raise AssertionError("diagnosis must stay read-only: " + sub)
            if sub == "ls-remote":
                return f"{self.remote}\trefs/heads/{runner.STATE_BRANCH}"
            if sub == "status":
                return ""
            if sub == "cat-file":
                if not self.known:
                    raise runner.GateError("state_git_unavailable")
                return ""
            if sub == "merge-base":
                if (argv[3], argv[4]) in self.ancestors:
                    return ""
                raise runner.GateError("state_git_unavailable")
            if argv[2] == "--path-format=absolute":
                return "/same/git/root"
            return "HEAD" if argv[2] == "--abbrev-ref" else self.head
        if self.fail_step and argv[1] == self.fail_step:
            if self.head_after_step:
                self.head = self.head_after_step  # local commit, push rejected
            if self.clock_jump:
                self.clock_jump()
            raise runner.GateError("scan_failed")
        return ""


class RunnerIntegrationQA(unittest.TestCase):
    def run_live(self, transport, *, now=T0, monotonic=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_state(root)
            patches = [patch.object(runner, "ROOT", root),
                       patch.object(runner, "check_release", return_value=True),
                       patch.object(runner, "command", side_effect=transport),
                       patch.dict(os.environ, {"TELEGRAM_TOKEN": "mock-secret-token",
                                               "TELEGRAM_GROUP_LATE_GOALS": "mock-room"})]
            if monotonic:
                patches.append(patch.object(runner.time, "monotonic", side_effect=monotonic))
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    code = runner.main(["--live"], now=lambda: now)
            raw = (root / hb.STATUS_NAME).read_text()
            with patch.object(runner, "ROOT", root), contextlib.redirect_stdout(io.StringIO()) as hout:
                hcode = runner.main(["--health"], now=lambda: now + 30)
            self.assertNotIn("mock-secret-token", raw + out.getvalue() + hout.getvalue())
            return code, json.loads(raw), json.loads(hout.getvalue()), hcode

    def test_success_is_healthy(self):
        code, status, health, hcode = self.run_live(FakeTransport())
        self.assertEqual((code, hcode, status["last_result"], health["condition"]), (0, 0, "ok", "ok"))

    def test_unpushed_local_commit_is_push_failure_without_retry(self):
        t = FakeTransport(fail_step="netrattler_lmg_fotmob.py", head_after_step="bbb",
                          ancestors={("aaa", "bbb")})
        code, status, health, hcode = self.run_live(t)
        self.assertEqual((code, hcode, status["last_state"], health["condition"]),
                         (1, 1, "local_ahead_unpushed", "state_push_failed"))
        steps = [c[1] for c in t.calls if c[0] not in {"git", "gh"}]
        self.assertEqual(steps.count("netrattler_lmg_fotmob.py"), 1)
        self.assertNotIn("netrattler_lmg_settle.py", steps)

    def test_preflight_drift_without_any_step(self):
        t = FakeTransport(head="aaa", remote="ccc", ancestors={("aaa", "ccc")})
        code, status, health, _ = self.run_live(t)
        self.assertEqual((code, status["last_reason"], status["last_state"], health["condition"]),
                         (1, "state_not_at_remote_head", "remote_ahead", "state_drift"))
        self.assertFalse([c for c in t.calls if c[0] not in {"git", "gh"}])

    def test_unknown_and_diverged_remote(self):
        _, s, h, _ = self.run_live(FakeTransport(remote="zzz", known=False))
        self.assertEqual((s["last_state"], h["condition"]), ("remote_unknown_locally", "state_drift"))
        _, s, h, _ = self.run_live(FakeTransport(remote="ddd"))
        self.assertEqual((s["last_state"], h["condition"]), ("diverged", "state_drift"))

    def test_plain_step_failure_in_sync(self):
        _, s, h, _ = self.run_live(FakeTransport(fail_step="netrattler_lmg_settle.py"))
        self.assertEqual((s["last_state"], h["condition"]), ("in_sync", "cycle_failed"))

    def _step_index(self, t):
        return [c[1] if len(c) > 1 else "" for c in t.calls].index("netrattler_lmg_fotmob.py")

    def test_exhausted_budget_skips_diagnosis_entirely(self):
        clock = {"t": 1000.0}

        def jump():
            clock["t"] += runner.CYCLE_SECONDS - 1  # < DIAGNOSIS_MIN_SECONDS left
        t = FakeTransport(fail_step="netrattler_lmg_fotmob.py", head_after_step="bbb",
                          ancestors={("aaa", "bbb")}, clock_jump=jump)
        code, status, health, _ = self.run_live(t, monotonic=lambda: clock["t"])
        self.assertEqual((code, status["last_state"], health["condition"]),
                         (1, "diagnosis_skipped", "cycle_failed"))
        self.assertEqual(t.calls[self._step_index(t) + 1:], [],
                         "no git command after the budget ran out")

    def test_diagnosis_timeouts_never_exceed_remaining_budget(self):
        clock = {"t": 1000.0}

        def jump():
            clock["t"] += runner.CYCLE_SECONDS - 5  # 5 s left
        t = FakeTransport(fail_step="netrattler_lmg_fotmob.py", head_after_step="bbb",
                          ancestors={("aaa", "bbb")}, clock_jump=jump)
        _, status, _, _ = self.run_live(t, monotonic=lambda: clock["t"])
        diag = t.timeouts[self._step_index(t) + 1:]
        self.assertTrue(diag and all(x <= 5 for x in diag), diag)
        self.assertEqual(status["last_state"], "local_ahead_unpushed")

    def test_unwritable_heartbeat_does_not_change_cycle_result(self):
        with patch.object(hb, "write_status", side_effect=OSError("disk")):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                make_state(root)
                with patch.object(runner, "ROOT", root), \
                        patch.object(runner, "check_release", return_value=True), \
                        patch.object(runner, "command", side_effect=FakeTransport()), \
                        patch.dict(os.environ, {"TELEGRAM_TOKEN": "x", "TELEGRAM_GROUP_LATE_GOALS": "y"}), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(runner.main(["--live"], now=lambda: T0), 0)
                self.assertIn("cycle_completed", out.getvalue())

    def test_lock_conflict_in_process_leaves_heartbeat_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_state(root)
            hb.record_start(root / hb.STATUS_NAME, T0)
            before = (root / hb.STATUS_NAME).read_bytes()
            with runner.local_lock(root / ".netrattler-lmg-direct.lock"), \
                    patch.object(runner, "ROOT", root), \
                    patch.object(runner, "command", side_effect=FakeTransport()), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(runner.main(["--live"], now=lambda: T0 + 99), 1)
            self.assertIn("scan_already_running", out.getvalue())
            self.assertEqual((root / hb.STATUS_NAME).read_bytes(), before)

    def test_health_cli_missing_cycles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hb.record_end(root / hb.STATUS_NAME, T0, result="ok", elapsed=30)
            with patch.object(runner, "ROOT", root), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(runner.main(["--health"], now=lambda: T0 + 3600), 1)
            r = json.loads(out.getvalue())
            self.assertEqual((r["condition"], r["missed_cycles"]), ("cycles_missing", 20))


DRIVER = textwrap.dedent('''
    import sys, time
    from pathlib import Path
    from unittest.mock import patch
    sys.path.insert(0, sys.argv[1])
    import netrattler_lmg_direct_scan as runner
    root, now, hold = Path(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    ready = root / "holder.ready"

    def fake(argv, **o):
        if argv[0] == "gh":
            return f"{runner.OWNER_SWITCH}\\ttrue\\n{runner.PROD_SWITCH}\\ttrue\\n"
        if argv[0] == "git":
            if argv[1] == "ls-remote":
                return "aaa\\trefs/heads/" + runner.STATE_BRANCH
            if argv[1] == "status":
                return ""
            if argv[2] == "--path-format=absolute":
                return "/same"
            return "HEAD" if argv[2] == "--abbrev-ref" else "aaa"
        if argv[1] == "netrattler_lmg_fotmob.py" and hold:
            ready.write_text("1")
            time.sleep(hold)
        return ""

    with patch.object(runner, "ROOT", root), patch.object(runner, "check_release", return_value=True), \\
            patch.object(runner, "command", side_effect=fake), \\
            patch.dict("os.environ", {"TELEGRAM_TOKEN": "x", "TELEGRAM_GROUP_LATE_GOALS": "y"}):
        code = runner.main(["--live"], now=lambda: now)
    sys.exit(code)
''')


class OverlappingProcessesQA(unittest.TestCase):
    def test_refused_parallel_process_never_overwrites_active_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_state(root)
            driver = root / "driver.py"
            driver.write_text(DRIVER)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            holder = subprocess.Popen([sys.executable, "-I", str(driver), str(HERE), str(root),
                                       str(T0), "3"], env=env, stdout=subprocess.PIPE, text=True)
            try:
                for _ in range(250):
                    if (root / "holder.ready").exists():
                        break
                    time.sleep(0.02)
                self.assertTrue((root / "holder.ready").exists(), "holder never took the lock")
                active = json.loads((root / hb.STATUS_NAME).read_text())
                self.assertEqual((active["running"], active["last_started_at"]), (True, T0))
                second = subprocess.run([sys.executable, "-I", str(driver), str(HERE), str(root),
                                         str(T0 + 50), "0"], env=env, capture_output=True,
                                        text=True, timeout=30)
                self.assertEqual(second.returncode, 1)
                self.assertIn("scan_already_running", second.stdout)
                still = json.loads((root / hb.STATUS_NAME).read_text())
                self.assertEqual(still, active, "refused run must not touch the heartbeat")
            finally:
                holder_out, _ = holder.communicate(timeout=30)
            self.assertEqual(holder.returncode, 0, holder_out)
            final = json.loads((root / hb.STATUS_NAME).read_text())
            self.assertEqual((final["running"], final["last_result"], final["last_started_at"]),
                             (False, "ok", T0))
            self.assertEqual([p.name for p in root.iterdir() if p.name.endswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
