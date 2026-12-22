"""Local heartbeat and offline healthcheck for the external Last Minute runner.

Diagnosis only: this module never resets, retries, fetches, pushes or sends.
The status file holds fixed, whitelisted codes and numbers only, never tokens,
argv, environment values or subprocess output. Writes happen only while the
caller holds the runner's exclusive lock.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import tempfile

STATUS_NAME = ".netrattler-lmg-direct.status.json"
CYCLE_SECONDS = 180          # systemd OnCalendar cadence
SERVICE_TIMEOUT = 175        # TimeoutStartSec of the oneshot service
MISSED_GRACE = 60            # tolerated timer/clock jitter
SCHEMA = 1
MAX_FAILURES = 1_000_000
MAX_STATUS_BYTES = 4096
CLOCK_SLACK = 120            # tolerated forward skew of stored timestamps

_STEP_CODES = ("init_failed", "scan_failed", "settle_failed", "shadow_settle_failed",
               "status_failed", "sportscore_health_failed", "ownership_unverified",
               "state_git_unavailable", "state_diagnosis_failed")
REASON_CODES = frozenset(
    {"unknown", "owner_release_unverified", "telegram_credentials_missing",
     "external_ownership_not_approved", "production_send_disabled",
     "detached_state_worktree_required", "state_db_missing_or_dirty",
     "state_not_at_remote_head", "cycle_budget_expired",
     "required_executable_or_path_unavailable"}
    | set(_STEP_CODES) | {c + "_timeout" for c in _STEP_CODES})
STATE_CODES = frozenset({"in_sync", "local_ahead_unpushed", "remote_ahead", "diverged",
                         "remote_unknown_locally", "unavailable", "diagnosis_skipped"})
RESULT_CODES = frozenset({"ok", "failed"})
STATE_DRIFT_REASONS = frozenset({"state_not_at_remote_head", "state_db_missing_or_dirty",
                                 "detached_state_worktree_required"})
DRIFT_STATES = frozenset({"remote_ahead", "diverged", "remote_unknown_locally"})
PUSH_FAILED_STATES = frozenset({"local_ahead_unpushed"})


def safe_code(value, allowed) -> str:
    return value if isinstance(value, str) and value in allowed else "unknown"


def _number(value, *, optional=True):
    if value is None and optional:
        return None
    if type(value) not in (int, float):  # excludes bool and subclasses
        raise ValueError("bad_number")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError("bad_number") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError("bad_number")
    return value


def _code(value, allowed, *, empty_ok=True, none_ok=False):
    if value is None and none_ok:
        return None
    if type(value) is not str:
        raise ValueError("bad_code_type")
    if value == "" and empty_ok:
        return ""
    if value not in allowed:
        raise ValueError("bad_code")
    return value


def validate(raw) -> dict:
    """Strict schema and chronology; anything unexpected raises ValueError."""
    if type(raw) is not dict or type(raw.get("schema")) is not int or raw["schema"] != SCHEMA:
        raise ValueError("bad_schema")
    allowed = {"schema", "running", "last_started_at", "last_finished_at", "last_success_at",
               "last_result", "last_reason", "last_state", "last_elapsed_seconds",
               "consecutive_failures"}
    if set(raw) - allowed:
        raise ValueError("unknown_field")
    running = raw.get("running", False)
    if type(running) is not bool:
        raise ValueError("bad_running")
    failures = raw.get("consecutive_failures", 0)
    if type(failures) is not int or not 0 <= failures <= MAX_FAILURES:
        raise ValueError("bad_failures")
    result = _code(raw.get("last_result"), RESULT_CODES, empty_ok=False, none_ok=True)
    reason = _code(raw.get("last_reason", ""), REASON_CODES)
    state = _code(raw.get("last_state", ""), STATE_CODES)
    started = _number(raw.get("last_started_at"))
    finished = _number(raw.get("last_finished_at"))
    success = _number(raw.get("last_success_at"))
    elapsed = _number(raw.get("last_elapsed_seconds"))
    # Chronology, fail closed.
    if success is not None and (finished is None or success > finished):
        raise ValueError("bad_chronology")
    if running:
        if started is None:
            raise ValueError("running_without_start")
        if finished is not None and finished > started:
            raise ValueError("bad_chronology")  # previous finish must precede current start
    else:
        if finished is None:
            if started is not None or result is not None:
                raise ValueError("bad_chronology")
        else:
            if result is None or (started is not None and finished < started):
                raise ValueError("bad_chronology")
    if result == "ok" and (reason or success != finished):
        raise ValueError("bad_result_fields")
    if result == "failed" and not reason:
        raise ValueError("bad_result_fields")
    return {"schema": SCHEMA, "running": running,
            "last_started_at": started, "last_finished_at": finished,
            "last_success_at": success, "last_elapsed_seconds": elapsed,
            "last_result": result, "last_reason": reason, "last_state": state,
            "consecutive_failures": failures}


def read_status(path: Path):
    """Returns None (never ran), a validated dict, or {"corrupt": True}."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        return {"corrupt": True}
    try:
        data = os.read(fd, MAX_STATUS_BYTES + 1)
    except OSError:
        return {"corrupt": True}
    finally:
        os.close(fd)
    if len(data) > MAX_STATUS_BYTES:
        return {"corrupt": True}
    try:
        return validate(json.loads(data.decode("utf-8")))
    except (ValueError, TypeError, OverflowError, UnicodeDecodeError, RecursionError):
        return {"corrupt": True}


def write_status(path: Path, data: dict) -> None:
    """Unique private temp file in the same directory, fsync, atomic replace."""
    path = Path(path)
    clean = validate(data)
    payload = json.dumps(clean, sort_keys=True).encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".netrattler-lmg-direct.status.", suffix=".tmp",
                               dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(payload)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp, path)
        tmp = None
    finally:
        if fd != -1:
            os.close(fd)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
    try:
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _previous(path):
    old = read_status(path)
    return {} if old is None or old.get("corrupt") else dict(old)


def record_start(path: Path, now: float) -> None:
    old = _previous(path)
    old.update(schema=SCHEMA, running=True, last_started_at=_number(now, optional=False))
    write_status(path, old)


def record_end(path: Path, now: float, *, result: str, reason: str = "",
               state: str = "", elapsed: float | None = None) -> None:
    old = _previous(path)
    ok = result == "ok"
    now = _number(now, optional=False)
    failures = 0 if ok else min(int(old.get("consecutive_failures") or 0) + 1, MAX_FAILURES)
    old.update(schema=SCHEMA, running=False, last_finished_at=now,
               last_result="ok" if ok else "failed",
               last_reason="" if ok else safe_code(reason, REASON_CODES),
               last_state=safe_code(state, STATE_CODES) if state else "",
               last_elapsed_seconds=None if elapsed is None else round(_number(elapsed), 3),
               consecutive_failures=failures)
    if ok:
        old["last_success_at"] = now
    write_status(path, old)


def health(status, now) -> dict:
    """Pure classification from validated values only; never echoes raw input."""
    try:
        now = _number(now, optional=False)
    except ValueError:
        return {"healthy": False, "condition": "clock_unavailable"}
    if status is None:
        return {"healthy": False, "condition": "never_ran"}
    try:
        s = None if type(status) is dict and status.get("corrupt") is True else validate(status)
    except (ValueError, TypeError, OverflowError, AttributeError):
        s = None
    if s is None:
        return {"healthy": False, "condition": "status_unreadable"}
    stamps = [x for x in (s["last_started_at"], s["last_finished_at"], s["last_success_at"])
              if x is not None]
    if any(x > now + CLOCK_SLACK for x in stamps):
        # Future timestamps or a clock rollback: nothing here can be trusted.
        return {"healthy": False, "condition": "clock_inconsistent"}
    out = {"last_started_at": s["last_started_at"], "last_finished_at": s["last_finished_at"],
           "last_success_at": s["last_success_at"],
           "consecutive_failures": s["consecutive_failures"]}
    started, finished = s["last_started_at"], s["last_finished_at"]
    if started is None and finished is None:
        return dict(out, healthy=False, condition="status_unreadable")
    if s["running"] and started is not None and now - started > SERVICE_TIMEOUT + MISSED_GRACE:
        return dict(out, healthy=False, condition="cycle_hung_or_killed",
                    seconds_since_start=round(now - started, 1))
    last_seen = max(x for x in (started, finished) if x is not None)
    gap = now - last_seen
    if gap > 2 * CYCLE_SECONDS + MISSED_GRACE:
        return dict(out, healthy=False, condition="cycles_missing",
                    seconds_since_last_cycle=round(gap, 1),
                    missed_cycles=int(gap // CYCLE_SECONDS))
    if s["running"]:
        return dict(out, healthy=True, condition="running")
    if s["last_result"] == "ok":
        return dict(out, healthy=True, condition="ok")
    reason, state = s["last_reason"] or "unknown", s["last_state"]
    if state in PUSH_FAILED_STATES:
        condition = "state_push_failed"
    elif reason in STATE_DRIFT_REASONS or state in DRIFT_STATES:
        condition = "state_drift"
    else:
        condition = "cycle_failed"
    return dict(out, healthy=False, condition=condition, reason=reason, state=state,
                manual_action_required=condition in {"state_push_failed", "state_drift"})
