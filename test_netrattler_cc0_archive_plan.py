from pathlib import Path
import hashlib
import json
import pytest

from netrattler_free_archive import build,SOURCE
from netrattler_cc0_archive_plan import verified_rows,plan,REVISION


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def local_fixture(tmp_path):
    inp=tmp_path/"source"
    inp.mkdir()
    (inp/"LICENSE.md").write_text("CC0")
    season=inp/"2024-25";season.mkdir()
    rows=[{"date":"2025-01-01","team1":"Alpha","team2":"Beta","score":{"ft":[2,0],"ht":[1,0]}},
          {"date":"2025-03-01","team1":"Gamma","team2":"Delta","score":{"ft":[0,0]}}]
    (season/"en.1.json").write_text(json.dumps({"matches":rows}))
    db=tmp_path/"matches.sqlite"
    build(inp,db,REVISION)
    manifest=db.with_suffix(".manifest.json")
    return db,manifest


def verify(db,manifest):
    return verified_rows(db,manifest,manifest_sha=sha(manifest),sqlite_sha=sha(db))


def test_builder_actual_schema_and_measured_zero(tmp_path):
    db,m=local_fixture(tmp_path)
    rows=verify(db,m)
    assert rows==(('en.1','2025-01-01','Alpha','Beta',2,0,1,0),
                  ('en.1','2025-03-01','Gamma','Delta',0,0,None,None))
    # Actual pinned release checksums cannot be replaced by arbitrary fixture data.
    with pytest.raises(ValueError):verified_rows(db,m)
    baseline=[('en.1','2024-12-01','Other','Team',1,1,None,None)]
    out=plan(rows,baseline,calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace=SOURCE)
    assert len(out["fit"])==len(out["evaluation"])==1
    assert out["calibration"]==() and not out["all_partitions_nonempty"]


def test_manifest_and_evidence_tamper(tmp_path):
    import sqlite3
    db,m=local_fixture(tmp_path)
    original=json.loads(m.read_text());before=sha(db)
    for key,value in [("license","unknown"),("source_revision","f"*40),
                      ("unique_matches",99),("conflicts",1),("verified",False)]:
        changed={**original,key:value};m.write_text(json.dumps(changed))
        with pytest.raises(ValueError):verify(db,m)
    m.write_text(json.dumps(original))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE evidence SET payload='{}'")
    changed={**original,"sqlite_sha256":sha(db)}
    m.write_text(json.dumps(changed))
    assert sha(db)!=before
    with pytest.raises(ValueError):verify(db,m)


def test_exact_baseline_dedup_conflict_and_normalized_collision():
    a=('en.1','2025-01-01','Alpha','Beta',1,0,None,None)
    b=('en.1','2025-02-01','A FC','B',1,0,None,None)
    c=('en.1','2025-03-01','Gamma','Delta',0,0,None,None)
    d=('en.1','2025-03-01','X','Y',2,1,None,None)
    e=('en.1','2025-04-01','Other','Club',2,1,None,None)
    baseline=[a,('en.2','2025-02-01','A','B',1,0,None,None),
              ('en.1','2025-04-01','Other','Club',1,1,None,None)]
    out=plan([a,b,c,d,e],baseline,calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace=SOURCE)
    assert out["baseline_duplicates"]==2
    assert out["quarantined_archive"]==2
    assert out["fit"]==out["calibration"]==()
    assert set(out["evaluation"])=={c,d}
    with pytest.raises(ValueError):plan([c],baseline,calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace="display")


def test_baseline_required_and_invalid_halftime_rejected():
    row=('en.1','2025-01-01','Alpha','Beta',1,0,2,0)
    with pytest.raises(ValueError):plan([row],[],calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace=SOURCE)
    baseline=[('en.1','2024-01-01','X','Y',1,0,None,None)]
    with pytest.raises(ValueError):plan([row],baseline,calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace=SOURCE)


def test_complete_day_fit_calibration_untouched_evaluation():
    baseline=[('en.1','2024-01-01','X','Y',1,0,None,None)]
    archive=[('en.1','2025-01-01','A','B',1,0,None,None),
             ('en.1','2025-02-01','C','D',2,0,None,None),
             ('en.1','2025-03-01','E','F',2,2,None,None),
             ('en.2','2025-03-01','G','H',0,0,None,None)]
    p=plan(archive,baseline,calibration_start="2025-02-01",evaluation_start="2025-03-01",baseline_namespace=SOURCE)
    assert p["all_partitions_nonempty"]
    assert [len(p[k]) for k in ("fit","calibration","evaluation")]==[1,1,2]
    assert max(r[1] for r in p["fit"])<min(r[1] for r in p["calibration"])
    assert max(r[1] for r in p["calibration"])<min(r[1] for r in p["evaluation"])
    with pytest.raises(ValueError):plan(archive,baseline,calibration_start="2025-03-01",
                                        evaluation_start="2025-03-01",baseline_namespace=SOURCE)


def test_archive_verification_uses_pinned_release_day_not_runtime_clock(tmp_path,monkeypatch):
    import netrattler_cc0_archive_plan as planner
    db,m=local_fixture(tmp_path)
    assert verify(db,m)
    from datetime import date
    monkeypatch.setattr(planner,"RELEASE_DAY",date(2024,12,31))
    with pytest.raises(ValueError):verify(db,m)
