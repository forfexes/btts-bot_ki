"""One Last Minute cycle for a single, always-on Linux host.

Offline by default: no providers, state writes or Telegram. The production
service must use --live and run as a dedicated user on a pinned, reviewed main
checkout. Keep secrets in the service's private EnvironmentFile, not argv.

Cutover, in this order:
1. Merge the workflow gates. Stop other external writers. Set the repository
   variable NETRATTLER_LMG_EXTERNAL_RUNNER=true; verify that scan,
   shadow-deep-poll and licensed-shadow have drained (including queued runs).
2. With the same dedicated git identity that can push state/goal-hunter, fetch
   that ref and mount a detached linked worktree at <checkout>/.lmg-state.
   Do not replace it with an empty SQLite file or reset an ahead/diverged state.
   Install the same requests/Pillow dependencies as the GitHub scan. The
   service's gh identity needs read access to repository Actions variables.
3. Supply TELEGRAM_TOKEN, TELEGRAM_GROUP_LATE_GOALS, and the existing optional
   API-Football credentials via the private environment. Use the same bot and
   destination as the existing workflow. A systemd Type=oneshot service runs:
   <venv>/bin/python <checkout>/netrattler_lmg_direct_scan.py --live
   Use a wall-clock systemd timer with OnCalendar=*-*-* *:0/3:00,
   AccuracySec=1s, Persistent=false; set TimeoutStartSec=175s on the service.
   Verify three consecutive timers, tracked separately from signals sent.
4. To roll back, stop the timer and wait for the service to exit before
   clearing the repository variable. Preserve and check the SQLite worktree.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from netrattler_lmg_owner_release import check_release

ROOT = Path(__file__).resolve().parent
STATE_BRANCH = "state/goal-hunter"
REPO = "forfexes/btts-bot_ki"
OWNER_SWITCH = "NETRATTLER_LMG_EXTERNAL_RUNNER"
PROD_SWITCH = "NETRATTLER_TG_PRODUCTION_APPROVED"
CYCLE_SECONDS = 165
SPORTSCORE_SECONDS = 30
STEPS = (
    ("init", ("netrattler_lmg_store.py", "init"), 35),
    ("scan", ("netrattler_lmg_fotmob.py",), 100),
    ("settle", ("netrattler_lmg_settle.py",), 45),
    ("shadow_settle", ("netrattler_lmg_shadow.py", "settle"), 15),
    ("status", ("netrattler_lmg_store.py", "status"), 7),
)


class GateError(RuntimeError):
    """Safe, fixed reason code (never a subprocess command or secret)."""


@contextmanager
def local_lock(path):
    # One timer/service owns this checkout; systemd also prevents overlap.
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise GateError("scan_already_running") from None
        yield fd
    finally:
        os.close(fd)


def command(args, *, root, timeout, env, code, capture=False, lock_fd=None):
    # Put the steps and any git grandchildren in a bounded process group.
    with subprocess.Popen(
        args, cwd=root, env=env, start_new_session=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.DEVNULL if capture else None,
        text=True, pass_fds=() if lock_fd is None else (lock_fd,),
    ) as child:
        try:
            out, _ = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            raise GateError(code + "_timeout") from None
        if child.returncode != 0:
            raise GateError(code)
        return out or ""


def live_preflight(root, state, env, deadline, fd):
    def run(args, code, cwd=root):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GateError("cycle_budget_expired")
        return command(args, root=cwd, env=env, timeout=min(12, remaining),
                       code=code, capture=True, lock_fd=fd).strip()

    # Read only the two relevant values, with an authenticated GitHub CLI.
    # An unavailable/unexpected response never authorizes a send.
    # Use one paginated list so a truly absent legacy global switch is
    # distinguishable from an authorization error.
    output = run([
        "gh", "api", "--hostname", "github.com", "--paginate", f"repos/{REPO}/actions/variables",
        "--jq", '.variables[] | select(.name=="' + OWNER_SWITCH +
        '" or .name=="' + PROD_SWITCH + '") | [.name,.value] | @tsv',
    ], "ownership_unverified")
    values = {}
    for row in output.splitlines():
        columns = row.split("\t")
        if len(columns) != 2 or columns[0] in values:
            raise GateError("ownership_unverified")
        values[columns[0]] = columns[1]
    if values.get(OWNER_SWITCH) != "true":
        raise GateError("external_ownership_not_approved")
    # Fail closed: only an explicit repository "true" authorizes external sends;
    # an absent production variable is not an approval.
    if values.get(PROD_SWITCH) != "true":
        raise GateError("production_send_disabled")

    if not state.is_dir() or not (state / ".git").is_file():
        raise GateError("detached_state_worktree_required")
    def git(*args, cwd=state, code="state_git_unavailable"):
        return run(["git", *args], code, cwd)
    root_common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root)
    state_common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if root_common != state_common or git("rev-parse", "--abbrev-ref", "HEAD") != "HEAD":
        raise GateError("detached_state_worktree_required")
    db_path = state / "data" / "goal_hunter.sqlite3"
    if not db_path.is_file() or git("status", "--porcelain", "--", "data/goal_hunter.sqlite3"):
        raise GateError("state_db_missing_or_dirty")
    # Never reset/overwrite this worktree. A failed push or parallel writer
    # requires reconciliation before another send.
    upstream = git("ls-remote", "--exit-code", "origin", "refs/heads/" + STATE_BRANCH)
    head = git("rev-parse", "HEAD")
    if upstream != head + "\trefs/heads/" + STATE_BRANCH:
        raise GateError("state_not_at_remote_head")


def run_cycle(root, env):
    started = time.monotonic()
    sportscore_slot = int(time.time()) // 180 % 4 == 0
    deadline = started + CYCLE_SECONDS
    if not check_release():
        raise GateError("owner_release_unverified")
    if not env.get("TELEGRAM_TOKEN") or not env.get("TELEGRAM_GROUP_LATE_GOALS"):
        raise GateError("telegram_credentials_missing")
    state = root / ".lmg-state"
    env = dict(env, LMG_SEND="false", LMG_SQLITE_SYNC="true",
               LMG_SQLITE_PATH=str(state / "data" / "goal_hunter.sqlite3"),
               LMG_STATE_WORKTREE=str(state), LMG_SHADOW_ENABLED="true",
               LMG_OWNER_CLEAN_RELEASED="1", GH_PROMPT_DISABLED="1",
               GIT_TERMINAL_PROMPT="0")
    lock = root / ".netrattler-lmg-direct.lock"
    with local_lock(lock) as fd:
        live_preflight(root, state, env, deadline, fd)
        for name, argv, limit in STEPS:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GateError("cycle_budget_expired")
            step_env = dict(env, LMG_SEND="true" if name in {"scan", "settle"} else "false")
            command([sys.executable, *argv], root=root, env=step_env,
                    timeout=min(limit, remaining), code=name + "_failed", lock_fd=fd)
        # Re-home the approved non-sending GitHub source-health collector.
        # Run at most once per 12-minute slot and only with room after the
        # important live scan/settlement. A health failure never repeats a send.
        if sportscore_slot and deadline - time.monotonic() >= SPORTSCORE_SECONDS:
            health_env = {k: v for k, v in env.items() if not k.startswith(
                ("TELEGRAM_", "API_FOOTBALL_", "SUPABASE_")
            )}
            health_env.update(LMG_SEND="false", LMG_SPORTSCORE_SHADOW="true",
                              SPORTSOURCE_CREDIT="Powered by SportScore — https://sportscore.com/")
            command([sys.executable, "netrattler_lmg_sportscore_shadow.py"],
                    root=root, env=health_env, timeout=SPORTSCORE_SECONDS,
                    code="sportscore_health_failed", lock_fd=fd)
    return round(time.monotonic() - started, 3)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="run one approved production cycle")
    args = parser.parse_args(argv)
    if not args.live:
        print(json.dumps({"mode": "offline", "steps": [step[0] for step in STEPS],
                          "goal_interval_seconds": 180, "sportscore_max_cadence_seconds": 720, "send": False}))
        return 0
    try:
        elapsed = run_cycle(ROOT, os.environ.copy())
    except GateError as err:
        print(json.dumps({"mode": "live", "status": "stopped", "reason": str(err)}), flush=True)
        return 1
    except OSError:
        print(json.dumps({"mode": "live", "status": "stopped",
                          "reason": "required_executable_or_path_unavailable"}), flush=True)
        return 1
    print(json.dumps({"mode": "live", "status": "cycle_completed", "elapsed_seconds": elapsed}),
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
