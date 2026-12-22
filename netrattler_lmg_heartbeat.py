"""Local heartbeat and offline healthcheck for the external Last Minute runner.

Diagnosis only: this module never resets, retries, fetches, pushes or sends.
The status file holds fixed reason codes and timestamps, never tokens, argv,
environment values or subprocess output.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

STATUS_NAME = ".netrattler-lmg-direct.status.json"
CYCLE_SECONDS = 180          # systemd OnCalendar cadence
SERVICE_TIMEOUT = 175        # TimeoutStartSec of the oneshot service
MISSED_GRACE = 60            # tolerated timer/clock jitter
SCHEMA = 1

_CODE = re.compile(r"^[a-z0-9_]{1,64}$")
STATE_DRIFT_REASONS = {"state_not_at_remote_head", "state_db_missing_or_dirty",
                       "detached_state_worktree_required"}
# Local commit exists that the remote branch lacks: a push did not land.
PUSH_FAILED_STATES = {"local_ahead_unpushed"}
STATE_CODES = {"in_sync", "local_ahead_unpushed", "remote_ahead", "diverged",
               "remote_unknown_locally", "unavailable"}


def safe_code(value, allowed=None) -> str:
    text = str(value or "")
    if allowed is not None:
        return text if text in allowed else "unknown"
    return text if _CODE.match(text) else "unknown"


def read_status(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"schema": SCHEMA, "corrupt": True}
    return data if isinstance(data, dict) else {"schema": SCHEMA, "corrupt": True}


def write_status(path: Path, data: dict) -> None:
    """Atomic replace in the same directory; readers never see a partial file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps(data, sort_keys=True).encode("utf-8")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    try:
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def record_start(path: Path, now: float) -> None:
    old = read_status(path) or {}
    if old.get("corrupt"):
        old = {}
    old.update(schema=SCHEMA, running=True, last_started_at=float(now))
    write_status(path, old)


def record_end(path: Path, now: float, *, result: str, reason: str = "",
               state: str = "", elapsed: float | None = None) -> None:
    old = read_status(path) or {}
    if old.get("corrupt"):
        old = {}
    ok = result == "ok"
    old.update(
        schema=SCHEMA, running=False, last_finished_at=float(now),
        last_result="ok" if ok else "failed",
        last_reason="" if ok else safe_code(reason),
        last_state=safe_code(state, STATE_CODES) if state else "",
        last_elapsed_seconds=None if elapsed is None else round(float(elapsed), 3),
        consecutive_failures=0 if ok else int(old.get("consecutive_failures") or 0) + 1,
    )
    if ok:
        old["last_success_at"] = float(now)
    write_status(path, old)


def health(status: dict | None, now: float) -> dict:
    """Pure classification; the caller decides what to alert. No side effects."""
    if status is None:
        return {"healthy": False, "condition": "never_ran"}
    if status.get("corrupt") or status.get("schema") != SCHEMA:
        return {"healthy": False, "condition": "status_unreadable"}
    started = status.get("last_started_at")
    finished = status.get("last_finished_at")
    out = {"last_started_at": started, "last_finished_at": finished,
           "last_success_at": status.get("last_success_at"),
           "consecutive_failures": int(status.get("consecutive_failures") or 0)}
    if status.get("running") and started is not None:
        age = now - started
        if age > SERVICE_TIMEOUT + MISSED_GRACE:
            return dict(out, healthy=False, condition="cycle_hung_or_killed",
                        seconds_since_start=round(age, 1))
    last_seen = max(x for x in (started, finished, 0.0) if x is not None)
    gap = now - last_seen
    if gap > 2 * CYCLE_SECONDS + MISSED_GRACE:
        return dict(out, healthy=False, condition="cycles_missing",
                    seconds_since_last_cycle=round(gap, 1),
                    missed_cycles=int(gap // CYCLE_SECONDS))
    if status.get("running"):
        return dict(out, healthy=True, condition="running")
    if status.get("last_result") == "ok":
        return dict(out, healthy=True, condition="ok")
    reason = status.get("last_reason") or "unknown"
    state = status.get("last_state") or ""
    if state in PUSH_FAILED_STATES:
        condition = "state_push_failed"
    elif reason in STATE_DRIFT_REASONS or state in {"remote_ahead", "diverged", "remote_unknown_locally"}:
        condition = "state_drift"
    else:
        condition = "cycle_failed"
    # Diagnosis only: manual reconciliation is required for any state problem.
    return dict(out, healthy=False, condition=condition, reason=reason, state=state,
                manual_action_required=condition in {"state_push_failed", "state_drift"})
