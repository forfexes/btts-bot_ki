"""Private, source-scoped CC0 archive mode of the All Source Harvester.

No Supabase or paid API calls. No automatic promotion into existing databases.
Only completed result observations; missing/ambiguous results are not invented.
"""
import argparse
import hashlib
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

SOURCE = "https://github.com/openfootball/football.json"
PATH_PATTERN = re.compile(r"^\d{4}(?:-\d{2})?/[^/]+\.json$")
def json_text(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
def valid_score(v):
    return isinstance(v,list) and len(v)==2 and all(type(x) is int and x>=0 for x in v)
def normalize(m, league, season):
    if not isinstance(m,dict):
        return None
    s=m.get("score")
    ft=s.get("ft") if isinstance(s,dict) else s
    ht=s.get("ht") if isinstance(s,dict) else None
    if not valid_score(ft):
        return None
    a,b=m.get("team1"),m.get("team2")
    if not all(isinstance(x,str) and x.strip() for x in (a,b)) or a.strip()==b.strip():
        return None
    try:
        d=date.fromisoformat(m["date"])
    except (KeyError,TypeError,ValueError):
        return None
    if d>date.today():
        return None
    ht=ht if valid_score(ht) else [None,None]
    return (league,d.isoformat(),a.strip(),b.strip(),*ft,*ht)
def build(root, output, revision):
    if not re.fullmatch(r"[a-f0-9]{40}",revision):
        raise ValueError("invalid source revision")
    if output.exists():
        raise FileExistsError(output)
    license_path=root/"LICENSE.md"
    if not license_path.is_file() or "CC0" not in license_path.read_text():
        raise ValueError("CC0 license not verified")
    files=sorted(p for p in root.rglob("*.json") if PATH_PATTERN.fullmatch(p.relative_to(root).as_posix()))
    if not files:
        raise ValueError("no season files found")
    output.parent.mkdir(parents=True,exist_ok=True)
    report={"source":SOURCE,"license":"CC0-1.0","source_revision":revision,"files":len(files),"observations":0,"skipped":0,"not_match_files":0,"conflicts":0,"files_with_errors":0}
    with sqlite3.connect(output) as db:
        db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE matches(league TEXT, match_date TEXT, home TEXT, away TEXT,
            ft_home INTEGER, ft_away INTEGER, ht_home INTEGER, ht_away INTEGER,
            PRIMARY KEY(league,match_date,home,away)) WITHOUT ROWID;
        CREATE TABLE evidence(league TEXT, match_date TEXT, home TEXT, away TEXT,
            source_path TEXT, payload_hash TEXT, payload TEXT,
            PRIMARY KEY(league,match_date,home,away,source_path,payload_hash),
            FOREIGN KEY(league,match_date,home,away) REFERENCES matches(league,match_date,home,away)) WITHOUT ROWID;
        CREATE TABLE source_files(path TEXT PRIMARY KEY, sha256 TEXT, rows INTEGER, accepted INTEGER, status TEXT);
        CREATE INDEX match_date_idx ON matches(match_date);
        """)
        for p in files:
            rel=p.relative_to(root).as_posix()
            raw=p.read_bytes()
            payload=json.loads(raw)
            matches=payload.get("matches") if isinstance(payload,dict) else None
            if not isinstance(matches,list):
                report["not_match_files"]+=1
                db.execute("INSERT INTO source_files VALUES(?,?,?,?,?)",(rel,hashlib.sha256(raw).hexdigest(),0,0,"not_match_file"))
                continue
            accepted=0
            for m in matches:
                row=normalize(m,p.stem,p.parent.name)
                if row is None:
                    report["skipped"]+=1
                    continue
                prev=db.execute("SELECT ft_home,ft_away,ht_home,ht_away FROM matches WHERE league=? AND match_date=? AND home=? AND away=?",row[:4]).fetchone()
                if prev:
                    if prev[:2]!=row[4:6] or (None not in prev[2:] and None not in row[6:] and prev[2:]!=row[6:]):
                        report["conflicts"]+=1
                    elif None in prev[2:] and None not in row[6:]:
                        db.execute("UPDATE matches SET ht_home=?,ht_away=? WHERE league=? AND match_date=? AND home=? AND away=?",(*row[6:],*row[:4]))
                else:
                    db.execute("INSERT INTO matches VALUES(?,?,?,?,?,?,?,?)",row)
                evidence=json_text(m)
                db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?)",(*row[:4],rel,hashlib.sha256(evidence.encode()).hexdigest(),evidence))
                accepted+=1
                report["observations"]+=1
            db.execute("INSERT INTO source_files VALUES(?,?,?,?,?)",(rel,hashlib.sha256(raw).hexdigest(),len(matches),accepted,"ok"))
        report["unique_matches"]=db.execute("SELECT count(*) FROM matches").fetchone()[0]
        report["evidence_rows"]=db.execute("SELECT count(*) FROM evidence").fetchone()[0]
        report["date_range"]=list(db.execute("SELECT min(match_date),max(match_date) FROM matches").fetchone())
    with sqlite3.connect(output) as db:
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("integrity check failed")
        if not report["unique_matches"] or report["conflicts"]:
            raise ValueError("empty archive or conflicting results; no publication")
        if db.execute("SELECT count(*) FROM matches").fetchone()[0]!=report["unique_matches"]:
            raise ValueError("row count mismatch")
        for ph,payload in db.execute("SELECT payload_hash,payload FROM evidence"):
            if hashlib.sha256(payload.encode()).hexdigest()!=ph:
                raise ValueError("payload verification failed")
    report["sqlite_sha256"]=hashlib.sha256(output.read_bytes()).hexdigest()
    report["verified"]=True
    report["scope"]="source-staging-only; cross-Supabase overlap not yet reconciled"
    output.with_suffix(".manifest.json").write_text(json.dumps(report,indent=2)+"\n")
    return report

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument("--source-dir",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--revision",required=True)
    a=p.parse_args(argv)
    print(json.dumps(build(a.source_dir,a.output,a.revision),indent=2))
    return 0
