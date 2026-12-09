"""No live requests: test the import's actual __main__ entry point."""
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest


def _run(monkeypatch, responses, *args):
    monkeypatch.setenv("SUPABASE_URL", "https://test.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "mock")
    monkeypatch.setenv("FPLCI_SEASONS", "test-season")
    monkeypatch.setenv("FPLCI_MAX_GW", "2")
    if "FPLCI_STOP_MB" not in os.environ:
        monkeypatch.setenv("FPLCI_STOP_MB", "0")
    monkeypatch.setattr(sys, "argv", ["netrattler_fplci_import.py", *args])
    csv = {
        "matches.csv": "match_id,finished,kickoff_time,home_team,away_team\nprem-1,true,2025-01-01,1,2\n",
        "playermatchstats.csv": "match_id,player_id,minutes_played\n" + "prem-1,1,90\n" * 401,
        "teams.csv": "id,code,name\n1,1,Home\n2,2,Away\n",
        "players.csv": "player_id,web_name,team_code,position\n1,Test,1,MID\n",
    }
    def get(url, **_):
        return Mock(status_code=200, content=csv[url.rsplit("/", 1)[-1]].encode())

    with patch("requests.get", side_effect=get) as reads, patch("requests.post", side_effect=responses) as writes:
        with pytest.raises(SystemExit) as stop:
            runpy.run_path(str(Path(__file__).with_name("netrattler_fplci_import.py")), run_name="__main__")
    return stop.value.code, reads.call_count, writes


@pytest.mark.parametrize("status,code", [(503, "53100"), (402, "payment_required")])
def test_capacity_stops_after_one_denied_write(monkeypatch, capsys, status, code):
    result, reads, writes = _run(monkeypatch, [Mock(status_code=status, json=lambda: {"code": code})])
    assert (result, reads, writes.call_count) == (75, 4, 1)
    assert "capacity_paused" in capsys.readouterr().out


def test_capacity_preserves_previously_acknowledged_count(monkeypatch, capsys):
    result, reads, writes = _run(monkeypatch, [Mock(status_code=201),
        Mock(status_code=503, json=lambda: {"code": "53100"})])
    assert (result, reads, writes.call_count) == (75, 4, 2)
    assert "'written': 400" in capsys.readouterr().out


def test_generic_http_error_is_not_false_success_or_storage(monkeypatch, capsys):
    result, reads, writes = _run(monkeypatch, [Mock(status_code=503, json=lambda: {"code": "other"})])
    assert (result, reads, writes.call_count) == (1, 4, 1)
    assert "capacity_paused" not in capsys.readouterr().out


def test_dry_and_success(monkeypatch):
    result, reads, writes = _run(monkeypatch, [], "--dry")
    assert (result, reads, writes.call_count) == (0, 8, 0)
    result, reads, writes = _run(monkeypatch, [Mock(status_code=201)] * 5)
    assert (result, reads, writes.call_count) == (0, 8, 5)
    assert all("fplci_player_match" in c.args[0] for c in writes.call_args_list[:4])
    assert "netrattler_card_diag" in writes.call_args.args[0]


def test_chained_sync_depends_on_import_success():
    import re
    yaml = pytest.importorskip("yaml")
    path = Path(__file__).parent / ".github/workflows/netrattler_fplci_import.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["import"]["steps"]
    scripts = [(i, step) for i, step in enumerate(steps) if re.match(r"python netrattler_", step.get("run", ""))]
    assert len(scripts) == 2
    assert scripts[0][1]["run"] == "python netrattler_fplci_import.py"
    assert scripts[1][1]["run"] == "python netrattler_game_log_sync.py"
    assert scripts[1][1]["if"] == "success()"
    assert not scripts[0][1].get("continue-on-error")

def test_diagnostic_capacity_blocks_chained_jobs(monkeypatch):
    responses = [Mock(status_code=201)] * 4 + [Mock(status_code=503, json=lambda: {"code": "53100"})]
    result, reads, writes = _run(monkeypatch, responses)
    assert (result, reads, writes.call_count) == (75, 8, 5)

def test_timeout_stops_without_retry(monkeypatch):
    import requests
    result, reads, writes = _run(monkeypatch, [requests.Timeout()])
    assert (result, reads, writes.call_count) == (1, 4, 1)


def test_db_size_backpressure_blocks_writes(monkeypatch, capsys):
    monkeypatch.setenv("FPLCI_STOP_MB", "430")
    size = Mock(status_code=200, json=lambda: {"mb": 457})
    result, reads, writes = _run(monkeypatch, [size])
    assert (result, writes.call_count) == (75, 1)  # only the size RPC, no upsert
    assert "capacity_paused" in capsys.readouterr().out
