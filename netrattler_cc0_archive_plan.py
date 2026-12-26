"""Read-only local CC0 archive input planner; no download, training, or promotion."""
from collections import defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

from netrattler_free_archive import SOURCE, PATH_PATTERN, valid_score

REVISION="e6744429ee395bc86f247348c6184bb08d4eb361"
MANIFEST_SHA="bf453b5446bb2a44d9b1848c8b3ee215feff090641d50643676017c158fad37c"
SQLITE_SHA="8497b72cbab80d1330417fd52daded5772096d97fc2ae512099ca11c24e04551"
# Published release artifacts bind these bytes and declared source revision;
# this does not independently verify the builder checkout or original license file.
RELEASE_DAY=date(2026,12,1)
MAX_DB=64*1024*1024
MAX_ROWS=500000
COLS={
    "matches":("league","match_date","home","away","ft_home","ft_away","ht_home","ht_away"),
    "evidence":("league","match_date","home","away","source_path","payload_hash","payload"),
    "source_files":("path","sha256","rows","accepted","status"),
}


def _digest(path, maximum):
    path=Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size>maximum:
        raise ValueError("invalid local archive file")
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(65536),b""):
            h.update(block)
    return h.hexdigest()


def _unique_json(pairs):
    out={}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate manifest key")
        out[k]=v
    return out


def _count(n):
    if type(n) is not int or not 0<=n<=MAX_ROWS:
        raise ValueError("invalid manifest count")
    return n


def _score(row):
    ft,ht=row[4:6],row[6:8]
    if any(type(x) is not int or x<0 for x in ft):
        raise ValueError("invalid final score")
    if ht!=(None,None) and any(type(x) is not int or x<0 or x>f for x,f in zip(ht,ft)):
        raise ValueError("invalid halftime score")


def _identity(row):
    if len(row)!=8 or any(not isinstance(x,str) or not x.strip() or x!=x.strip() for x in (row[0],row[1],row[2],row[3])):
        raise ValueError("invalid identity")
    if row[2]==row[3] or date.fromisoformat(row[1]).isoformat()!=row[1]:
        raise ValueError("invalid fixture date/team")
    _score(row)
    return tuple(row[:4])


def _normalize_archived(original,league):
    """Deterministic recheck of stored raw score, not a fixture final-status receipt."""
    if not isinstance(original,dict):
        return None
    score=original.get("score")
    ft=score.get("ft") if isinstance(score,dict) else score
    ht=score.get("ht") if isinstance(score,dict) else None
    if not valid_score(ft):
        return None
    home,away=original.get("team1"),original.get("team2")
    if not all(isinstance(v,str) and v.strip() for v in (home,away)) or home.strip()==away.strip():
        return None
    try:
        day=date.fromisoformat(original["date"])
    except (KeyError,TypeError,ValueError):
        return None
    if day>RELEASE_DAY:
        return None
    return (league,day.isoformat(),home.strip(),away.strip(),*ft,*(ht if valid_score(ht) else (None,None)))


def verified_rows(database,manifest,*,manifest_sha=MANIFEST_SHA,sqlite_sha=SQLITE_SHA):
    """Tests may supply synthetic checksums; normal callers use pinned release hashes."""
    if _digest(manifest,16384)!=manifest_sha or _digest(database,MAX_DB)!=sqlite_sha:
        raise ValueError("archive digest mismatch")
    meta=json.loads(Path(manifest).read_text(encoding="utf-8"),object_pairs_hook=_unique_json)
    if (meta.get("source")!=SOURCE or meta.get("license")!="CC0-1.0"
            or meta.get("source_revision")!=REVISION or meta.get("verified") is not True
            or meta.get("sqlite_sha256")!=sqlite_sha or meta.get("conflicts")!=0
            or meta.get("files_with_errors")!=0):
        raise ValueError("unverified pinned CC0 archive")
    nm,ne,no,nf=(_count(meta.get(k)) for k in ("unique_matches","evidence_rows","observations","files"))
    uri=Path(database).resolve().as_uri()+"?mode=ro&immutable=1"
    with sqlite3.connect(uri,uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("archive integrity check failed")
        tables=db.execute("SELECT name,type FROM sqlite_master WHERE type IN ('table','view','trigger')").fetchall()
        if set(tables)!={(t,"table") for t in COLS}:
            raise ValueError("unexpected archive schema")
        for table,columns in COLS.items():
            if tuple(r[1] for r in db.execute(f"PRAGMA table_info({table})"))!=columns:
                raise ValueError("archive schema mismatch")
        for table,n in (("matches",nm),("evidence",ne),("source_files",nf)):
            if db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]!=n:
                raise ValueError("archive count mismatch")
        files={}
        accepted=0
        for path,sha,rows,good,status in db.execute("SELECT * FROM source_files"):
            if (not PATH_PATTERN.fullmatch(path) or not re.fullmatch("[0-9a-f]{64}",sha)
                    or type(rows) is not int or type(good) is not int or not 0<=good<=rows
                    or status not in ("ok","not_match_file") or path in files):
                raise ValueError("invalid source file receipt")
            files[path]=status
            accepted+=good
        if accepted!=no:
            raise ValueError("observation count mismatch")
        matches={}
        for row in db.execute("SELECT * FROM matches"):
            key=_identity(row)
            if key in matches:
                raise ValueError("duplicate match")
            matches[key]=row
        ft_proof=set();ht_proof=set()
        for league,day,home,away,source_path,sha,payload in db.execute("SELECT * FROM evidence"):
            key=(league,day,home,away)
            if (key not in matches or files.get(source_path)!="ok" or Path(source_path).stem!=league
                    or hashlib.sha256(payload.encode()).hexdigest()!=sha):
                raise ValueError("unverified evidence")
            original=json.loads(payload,object_pairs_hook=_unique_json)
            norm=_normalize_archived(original,league)
            current=matches[key]
            if not norm or tuple(norm[:6])!=tuple(current[:6]):
                raise ValueError("score or identity conflict")
            ft_proof.add(key)
            if norm[6:]!=(None,None):
                if norm[6:]!=current[6:]:
                    raise ValueError("halftime evidence conflict")
                ht_proof.add(key)
        if ft_proof!=set(matches) or any(row[6:]!=(None,None) and k not in ht_proof for k,row in matches.items()):
            raise ValueError("missing measured score proof")
    if not matches or meta.get("date_range")!=[min(k[1] for k in matches),max(k[1] for k in matches)]:
        raise ValueError("archive date range mismatch")
    return tuple(matches[k] for k in sorted(matches))


def _collision_key(row):
    # Quarantine only, never use a display-name normalization as a join.
    def team(s):
        s=unicodedata.normalize("NFKC",s).casefold()
        s=re.sub(r"\b(fc|cf|ac|sc|sv|afc)\b"," ",s)
        return " ".join(re.sub(r"[^\w]+"," ",s).split())
    return row[1],tuple(sorted((team(row[2]),team(row[3]))))


def plan(archive,baseline,*,calibration_start,evaluation_start,baseline_namespace):
    """Baseline must be a complete, independently mapped local projection using
    native Openfootball league namespace; unknown mappings must not be guessed.
    Only actual exact nonduplicate rows are nominated. Never trains a model."""
    if baseline_namespace!=SOURCE:
        raise ValueError("baseline native league mapping required")
    calibration=date.fromisoformat(calibration_start).isoformat()
    evaluation=date.fromisoformat(evaluation_start).isoformat()
    if calibration>=evaluation:
        raise ValueError("disjoint chronological boundaries required")
    if len(archive)>MAX_ROWS or len(baseline)>MAX_ROWS or not baseline:
        raise ValueError("baseline and bounded archive required")
    seen={}; buckets=defaultdict(set);conflict=set()
    old=set()
    for label,rows in (("baseline",baseline),("archive",archive)):
        for row in rows:
            row=tuple(row)
            key=_identity(row)
            # Native code grammar, rather than display league aliases.
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*",key[0]):
                raise ValueError("baseline league namespace not mapped")
            buckets[_collision_key(row)].add(key)
            if key in seen and seen[key][4:]!=row[4:]:
                conflict.add(key)
            seen.setdefault(key,row)
            if label=="baseline":
                old.add(key)
    for keys in buckets.values():
        if len(keys)>1:
            conflict.update(keys)
    eligible={}
    for row in archive:
        key=_identity(row)
        if key not in old and key not in conflict:
            eligible[key]=tuple(row)
    # Complete-day, disjoint splits only. A downstream feature builder must use\n    # observations with date < feature date; no same-day kickoff evidence exists.\n    # No final/regulation/walkover/supersession proof or settlement authorization.
    ordered=sorted(eligible.values(),key=lambda r:(r[1],r[0],r[2],r[3]))
    fit=tuple(r for r in ordered if r[1]<calibration)
    cal=tuple(r for r in ordered if calibration<=r[1]<evaluation)
    untouched=tuple(r for r in ordered if r[1]>=evaluation)
    return {"fit":fit,"calibration":cal,"evaluation":untouched,
            "all_partitions_nonempty":bool(fit and cal and untouched),
            "baseline_duplicates":len({_identity(r) for r in archive}&old),
            "quarantined_archive":len({_identity(r) for r in archive}&conflict)}
