"""Explicit, guarded APIF shots repair for existing native fixture IDs only.

Default is a count-only plan. No schedule, new rows, inference, or old-tip
settlement. Target only apif_player_match; canonical sync is separate.
"""
import argparse
import datetime as dt
import os
import re
import time
import requests

from netrattler_apif_history import Importer, HistoryQuotaPaused
from netrattler_apifootball_players import (
    _daily_identity, _shot_identity, verified_daily_player_rows, SHOT_REPAIR_FIELDS,
)
from netrattler_quota_retry import without_retries

MAX_FIXTURES = 4
MAX_ROWS_PER_FIXTURE = 200
FIELDS = SHOT_REPAIR_FIELDS + ",player_name"


def fixture_ids(raw):
    parts = raw.split(",")
    if not 1 <= len(parts) <= MAX_FIXTURES or any(
        re.fullmatch(r"[1-9][0-9]{0,18}", p.strip()) is None for p in parts
    ):
        raise ValueError("explicit positive native fixture IDs required (1–4)")
    ids = tuple(int(p.strip()) for p in parts)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate requested fixture ID")
    return ids


def identity(row):
    key = _shot_identity(row)
    name = row.get("player_name") if isinstance(row, dict) else None
    if key is None or not isinstance(name, str) or not name.strip():
        return None
    return key + (name,)


def complete_rows(response, fid, today):
    if response.status_code not in (200, 206):
        raise ValueError("target inventory HTTP rejected")
    rows = response.json()
    if not isinstance(rows, list) or len(rows) > MAX_ROWS_PER_FIXTURE:
        raise ValueError("target inventory too large or invalid")
    expected = f"0-{len(rows)-1}/{len(rows)}" if rows else "*/0"
    if response.headers.get("Content-Range") != expected:
        raise ValueError("target inventory count incomplete")
    seen = set()
    lo, hi = today - dt.timedelta(days=14), today - dt.timedelta(days=1)
    for row in rows:
        k = identity(row)
        if (k is None or k[0] != fid or "shots" not in row or row["shots"] is not None
                or not lo <= dt.date.fromisoformat(k[3]) <= hi
                or k[:2] in seen):
            raise ValueError("target inventory identity invalid")
        seen.add(k[:2])
    if len({identity(r)[2:4] for r in rows}) > 1:
        raise ValueError("target fixture has conflicting league/date")
    return rows


def provider_rows(api, path, params):
    body, status = api.api(path, params, return_envelope=True)
    if status != 200 or not isinstance(body, dict) or body.get("get") != path[1:]:
        raise ValueError("provider envelope invalid")
    rows, echo, paging = body.get("response"), body.get("parameters"), body.get("paging")
    key = "id" if path == "/fixtures" else "fixture"
    if (not isinstance(rows,list) or body.get("errors") not in ([], {})
            or not isinstance(echo,dict) or isinstance(echo.get(key),bool)
            or str(echo.get(key)) != str(params[key])
            or type(body.get("results")) is not int or body["results"] != len(rows)
            or not isinstance(paging,dict) or type(paging.get("current")) is not int
            or type(paging.get("total")) is not int or paging["current"] != 1 or paging["total"] != 1):
        raise ValueError("provider envelope identity/coverage invalid")
    return rows


def measured_plan(api, inventory):
    plan = []
    for fid, targets in inventory.items():
        if not targets:
            continue
        anchor = identity(targets[0])
        fixtures = provider_rows(api, "/fixtures", {"id": fid, "timezone": "UTC"})
        if len(fixtures) != 1:
            continue
        fixture = fixtures[0]
        native = _daily_identity(fixture, anchor[3])
        if native is None or native[:2] != (fid, anchor[2]):
            continue
        blocks = provider_rows(api, "/fixtures/players", {"fixture": fid})
        rows = verified_daily_player_rows(blocks, fixture, anchor[3])
        by_player = {r["player_id"]: r for r in rows}
        for target in targets:
            expected = identity(target)
            row = by_player.get(target["player_id"])
            if identity(row) != expected or type(row.get("shots")) is not int or row["shots"] < expected[6]:
                continue
            plan.append((target, row["shots"]))
    return plan


def run(ids, apply=False, today=None):
    if not isinstance(ids,tuple) or ids != fixture_ids(",".join(map(str,ids))):
        raise ValueError("invalid fixture selection")
    today = today or dt.datetime.now(dt.timezone.utc).date()
    sb = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    url = sb + "/rest/v1/apif_player_match"
    headers = {"apikey":key, "Authorization":"Bearer "+key, "Content-Type":"application/json"}
    inventory = {}
    with without_retries():
        for fid in ids:
            response=requests.get(url,headers={**headers,"Prefer":"count=exact"},params={
                "select":FIELDS,"fixture_id":f"eq.{fid}","shots":"is.null","minutes":"gt.0","shots_on":"gte.0",
                "and":f"(match_date.gte.{today-dt.timedelta(days=14)},match_date.lte.{today-dt.timedelta(days=1)})",
                "order":"player_id.asc","limit":MAX_ROWS_PER_FIXTURE+1,
            },timeout=20)
            inventory[fid]=complete_rows(response,fid,today)
        n=sum(map(len,inventory.values()))
        print(f"targeted APIF inventory fixture_count={len(ids)} unresolved_rows={n}")
        if not apply or not n:
            return 0
        # Reuse the exact history guard/session/response parser. No alternate
        # credentials, no direct provider requests; 1 status plus max 8 fixture reads.
        api=Importer()
        api.max_calls=min(api.max_calls,1+2*len(ids))
        try:
            # All provider reads/guard checks must finish before first write.
            # A counter contradiction yields no PATCH, even after earlier reads.
            plan=measured_plan(api,inventory)
        finally:
            api._close_api_session()
        updated=0
        for target,value in plan:
            filters={k:f"eq.{target[k]}" for k in (
                "fixture_id","player_id","league_id","match_date","team","player_name","minutes","shots_on")}
            filters.update({"shots":"is.null","select":FIELDS})
            result=requests.patch(url,headers={**headers,"Prefer":"return=representation"},
                params=filters,json={"shots":value},timeout=20)
            if result.status_code != 200:
                raise ValueError("target patch rejected; no retry")
            rows=result.json()
            if rows==[]:
                continue
            if (not isinstance(rows,list) or len(rows)!=1 or identity(rows[0])!=identity(target)
                    or type(rows[0].get("shots")) is not int or rows[0]["shots"]!=value):
                raise ValueError("target patch confirmation ambiguous; no retry")
            updated+=1
        print(f"targeted APIF daily_table_updates={updated} measured_candidates={len(plan)} unresolved_rows={n-updated}; canonical unchanged")
        return updated


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--fixture-ids",required=True)
    p.add_argument("--apply",action="store_true",help="explicitly perform exact guarded NULL-only repair")
    a=p.parse_args()
    try:
        run(fixture_ids(a.fixture_ids),a.apply)
    except HistoryQuotaPaused as e:
        print("PAUSED: exact APIF history quota guard:",e)
        raise SystemExit(1) from None
    except Exception as e:
        print("Targeted repair stopped:",type(e).__name__)
        raise SystemExit(1) from None

if __name__=="__main__":
    main()
