#!/usr/bin/env python3
"""Read-only export of NETRATTLER V3 October 2026 odds."""
import argparse
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path

START, END = "2026-10-01", "2026-11-01"
COLS = ("source", "match_id", "market", "bookmaker", "captured_date", "home_team",
        "away_team", "match_date", "selection", "odds", "imported_at")
FILTER = " FROM public.odds_history WHERE match_date >= %s::date AND match_date < %s::date"
ROWS = "SELECT " + ",".join(f"{c}::text" for c in COLS) + FILTER
DB, RECEIPT = "v3-october-2026.sqlite", "manifest.json"
EXPECTED_ROUTE_HASH = "50c6b3574c355498fe3cd91552f7290eeb95c78326c9a1bfe132ce060678c7aa"


def valid_route(params):
    host, user = params.get("host", ""), params.get("user", "")
    direct = re.fullmatch(r"db\.([a-z0-9]{20})\.supabase\.co", host)
    pooled = (re.fullmatch(r"postgres\.([a-z0-9]{20})", user)
              if re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", host) else None)
    route = direct or pooled
    return (route is not None and not params.get("hostaddr") and not params.get("service")
            and hashlib.sha256(route[1].encode()).hexdigest() == EXPECTED_ROUTE_HASH)


def digest_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def append_digest(h, row):
    h.update((json.dumps(tuple(row), separators=(",", ":"), ensure_ascii=False) + "\n")
             .encode("utf-8"))


def reopen(path):
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
        if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity test failed")
        if tuple(x[1] for x in c.execute("PRAGMA table_info(odds_history)")) != COLS:
            raise ValueError("SQLite schema differs")
        h, n = hashlib.sha256(), 0
        for row in c.execute("SELECT " + ",".join(COLS) + " FROM odds_history ORDER BY rowid"):
            append_digest(h, row)
            n += 1
        return n, h.hexdigest()


def build(directory, rows, expected):
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    path = directory / DB
    h, n = hashlib.sha256(), 0
    with contextlib.closing(sqlite3.connect(path)) as c, c:
        c.execute("CREATE TABLE odds_history (" + ",".join(k + " TEXT" for k in COLS) + ")")
        command = "INSERT INTO odds_history VALUES (" + ",".join("?" for _ in COLS) + ")"
        batch = []
        for row in rows:
            values = tuple(row)
            if len(values) != 11 or any(v is not None and not isinstance(v, str) for v in values):
                raise ValueError("Non-text or incomplete PostgreSQL row")
            if values[7] is None or not START <= values[7] < END:
                raise ValueError("Out-of-scope date")
            append_digest(h, values)
            batch.append(values)
            n += 1
            if len(batch) >= 5000:
                c.executemany(command, batch)
                batch.clear()
        c.executemany(command, batch)
        if n != expected or n == 0:
            raise ValueError("Source row count changed or was zero")
    result = (n, h.hexdigest())
    if reopen(path) != result:
        raise ValueError("Reopened archive does not match streamed source")
    (directory / RECEIPT).write_text(json.dumps(
        {"source": "NETRATTLER V3", "table": "public.odds_history", "partition": "match_date",
         "start_inclusive": START, "end_exclusive": END, "rows": n, "columns": COLS,
         "encoding": "PostgreSQL text; timestamp timezone UTC; SQLite TEXT/NULL",
         "row_sha256": result[1], "file_sha256": digest_file(path)}, indent=2) + "\n")


def verify(directory):
    m = json.loads((directory / RECEIPT).read_text())
    if (m["source"], m["table"], m["partition"], m["start_inclusive"], m["end_exclusive"],
        tuple(m["columns"])) != ("NETRATTLER V3", "public.odds_history", "match_date", START, END, COLS):
        raise ValueError("Archive manifest scope differs")
    path = directory / DB
    if digest_file(path) != m["file_sha256"] or reopen(path) != (m["rows"], m["row_sha256"]):
        raise ValueError("Downloaded archive differs")
    print(f"Verified exact SQLite readback: {m['rows']} rows")


def main():
    p = argparse.ArgumentParser()
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--export-dir", type=Path)
    modes.add_argument("--verify-dir", type=Path)
    modes.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        with tempfile.TemporaryDirectory() as t:
            directory = Path(t) / "scratch"
            r = ("test", "fixture", "market", "book", "2026-10-19", "Home", "Away",
                 "2026-10-21", "selection", "1.5600", "2026-10-19 12:07:08.000193+00")
            build(directory, [r, r, (*r[:9], None, None)], 3)
            with contextlib.closing(sqlite3.connect(directory / DB)) as c:
                assert c.execute("SELECT odds,imported_at FROM odds_history ORDER BY rowid").fetchall() == [
                    r[9:], r[9:], (None, None)]
            verify(directory)
        return
    if a.verify_dir is not None:
        verify(a.verify_dir)
        return
    import psycopg2
    try:
        dsn = os.environ.get("V3_DATABASE_URL", "")
        if not dsn or not valid_route(psycopg2.extensions.parse_dsn(dsn)):
            raise SystemExit("V3 Database route does not match the expected project")
        with contextlib.closing(psycopg2.connect(dsn, sslmode="require",
                                                connect_timeout=15)) as cn:
            cn.set_session(readonly=True, isolation_level="REPEATABLE READ", autocommit=False)
            with cn.cursor() as cur:
                cur.execute("SET LOCAL TIME ZONE 'UTC'")
                cur.execute("SET LOCAL statement_timeout = '15min'")
                cur.execute("SHOW transaction_read_only")
                if cur.fetchone() != ("on",):
                    raise ValueError("PostgreSQL session is not read-only")
                cur.execute("SELECT column_name FROM information_schema.columns "
                            "WHERE table_schema='public' AND table_name='odds_history' "
                            "ORDER BY ordinal_position")
                if tuple(row[0] for row in cur.fetchall()) != COLS:
                    raise ValueError("V3 source schema differs from the exact 11-column contract")
                cur.execute("SELECT count(*)" + FILTER, (START, END))
                n = cur.fetchone()[0]
            if a.export_dir is None:
                print(f"Dry run, V3 October 2026: {n} rows; no archive written")
                return
            with cn.cursor(name="v3_october_odds_export") as cur:
                cur.itersize = 5000
                cur.execute(ROWS, (START, END))
                build(a.export_dir, cur, n)
    except psycopg2.Error as exc:
        raise SystemExit(f"V3 export failed (PostgreSQL code {exc.pgcode or 'connection'})") from None
    verify(a.export_dir)


if __name__ == "__main__":
    main()
