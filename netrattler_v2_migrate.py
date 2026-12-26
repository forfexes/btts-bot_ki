#!/usr/bin/env python3
"""Copy big archive tables from the main Supabase project (REST) to the V2 project (Postgres).
Copy only - never deletes in the source. Secrets are read from env and never printed.
MODE=check|schema|copy|verify|missing|size|rest|rotate   TABLES=comma list"""
import json
import os
import sys
import time
import requests
from netrattler_free_quota import CapacityBlocked, FREE_TARGETS, require_free_headroom, verify_target

SRC_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SRC_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY", "")
DST_DSN = os.environ.get("V2_DATABASE_URL", "")
for _k in ("V2_SUPABASE_URL", "V2_SUPABASE_SERVICE_KEY"):  # tolerate a postgres URI saved under another V2 secret name
    if not DST_DSN.startswith("postgres") and os.environ.get(_k, "").startswith("postgres"):
        DST_DSN = os.environ[_k]
MODE = os.environ.get("MODE", "check")
TABLES = [t for t in os.environ.get("TABLES", "player_game_log,player_match_stats,odds_history").split(",") if t]
PAGE = 1000
SAFE_MODES = frozenset({'check', 'schema', 'copy', 'verify', 'missing', 'size', 'rest', 'rotate'})
MIB = 1024 * 1024

DDL = {
"odds_history": """create table if not exists odds_history (source text, match_id text, market text, bookmaker text,
 captured_date date, home_team text, away_team text, match_date date, selection text, odds numeric,
 imported_at timestamptz, primary key (source, match_id, market, bookmaker, captured_date, selection));
 create index if not exists idx_oh_market on odds_history (market, captured_date desc)""",
"player_game_log": """create table if not exists player_game_log (player_key text, event_id text, source text, player_id text,
 player_name text, team text, league text, home_team text, away_team text, match_date date, minutes real, shots real,
 sot real, goals real, assists real, fouls_committed real, fouls_won real, tackles real, yellow_cards real, red_cards real,
 saves real, offsides real, passes real, xg real, xa real, updated_at timestamptz, primary key (player_key, event_id));
 create index if not exists pgl_team_date_idx on player_game_log (team, match_date desc);
 create index if not exists pgl_player_date_idx on player_game_log (player_key, match_date desc)""",
"player_match_stats": """create table if not exists player_match_stats (id bigint primary key, source text, event_id text, player_id text,
 player_name text, team text, league text, home_team text, away_team text, match_date timestamptz, stat_name text,
 stat_value double precision, stat_text text, created_at timestamptz, match_id text, team_name text, minutes numeric,
 shots numeric, sot numeric, goals numeric, assists numeric, passes numeric, tackles numeric, fouls_committed numeric,
 fouls_won numeric, cards numeric, corners numeric, updated_at timestamptz, xg numeric, xa numeric, player text, match text,
 date date, shots_on_target numeric, yellow_cards numeric, red_cards numeric, data_hash text, collected_at timestamptz,
 position text, opponent text, home_away text, saves numeric, interceptions numeric, clearances numeric, offsides numeric,
 key_passes numeric, duels numeric, duels_won numeric, touches numeric, crosses numeric);
 create index if not exists pms_player_stat_date on player_match_stats (player_name, stat_name, match_date)""",
"netrattler_match_history": """create table if not exists netrattler_match_history (division text, match_date date,
 home_team text, away_team text, ft_home smallint, ft_away smallint, ht_home smallint, ht_away smallint,
 source text, created_at timestamptz, primary key (division, match_date, home_team, away_team))""",
"netrattler_data_lake_raw": """create table if not exists netrattler_data_lake_raw (id uuid primary key, source text,
 source_type text, url text, league text, season text, match_date date, entity_type text, entity_name text,
 market text, category text, payload jsonb, data_hash text unique, collected_at timestamptz);
 create index if not exists ndlr_source_date on netrattler_data_lake_raw (source, match_date desc)""",
"ml_tips": """create table if not exists ml_tips (id bigint primary key, match_id text, home_team text, away_team text, league text,
 date text, time text, market text, tip text, odds float8, confidence integer, probability float8, value_rating text,
 features jsonb, created_at timestamptz, bot_version text, result text, settled boolean, settled_at timestamptz, actual_score text)""",
"netrattler_learning_events": """create table if not exists netrattler_learning_events (event_id text primary key, pick_key text,
 tip_date date, market text, league text, source text, player text, builder_type text, legs integer, odds_bucket text,
 probability float8, odds float8, closing_odds float8, clv float8, outcome smallint, profit_units float8, brier float8,
 logloss float8, payload jsonb, settled_at timestamptz, created_at timestamptz)""",
"x1_player_snapshots": """create table if not exists x1_player_snapshots (id bigint primary key, captured_at timestamptz,
 match_name text, subgame_title text, g integer, t integer, line numeric, odds numeric, player text, side integer)""",
}
# columns copied (raw jsonb is intentionally NOT copied for odds_history: saves ~80 MB)
COLS = {
"odds_history": "source,match_id,market,bookmaker,captured_date,home_team,away_team,match_date,selection,odds,imported_at",
"player_game_log": "player_key,event_id,source,player_id,player_name,team,league,home_team,away_team,match_date,minutes,shots,sot,goals,assists,fouls_committed,fouls_won,tackles,yellow_cards,red_cards,saves,offsides,passes,xg,xa,updated_at",
"player_match_stats": "id,source,event_id,player_id,player_name,team,league,home_team,away_team,match_date,stat_name,stat_value,stat_text,created_at,match_id,team_name,minutes,shots,sot,goals,assists,passes,tackles,fouls_committed,fouls_won,cards,corners,updated_at,xg,xa,player,match,date,shots_on_target,yellow_cards,red_cards,data_hash,collected_at,position,opponent,home_away,saves,interceptions,clearances,offsides,key_passes,duels,duels_won,touches,crosses",
"netrattler_match_history": "division,match_date,home_team,away_team,ft_home,ft_away,ht_home,ht_away,source,created_at",
"netrattler_data_lake_raw": "id,source,source_type,url,league,season,match_date,entity_type,entity_name,market,category,payload,data_hash,collected_at",
}
COLS.update({
"ml_tips": "id,match_id,home_team,away_team,league,date,time,market,tip,odds,confidence,probability,value_rating,features,created_at,bot_version,result,settled,settled_at,actual_score",
"netrattler_learning_events": "event_id,pick_key,tip_date,market,league,source,player,builder_type,legs,odds_bucket,probability,odds,closing_odds,clv,outcome,profit_units,brier,logloss,payload,settled_at,created_at",
"x1_player_snapshots": "id,captured_at,match_name,subgame_title,g,t,line,odds,player,side",
})
ORDER = {"ml_tips": "id", "netrattler_learning_events": "event_id", "x1_player_snapshots": "id",
         "odds_history": "source,match_id,market,bookmaker,captured_date,selection",
         "player_game_log": "player_key,event_id", "player_match_stats": "id",
         "netrattler_match_history": "division,match_date,home_team,away_team",
         "netrattler_data_lake_raw": "id"}

def H(extra=None):
    h = {"apikey": SRC_KEY, "Authorization": f"Bearer {SRC_KEY}"}
    h.update(extra or {}); return h

def src_count(t):
    r = requests.get(f"{SRC_URL}/rest/v1/{t}?select=*&limit=1", headers=H({"Prefer": "count=exact", "Range": "0-0"}), timeout=60)
    r.raise_for_status()
    return int(r.headers["content-range"].split("/")[-1])

if os.environ.get("TARGET", "v2") == "v3" and os.environ.get("V3_DATABASE_URL", "").startswith("postgres"):
    DST_DSN = os.environ["V3_DATABASE_URL"]
    os.environ["V2_REGION"] = os.environ.get("V3_REGION", os.environ.get("V2_REGION", "eu-west-2"))


def _parse_dsn(dsn):
    """Manual parse (passwords may contain [ ] @ etc.). Returns (user, password, host, port, db) or None."""
    import re
    from urllib.parse import unquote
    m = re.match(r"^postgres(?:ql)?://([^:]+):(.*)@([^@/]+?)(?::(\d+))?/([^?]*)", dsn.strip())
    if not m:
        return None
    user, pw, host, port, db = m.groups()
    if pw.startswith("[") and pw.endswith("]"):  # placeholder brackets copied by mistake
        pw = pw[1:-1]
    # psycopg2 receives keyword arguments, not a URI: decode each userinfo field once.
    # Legacy raw special characters and literal plus signs remain unchanged.
    try:
        user, pw = (unquote(value, errors="strict") for value in (user, pw))
    except UnicodeError:
        return None
    if "\x00" in user or "\x00" in pw:
        return None
    return user, pw, host, port or "5432", db or "postgres"


def _pooler_variants(dsn, region=None):
    p = _parse_dsn(dsn)
    if not p:
        return []
    user, pw, host, port, db = p
    out = []
    if host.startswith("db.") and host.endswith(".supabase.co"):
        ref = host.split(".")[1]
        if "." not in user:
            user = f"{user}.{ref}"
        region = region or os.environ.get("V2_REGION", "eu-west-2")
        for pre in ("aws-0", "aws-1"):
            out.append(dict(user=user, password=pw, host=f"{pre}-{region}.pooler.supabase.com", port=5432, dbname=db))
    return out


def dst(dsn=None, region=None):
    import psycopg2
    dsn = DST_DSN if dsn is None else dsn
    p = _parse_dsn(dsn)
    cands = []
    if p:
        user, pw, host, port, db = p
        cands.append(dict(user=user, password=pw, host=host, port=int(port), dbname=db))
    cands += _pooler_variants(dsn, region)
    last = None
    for kw in cands:
        try:
            return psycopg2.connect(connect_timeout=20, sslmode="require", **kw)
        except Exception as e:
            last = e
            print("connect attempt failed:", type(e).__name__)
    raise last or RuntimeError("archive PostgreSQL route unavailable")



def _probe_connect(target, dsn):
    region = os.environ.get(f"{target.upper()}_REGION", os.environ.get("V2_REGION", "eu-west-2"))
    return dst(dsn, region)


def check_target_write(target, dsn, rows=()):
    if target not in FREE_TARGETS:
        raise CapacityBlocked("unsupported archive destination")
    verify_target(target, dsn, _parse_dsn)
    require_free_headroom(_probe_connect, _parse_dsn, rows=rows)


def archive_candidates(target=None, env=None):
    """Only the requested destination; never spill into another project on error."""
    env = os.environ if env is None else env
    target = (target or env.get("TARGET", "v2")).lower()
    if target not in FREE_TARGETS:
        return []
    names = [target]
    out = []
    for n in names:
        dsn = env.get(f"{n.upper()}_DATABASE_URL", "")
        if n == "v2" and not dsn.startswith("postgres"):
            dsn = DST_DSN if n == target else ""
            for _k in ("V2_SUPABASE_URL", "V2_SUPABASE_SERVICE_KEY"):
                if not dsn.startswith("postgres") and env.get(_k, "").startswith("postgres"):
                    dsn = env[_k]
        if dsn.startswith("postgres") and dsn not in [d for _, d in out]:
            out.append((n, dsn))
    return out


def pick_archive(sizes_mb, max_mb):
    """Pick the configured target only; an alternate destination is never implicit."""
    if not sizes_mb:
        return None
    name, size = sizes_mb[0]
    return name if name in FREE_TARGETS and size is not None and size < max_mb else None


def max_archive_bytes():
    # A caller can lower the ceiling, not raise it past the operational limit.
    return min(425, int(os.environ.get("ROTATE_MAX_MB", "425"))) * MIB


def database_size_bytes(cur):
    cur.execute("select pg_database_size(current_database())")
    return int(cur.fetchone()[0])


def guarded_page(cur, rows, limit):
    # Leave headroom for page overhead/index growth; the destination capacity
    # guard remains authoritative and an insert rejection fails the job.
    payload = len(json.dumps(rows, ensure_ascii=False).encode("utf-8"))
    reserve = max(MIB, payload * 4)
    if database_size_bytes(cur) + reserve > limit:
        raise RuntimeError("archive capacity guard: copy stopped; source retained")


def rotate_dst():
    """Connect only to the requested archive if its quota guard allows the write."""
    global DST_DSN
    max_bytes = max_archive_bytes()
    sizes, conns = [], {}
    for name, dsn in archive_candidates():
        check_target_write(name, dsn)
        DST_DSN = dsn
        os.environ["V2_REGION"] = os.environ.get(f"{name.upper()}_REGION", os.environ.get("V2_REGION", "eu-west-2"))
        try:
            c = dst(); cur = c.cursor()
            size = database_size_bytes(cur); c.commit()
        except Exception as e:
            print("archive", name, "unreachable:", type(e).__name__); sizes.append((name, None)); continue
        print("archive", name, "size_mib", round(size / MIB, 2))
        sizes.append((name, size)); conns[name] = (c, cur, dsn)
        if size < max_bytes and len(sizes) == 1:
            break  # configured target still has room
    chosen = pick_archive(sizes, max_bytes)
    for name, (c, _cur, _d) in conns.items():
        if name != chosen:
            try: c.close()
            except Exception: pass
    if not chosen:
        print("ALL ARCHIVES FULL:", sizes); return None, None
    c, cur, DST_DSN = conns[chosen]
    print("archive target:", chosen)
    return c, cur


def rotate():
    """Copy old non-training odds idempotently; never modify the source."""
    import datetime as dt

    hot = int(os.environ.get("HOT_DAYS", "3"))
    if hot < 1:
        raise ValueError("HOT_DAYS must be at least 1")
    dry = os.environ.get("DRY_RUN", "true").lower() != "false"
    cutoff = (dt.date.today() - dt.timedelta(days=hot)).isoformat()
    base = f"{SRC_URL}/rest/v1/odds_history"
    filters = f"captured_date=lt.{cutoff}&source=neq.football_data_co_uk"
    response = requests.get(
        f"{base}?select=source&{filters}&limit=1",
        headers=H({"Prefer": "count=exact", "Range": "0-0"}),
        timeout=120,
    )
    response.raise_for_status()
    source_count = int(response.headers["content-range"].split("/")[-1])
    print("copy-only odds cutoff", cutoff, "source rows observed:", source_count, "dry_run:", dry)
    if dry or not source_count:
        print("no rows written; source retained")
        return

    from psycopg2.extras import execute_values

    limit = max_archive_bytes()
    c, cur = rotate_dst()
    if c is None:
        raise RuntimeError("no archive target below capacity limit; source retained")
    cols = COLS["odds_history"].split(",")
    offset, inserted = 0, 0
    started = time.monotonic()
    try:
        guarded_page(cur, [], limit)
        target = os.environ.get("TARGET", "v2").lower()
        # Avoid allocating new indexes or relations in the capped Free projects.
        if target not in FREE_TARGETS:
            for stmt in DDL["odds_history"].split(";"):
                if stmt.strip():
                    cur.execute(stmt)
            c.commit()
        while time.monotonic() - started < float(os.environ.get("MAX_SECONDS", "1800")):
            response = requests.get(
                f"{base}?select={COLS['odds_history']}&{filters}&order={ORDER['odds_history']}&limit={PAGE}&offset={offset}",
                headers=H(), timeout=120,
            )
            response.raise_for_status()
            rows = response.json()
            if not rows:
                if offset != source_count:
                    raise RuntimeError("source count changed during copy; source retained")
                print("copy finished: rows read", offset, "rows newly inserted", inserted,
                      "source retained; no restore verification performed")
                return
            guarded_page(cur, rows, limit)
            check_target_write(target, DST_DSN, rows)
            ids = execute_values(
                cur, f"insert into odds_history ({','.join(cols)}) values %s on conflict do nothing returning 1",
                [tuple(row[k] for k in cols) for row in rows], page_size=PAGE, fetch=True,
            )
            c.commit()
            offset += len(rows)
            inserted += len(ids)
            print("copy progress: rows read", offset, "rows newly inserted", inserted)
        raise RuntimeError("copy time limit reached; source retained")
    finally:
        c.close()


def main():
    if MODE not in SAFE_MODES:
        raise ValueError("unsupported copy-only mode")
    target = os.environ.get("TARGET", "v2").lower()
    if target not in FREE_TARGETS:
        raise CapacityBlocked("unsupported archive destination")
    print("secrets present: src_url=%s src_key=%s v2_dsn=%s" % (bool(SRC_URL), bool(SRC_KEY), bool(DST_DSN)))
    if not (SRC_URL and SRC_KEY and (DST_DSN or MODE == "rotate")):
        print("MISSING SECRET(S) - stop"); sys.exit(1)
    if MODE == "rotate":
        rotate(); return
    if MODE == "schema" and target in FREE_TARGETS:
        raise CapacityBlocked("Free quota: schema changes are blocked for V2/V3")
    if MODE in {"copy", "schema"}:
        check_target_write(target, DST_DSN)
    c = dst(); cur = c.cursor(); cur.execute("select current_database(), pg_size_pretty(pg_database_size(current_database()))")
    print("v2 reachable:", cur.fetchone()); c.commit()
    if MODE == "rest":
        u = os.environ.get("V2_REST_URL", "").rstrip("/"); k = os.environ.get("V2_REST_KEY", "")
        print("v2 rest url ok:", u.startswith("https://") and u.endswith(".supabase.co"), "key present:", bool(k))
        for t in ("player_game_log", "player_match_stats", "odds_history"):
            try:
                r = requests.get(f"{u}/rest/v1/{t}?select=*&limit=1", headers={"apikey": k, "Authorization": f"Bearer {k}", "Prefer": "count=exact", "Range": "0-0"}, timeout=30)
                print("rest", t, r.status_code, r.headers.get("content-range"), r.text[:120] if not r.ok else "")
            except Exception as e:
                print("rest", t, type(e).__name__)
        return
    if MODE == "size":
        cur.execute("select pg_size_pretty(pg_database_size(current_database())), pg_database_size(current_database())/1024/1024")
        print("v2 db size:", cur.fetchone())
        cur.execute("select relname, pg_size_pretty(pg_total_relation_size(c.oid)) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='r' order by pg_total_relation_size(c.oid) desc")
        print("tables:", cur.fetchall()); return
    if MODE == "check":
        for t in TABLES: print("source rows", t, src_count(t))
        return
    if MODE == "schema":
        for t in TABLES:
            for stmt in DDL[t].split(";"):
                if stmt.strip(): cur.execute(stmt)
            cur.execute(f"alter table {t} enable row level security")
            cur.execute(f"grant select, insert on {t} to service_role")
            cur.execute(f"revoke all on {t} from anon, authenticated")
            print("schema ok", t)
        extra = []
        if "player_match_stats" in TABLES:
            extra += [
                "create unique index if not exists pms_data_hash_key on player_match_stats (data_hash)",
                "create index if not exists pms_league_date on player_match_stats (league, match_date)",
            ]
        for stmt in extra:
            cur.execute(stmt)
        print("extras ok (" + str(len(extra)) + " statements)")
        c.commit(); return
    from psycopg2.extras import execute_values, Json
    JSONB_COLS = {"netrattler_data_lake_raw": {"payload"}, "ml_tips": {"features"}, "netrattler_learning_events": {"payload"}}
    for t in TABLES:
        cols = COLS[t].split(",")
        jcols = JSONB_COLS.get(t, set())
        if MODE == "missing":
            # read-only: how many source rows are NOT present in the target (by unique data_hash)?
            miss, seen, off2 = 0, 0, 0
            while True:
                r = requests.get(f"{SRC_URL}/rest/v1/{t}?select=data_hash&order=data_hash&limit={PAGE}&offset={off2}", headers=H(), timeout=120)
                r.raise_for_status(); rows = [x["data_hash"] for x in r.json() if x.get("data_hash")]
                if not r.json(): break
                cur.execute(f"select data_hash from {t} where data_hash = any(%s)", (rows,))
                have = {x[0] for x in cur.fetchall()}
                miss += len([h for h in rows if h not in have]); seen += len(rows); off2 += PAGE
            print("missing", t, "checked", seen, "missing_in_target", miss); continue
        if MODE == "verify":
            cur.execute(f"select count(*) from {t}"); print("verify", t, "src", src_count(t), "v2", cur.fetchone()[0]); continue
        off, total = int(os.environ.get("START_OFFSET") or "0"), 0
        t0 = time.time()
        while time.time() - t0 < float(os.environ.get("MAX_SECONDS", "1500")):
            r = requests.get(f"{SRC_URL}/rest/v1/{t}?select={COLS[t]}&order={ORDER[t]}&limit={PAGE}&offset={off}", headers=H(), timeout=120)
            if r.status_code == 429: time.sleep(5); continue
            r.raise_for_status(); rows = r.json()
            if not rows: print("done", t, "offset", off); break
            guarded_page(cur, rows, max_archive_bytes())
            check_target_write(target, DST_DSN, rows)
            execute_values(cur, f"insert into {t} ({','.join(cols)}) values %s on conflict do nothing",
                           [tuple(Json(x.get(k)) if k in jcols and x.get(k) is not None else x.get(k) for k in cols) for x in rows])
            c.commit(); off += len(rows); total += len(rows)
        print("copied", t, total, "next_offset", off)

if __name__ == "__main__":
    import io, contextlib
    buf = io.StringIO()
    status = "ok"
    try:
        with contextlib.redirect_stdout(buf):
            main()
    except SystemExit as e:
        status = f"exit {e.code}"
    except Exception as e:
        msg = str(e).replace(DST_DSN, "<dsn>") if DST_DSN else str(e)
        status = f"{type(e).__name__}: {msg[:160]}"
    out = buf.getvalue()
    print(out)
    print("status:", status)
    if status != "ok":
        sys.exit(1)
