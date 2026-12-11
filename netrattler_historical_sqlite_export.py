"""Read-only historical export; private transfer is performed by the workflow."""
import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from decimal import Decimal
from pathlib import Path

CUTOFF = "2025-07-01"
SPECS = (
    ("V2", "netrattler_match_history", "matches", ("division","match_date","home_team","away_team"), ("created_at",)),
    ("V2", "player_match_stats", "player_match_stats", ("id",), ()),
    ("V3", "netrattler_match_history", "matches", ("division","match_date","home_team","away_team"), ("created_at",)),
    ("V3", "odds_history", "odds", ("source","match_id","market","bookmaker","captured_date","selection"), ("captured_date","imported_at","raw","archived_at")),
    ("V4", "odds_history_archive", "odds", ("source","match_id","market","bookmaker","captured_date","selection"), ("captured_date","imported_at","raw","archived_at")),
    ("V4", "odds_history", "odds", ("source","match_id","market","bookmaker","captured_date","selection"), ("captured_date","imported_at","raw","archived_at")),
    ("V3", "netrattler_data_lake_raw", "raw", ("id",), ()),
)

# Older Football-Data imports stored the date in the raw match payload.
# Use a guarded date cast so malformed source values stay in Supabase.
RAW_MATCH_DAY = """
coalesce(match_date, case
    when source = 'Football-Data.co.uk' and entity_type = 'match'
    then (
        select case when pg_input_is_valid(iso, 'date') then iso::date end
        from (
            select case when source_day ~ '^[0-9]{2}/[0-9]{2}/[0-9]{4}$'
                then substring(source_day, 7, 4) || '-' ||
                     substring(source_day, 4, 2) || '-' ||
                     substring(source_day, 1, 2)
            end as iso
            from (select coalesce(payload->>'Date', payload->>'date', payload->'row'->>'Date') as source_day) original
        ) normalized
    )
end)
"""

def digest(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def init(db):
    db.executescript("""
    PRAGMA foreign_keys=ON;
    CREATE TABLE records(dataset TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(dataset,fingerprint)) WITHOUT ROWID;
    CREATE TABLE receipts(origin TEXT NOT NULL, original_key TEXT NOT NULL, dataset TEXT NOT NULL, fingerprint TEXT NOT NULL, metadata TEXT NOT NULL, row_hash TEXT NOT NULL, PRIMARY KEY(origin,original_key), FOREIGN KEY(dataset,fingerprint) REFERENCES records(dataset,fingerprint)) WITHOUT ROWID;
    CREATE INDEX receipt_record ON receipts(dataset,fingerprint);
    """)

def add(db, origin, dataset, key, core, metadata, original):
    parse=lambda x:json.loads(x,parse_float=Decimal)
    c,m=parse(core),parse(metadata)
    if c.keys() & m.keys() or {**c,**m} != parse(original):
        raise ValueError("lossless split failed")
    fp=digest(core)
    rh=digest(key,core,metadata)
    db.execute("INSERT OR IGNORE INTO records VALUES(?,?,?)",(dataset,fp,core))
    db.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?)",(origin,key,dataset,fp,metadata,rh))
    return rh

def verify(db, expected):
    if db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite integrity failure")
    for origin, info in expected.items():
        h=hashlib.sha256()
        n=0
        for key,core,meta,rh in db.execute("SELECT r.original_key,c.payload,r.metadata,r.row_hash FROM receipts r JOIN records c USING(dataset,fingerprint) WHERE r.origin=? ORDER BY r.original_key",(origin,)):
            if digest(key,core,meta)!=rh:
                raise ValueError("row hash mismatch")
            h.update(rh.encode())
            n+=1
        if n!=info["rows"] or h.hexdigest()!=info["sha256"]:
            raise ValueError("receipt count or hash mismatch")

def self_test():
    with sqlite3.connect(":memory:") as db:
        init(db)
        core='{"odds": 1.75}'
        for origin in ("V3.odds_history","V4.odds_history_archive"):
            rh=add(db,origin,"odds",'["x"]',core,'{"captured_date": "2024-01-01"}','{"odds": 1.75, "captured_date": "2024-01-01"}')
        info={"rows":1,"sha256":hashlib.sha256(rh.encode()).hexdigest()}
        verify(db,{k:info for k in ("V3.odds_history","V4.odds_history_archive")})
        assert db.execute("SELECT count(*) FROM records").fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM receipts").fetchone()[0]==2
        origin="V2.player_match_stats"
        payload='{"id": 123, "match_date": null, "date": "2025-06-30", "goals": 2}'
        rh=add(db,origin,"player_match_stats","[123]",payload,"{}",payload)
        verify(db,{origin:{"rows":1,"sha256":hashlib.sha256(rh.encode()).hexdigest()}})
        assert db.execute("SELECT payload FROM records WHERE dataset='player_match_stats'").fetchone()==(payload,)
    print("Offline lossless deduplication test passed")

def run(output, dry):
    import psycopg2
    from psycopg2 import sql
    expected={}
    counts={}
    db=None
    if not dry:
        output.mkdir(exist_ok=False)
        db=sqlite3.connect(output/"historical.sqlite")
        init(db)
    try:
        for version in ("V2","V3","V4"):
            dsn=os.environ.get(version+"_DATABASE_URL","")
            if not dsn:
                raise ValueError(version+" connection missing")
            with psycopg2.connect(dsn,connect_timeout=15,sslmode="require") as conn:
                conn.set_session(readonly=True,isolation_level="REPEATABLE READ")
                # Match-history timestamps are UTC. Apply the same cutoff and
                # serialize the same timestamp keys for every source project.
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL TIME ZONE 'UTC'")
                for v,table,dataset,keys,meta in SPECS:
                    if v!=version:
                        continue
                    origin=v+"."+table
                    ident=sql.Identifier("public",table)
                    match_day=sql.Identifier("match_date")
                    if dataset=="player_match_stats":
                        match_day=sql.SQL("coalesce((match_date AT TIME ZONE 'UTC')::date, date)")
                    elif dataset=="raw":
                        match_day=sql.SQL(RAW_MATCH_DAY)
                    with conn.cursor() as cur:
                        cur.execute(sql.SQL("SELECT count(*) FROM {} WHERE {} < %s").format(ident,match_day),(CUTOFF,))
                        count=cur.fetchone()[0]
                    counts[origin]=count
                    print(origin, "historical rows:",count)
                    if dry:
                        continue
                    # Only static football-data historical prices may merge across capture dates.
                    # Preserve all capture timestamps and raw metadata in separate receipts.
                    meta_expr=sql.SQL("ARRAY[{}]::text[]").format(sql.SQL(",").join(map(sql.Literal,meta))) if meta else sql.SQL("ARRAY[]::text[]")
                    if dataset=="odds":
                        meta_expr=sql.SQL("CASE WHEN t.source='football_data_co_uk' THEN {} ELSE ARRAY['imported_at','archived_at','raw']::text[] END").format(meta_expr)
                    key_expr=sql.SQL("jsonb_build_array({})::text").format(sql.SQL(",").join(sql.Identifier("t",k) for k in keys))
                    query=sql.SQL("SELECT k, (j - m)::text, (SELECT coalesce(jsonb_object_agg(e.key,e.value),'{{}}'::jsonb) FROM jsonb_each(j) e WHERE e.key=ANY(m))::text, j::text FROM (SELECT {} AS k,to_jsonb(t) AS j,{} AS m FROM {} t WHERE {} < %s) q ORDER BY k COLLATE \"C\"").format(key_expr,meta_expr,ident,match_day)
                    h=hashlib.sha256()
                    n=0
                    with conn.cursor(name="archive_"+table) as cur:
                        cur.itersize=2000
                        cur.execute(query,(CUTOFF,))
                        for key,core,metadata,original in cur:
                            h.update(add(db,origin,dataset,key,core,metadata,original).encode())
                            n+=1
                    if n!=count:
                        raise ValueError("source count mismatch")
                    expected[origin]={"rows":n,"sha256":h.hexdigest()}
                    db.commit()
        if dry:
            return
        verify(db,expected)
        canonical=db.execute("SELECT count(*) FROM records").fetchone()[0]
        receipts=db.execute("SELECT count(*) FROM receipts").fetchone()[0]
        db.close()
        db=None
        p=output/"historical.sqlite"
        with p.open("rb") as f:
            sha=hashlib.file_digest(f,"sha256").hexdigest()
        (output/"manifest.json").write_text(json.dumps({"cutoff":CUTOFF,"verified":True,"source_receipts":receipts,"canonical_records":canonical,"sources":expected,"sqlite_sha256":sha},indent=2)+"\n")
        print("Verified",receipts,"source receipts and",canonical,"canonical records")
    finally:
        if db is not None:
            db.close()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--dry-run",action="store_true")
    p.add_argument("--output",type=Path,default=Path("private-historical-export"))
    a=p.parse_args()
    try:
        if a.self_test:
            self_test()
        else:
            run(a.output,a.dry_run)
    except Exception as exc:
        raise SystemExit("Archive stopped safely: "+type(exc).__name__) from None
