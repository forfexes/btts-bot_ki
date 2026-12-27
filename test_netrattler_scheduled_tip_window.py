"""Exact production helper and main hookup, offline, no provider/client imports."""
import ast
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).with_name("btts_bot.py")
TREE = ast.parse(SRC.read_text(encoding="utf-8"))
NAMES = {"_ntr_scheduled_slot", "_ntr_scheduled_afternoon_slot", "_ntr_tip_window"}
NODES = [n for n in TREE.body if
         (isinstance(n, ast.FunctionDef) and n.name in NAMES)
         or (isinstance(n, ast.Assign) and any(
             isinstance(t, ast.Name) and t.id in {"_NTR_AFT_SLOTS", "_NTR_MORNING_SLOTS"} for t in n.targets))]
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
    call = '_ntr_tip_window(now_utc, _afternoon_slot, morning_slot=_morning_slot)'
    assert call in source
    assert '_ntr_scheduled_slot(' in source
    assert '_afternoon_slot = _scheduled_slot in _NTR_AFT_SLOTS' in source
    assert '_morning_slot = _scheduled_slot in _NTR_MORNING_SLOTS' in source
    assert 'match_dt < _win_start_utc or match_dt >= _win_end_utc' in source
    assert 'NETRATTLER_PINNACLE_LOOP_BUDGET_SEC' in source
    assert source.index(call) < source.index('match_dt < _win_start_utc')


def test_trusted_delayed_morning_slot_recovers_only_remaining_same_day_window():
    parser = NS["_ntr_scheduled_slot"]
    for raw in NS["_NTR_MORNING_SLOTS"]:
        for now, expected_end, kickoff in (
            ("2026-12-27T15:42:00+00:00", "2026-12-27T19:00:00+00:00", "2026-12-27T17:00:00+00:00"),
            ("2026-07-04T14:42:00+00:00", "2026-07-04T18:00:00+00:00", "2026-07-04T16:00:00+00:00"),
            ("2026-10-25T13:00:00+00:00", "2026-10-25T19:00:00+00:00", "2026-10-25T15:00:00+00:00"),
            ("2026-03-29T12:00:00+00:00", "2026-03-29T18:00:00+00:00", "2026-03-29T15:00:00+00:00"),
        ):
            now, expected_end, kickoff = map(utc, (now, expected_end, kickoff))
            with patch.object(Path, "read_text", return_value=json.dumps({"schedule":raw})):
                selected = parser("schedule","event.json")
                assert selected == raw and selected not in NS["_NTR_AFT_SLOTS"]
            start, end, _ = window(now, False, morning_slot=(selected in NS["_NTR_MORNING_SLOTS"]))
            oldstart, _, _ = window(now)
            assert start == now < kickoff < end == oldstart == expected_end
            assert not (start <= now - timedelta(seconds=1) < end)
            assert not (start <= expected_end < end)
            assert not (start <= expected_end + timedelta(hours=12) < end)


def test_delayed_morning_flag_does_not_change_other_valid_windows():
    for value in ("2026-12-27T08:17:00+00:00", "2026-12-27T12:59:59+00:00",
                  "2026-12-27T19:00:00+00:00", "2026-07-04T18:00:00+00:00",
                  "2026-07-04T11:59:59+00:00"):
        assert window(utc(value), morning_slot=True) == window(utc(value))
    parser = NS["_ntr_scheduled_slot"]
    now = utc("2026-12-27T15:42:00+00:00")
    for event_name, event in (("push",{"schedule":"17 8 * * *"}),
                              ("workflow_dispatch",{"schedule":"17 8 * * *"}),
                              ("schedule",{"schedule":"0 19 * * *"}),
                              ("schedule",{"schedule":"17 8 * * * "}),
                              ("schedule",{"schedule":None}),
                              ("schedule",{"schedule":[]})):
        with patch.object(Path,"read_text",return_value=json.dumps(event)):
            selected=parser(event_name,"event.json")
        assert selected not in NS["_NTR_MORNING_SLOTS"]
        assert window(now, morning_slot=(selected in NS["_NTR_MORNING_SLOTS"]))==window(now)
    assert window(now, True, morning_slot=True)==window(now,True)
