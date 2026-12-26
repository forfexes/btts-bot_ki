"""Exact production helper and main hookup, offline, no provider/client imports."""
import ast
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).with_name("btts_bot.py")
TREE = ast.parse(SRC.read_text(encoding="utf-8"))
NAMES = {"_ntr_scheduled_afternoon_slot", "_ntr_tip_window"}
NODES = [n for n in TREE.body if
         (isinstance(n, ast.FunctionDef) and n.name in NAMES)
         or (isinstance(n, ast.Assign) and any(
             isinstance(t, ast.Name) and t.id == "_NTR_AFT_SLOTS" for t in n.targets))]
NS = {"timezone": timezone}
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SRC), "exec"), NS)
window = NS["_ntr_tip_window"]
slot = NS["_ntr_scheduled_afternoon_slot"]


def utc(s):
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def test_scheduled_afternoon_winter_and_summer():
    # Same 16:00 UTC weekend slot: 17:00 CET / 18:00 CEST.
    for now, finish, kickoff in (
        ("2026-12-26T16:05+00:00", "2026-12-27T11:00+00:00", "2026-12-26T17:30+00:00"),
        ("2026-07-04T16:05+00:00", "2026-07-05T10:00+00:00", "2026-07-04T16:30+00:00"),
    ):
        now, finish, kickoff = map(utc, (now, finish, kickoff))
        start, end, _ = window(now, True)
        oldstart, oldend, _ = window(now, False)
        assert start == now and end == oldend == finish
        assert start <= kickoff < oldstart
        assert not start <= now - timedelta(seconds=1)
        assert not (start <= end < end)
        assert start <= oldstart < end


def test_morning_evening_and_dst_boundary_unchanged():
    for s in ("2026-12-26T08:17+00:00", "2026-07-04T09:47+00:00",
              "2026-12-26T19:00+00:00", "2026-07-04T18:05+00:00",
              "2026-10-24T18:05+00:00", "2026-03-28T19:05+00:00"):
        assert window(utc(s), True) == window(utc(s), False)
    assert window(utc("2026-10-24T16:05+00:00"), True)[1] == utc("2026-10-25T11:00+00:00")
    assert window(utc("2026-03-28T16:05+00:00"), True)[1] == utc("2026-03-29T10:00+00:00")


def test_trusted_slot_and_malformed_fail_to_old_window():
    for v in NS["_NTR_AFT_SLOTS"]:
        with patch.object(Path, "read_text", return_value=json.dumps({"schedule":v})):
            assert slot("schedule", "event.json")
            assert not slot("push", "event.json")
            assert not slot("workflow_dispatch", "event.json")
    for v in ("0 19 * * *", "37 18 * * *", None, [], {}):
        with patch.object(Path, "read_text", return_value=json.dumps({"schedule":v})):
            assert not slot("schedule", "event.json")
    for bad in ("{", "[]", "null"):
        with patch.object(Path, "read_text", return_value=bad):
            assert not slot("schedule", "event.json")
    with patch.object(Path, "read_text", side_effect=OSError):
        assert not slot("schedule", "event.json")
    assert not slot("schedule", None)


def test_main_uses_existing_window_before_analysis_and_retains_cap():
    main = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name=="main")
    source = ast.get_source_segment(SRC.read_text(encoding="utf-8"), main)
    assert '_ntr_tip_window(now_utc, _afternoon_slot)' in source
    assert '_ntr_scheduled_afternoon_slot(' in source
    assert 'match_dt < _win_start_utc or match_dt >= _win_end_utc' in source
    assert 'NETRATTLER_PINNACLE_LOOP_BUDGET_SEC' in source
    assert source.index('_ntr_tip_window(now_utc, _afternoon_slot)') < source.index('match_dt < _win_start_utc')
