import json
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

SCRIPT = str(Path(__file__).with_name("netrattler_v4_l15_pilot.py"))
PL = "https://www.premierleague.com/en/match/1"
REV = "a"*40


def fixture():
    apps = [{"event_id":str(300+i), "played_on":f"2025-01-{25-i:02}",
             "appearance_evidence_url":PL} for i in range(15)]
    manifest = {"player_id":42, "team":"Exact Team", "cutoff_date":"2025-01-26", "appearances":apps}
    rows = [{**item, "source":"fpl_core_insights", "source_revision":REV, "fixture_evidence_url":PL,
             "source_url":f"https://github.com/olbauday/FPL-Core-Insights/blob/{REV}/data/playermatchstats.csv",
             "source_fixture": "match-"+item["event_id"], "player_id":42, "team":"Exact Team", "minutes":80,
             "fouls_committed":0, "fouls_drawn":2,"tackles":1,"sot":0} for item in apps]
    return manifest, rows


def run_pilot(tmp_path, monkeypatch, capsys, manifest, rows):
    p = tmp_path/"manifest.json"
    p.write_text(json.dumps(manifest))
    monkeypatch.setattr(sys,"argv",[SCRIPT,str(p)])
    monkeypatch.setenv("NETRATTLER_V4_URL","https://private-v4.supabase.co".replace("-",""))
    monkeypatch.setenv("NETRATTLER_V4_READ_KEY","offline-secret")
    with patch("requests.get",return_value=Mock(status_code=200,json=lambda:rows)) as getter, \
         patch("requests.post") as post:
        with pytest.raises(SystemExit) as done:
            runpy.run_path(SCRIPT,run_name="__main__")
    assert not post.called
    output=capsys.readouterr().out
    assert "offline-secret" not in output
    return done.value.code, json.loads(output), getter


def test_complete_window_and_zero_values(tmp_path,monkeypatch,capsys):
    code, output, getter=run_pilot(tmp_path,monkeypatch,capsys,*fixture())
    assert code==0
    assert output["status"]=="manifest_coverage_only"
    assert output["windows"]["15"]["observed"]["sot"]==15
    assert output["windows"]["15"]["covered"]["tackles"]
    assert getter.call_count==1
    kw=getter.call_args.kwargs
    assert kw["params"]["event_id"]=="in.("+",".join(str(i) for i in range(300,315))+")"
    assert kw["params"]["player_id"]=="eq.42" and not kw["allow_redirects"]


def test_missing_recent_cannot_be_replaced(tmp_path,monkeypatch,capsys):
    manifest, rows=fixture()
    rows.pop(0)
    rows[0]["sot"]=None
    rows[1]["team"]="Exact Team II"
    rows[2]["source_revision"]="bad"
    rows[3]["minutes"]=False
    code, output, _=run_pilot(tmp_path,monkeypatch,capsys,manifest,rows)
    assert code==0
    assert output["windows"]["5"]["eligible_rows"]==1
    assert output["windows"]["15"]["observed"]["sot"]==10
    assert not output["windows"]["15"]["covered"]["sot"]


def test_duplicate_is_not_used(tmp_path,monkeypatch,capsys):
    manifest, rows=fixture()
    rows.pop()
    rows.append({**rows[0],"fouls_committed":4})
    code, output, _=run_pilot(tmp_path,monkeypatch,capsys,manifest,rows)
    assert code==0
    assert not output["windows"]["5"]["covered"]["fouls_committed"]


@pytest.mark.parametrize("bad_id,bad_day",[("300,301","2025-01-25"),("300","2025-01-26")])
def test_invalid_manifest_is_rejected_before_request(tmp_path,monkeypatch,capsys,bad_id,bad_day):
    manifest, rows=fixture()
    manifest["appearances"][0].update(event_id=bad_id, played_on=bad_day)
    code, output, getter=run_pilot(tmp_path,monkeypatch,capsys,manifest,rows)
    assert code==2 and not getter.called and output["status"]=="input_or_read_failed"


def test_unexpected_older_v4_row_rejected(tmp_path,monkeypatch,capsys):
    manifest, rows=fixture()
    rows[0]["event_id"]="999"
    code, output, _=run_pilot(tmp_path,monkeypatch,capsys,manifest,rows)
    assert code==2 and output["status"]=="input_or_read_failed"
