"""Fill only NULL player-game sides backed by an exact native APIF fixture."""
import os
import re
import time
from collections import defaultdict
from datetime import date, datetime, timezone

import requests
from netrattler_apif_history import HistoryQuotaPaused
from netrattler_apif_result_transport import ResultTransport

BASE = "https://v3.football.api-sports.io"
SINCE = os.getenv("SINCE", "2026-10-01")
DRY = os.getenv("DRY_RUN", "true") == "true"
MAX_CALLS = int(os.getenv("MAX_CALLS", "300"))


def _native_id(value):
    return type(value) is int and value > 0


def _name(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def native_target(row, today):
    """A legacy date:name event is never a native fixture identifier."""
    if not isinstance(row, dict) or row.get("source") != "apif":
        return None
    event = row.get("event_id")
    if not isinstance(event, str) or not re.fullmatch(r"apif:[1-9][0-9]{0,12}", event):
        return None
    pid = row.get("player_id")
    if not isinstance(pid, str) or not re.fullmatch(r"[1-9][0-9]{0,12}", pid):
        return None
    if not all(_name(row.get(k)) for k in ("player_key","team","league")):
        return None
    try:
        day = date.fromisoformat(row["match_date"])
        if day.isoformat() != row["match_date"] or day >= today:
            return None
    except (KeyError, ValueError, TypeError):
        return None
    if not {"home_team","away_team"} <= row.keys():
        return None
    sides = (row["home_team"],row["away_team"])
    if None not in sides or any(v is not None and not _name(v) for v in sides):
        return None
    return int(event[5:])


def fixture_inventory(response, day):
    """Only a complete, exact provider date envelope can establish identity."""
    if response.status_code != 200:
        raise ValueError("provider HTTP not 200")
    body = response.json()
    if (not isinstance(body,dict) or body.get("get") != "fixtures"
            or body.get("parameters") != {"date":day}
            or body.get("errors") not in ([],{})):
        raise ValueError("invalid fixture response")
    rows, paging = body.get("response"), body.get("paging")
    if (not isinstance(rows,list) or type(body.get("results")) is not int
            or body["results"] != len(rows) or not isinstance(paging,dict)
            or any(type(paging.get(k)) is not int or paging[k] != 1 for k in ("current","total"))):
        raise ValueError("incomplete fixture response")
    inventory, conflicts = {}, set()
    for row in rows:
        # A malformed native ID means the fixture set cannot be proven complete.
        f = row.get("fixture") if isinstance(row,dict) else None
        fid = f.get("id") if isinstance(f,dict) else None
        if not _native_id(fid):
            raise ValueError("invalid native fixture ID")
        if fid in inventory:
            # Even identical repeated native rows are an ambiguous inventory.
            conflicts.add(fid)
        else:
            inventory[fid] = row
    return inventory, conflicts


def measured_sides(row, fx):
    """Exact FT native fixture, same date, competition and existing side."""
    try:
        f, league, teams = fx["fixture"],fx["league"],fx["teams"]
        home, away = teams["home"],teams["away"]
        if (f["status"]["short"] != "FT" or f["id"] != int(row["event_id"][5:])
                or not all(_native_id(v) for v in (f["id"],league["id"],home["id"],away["id"]))
                or home["id"] == away["id"]):
            return {}
        kickoff = datetime.fromisoformat(f["date"].replace("Z","+00:00"))
        if kickoff.tzinfo is None or kickoff.astimezone(timezone.utc).date().isoformat() != row["match_date"]:
            return {}
        hn, an, ln = home["name"],away["name"],league["name"]
        if not all(_name(v) for v in (hn,an,ln)) or hn == an:
            return {}
        country = league.get("country")
        exact = {ln}
        if _name(country):
            exact.add(country+" - "+ln)
        if row["league"] not in exact or row["team"] not in (hn,an):
            return {}
        values = {"home_team":hn,"away_team":an}
        if any(row[k] is not None and row[k] != v for k,v in values.items()):
            return {}
        return {k:v for k,v in values.items() if row[k] is None}
    except (KeyError,ValueError,TypeError,AttributeError):
        return {}


def main():
    sb = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_KEY"]
    h = {"apikey":key,"Authorization":"Bearer "+key}
    today = datetime.now(timezone.utc).date()
    pairs, observed, duplicates = defaultdict(list), {}, set()
    off = skipped = 0
    while True:
        r = requests.get(f"{sb}/rest/v1/player_game_log",headers=h,timeout=60,params={
            "select":"player_key,event_id,source,player_id,match_date,team,league,home_team,away_team",
            "match_date":f"gte.{SINCE}","or":"(home_team.is.null,away_team.is.null)",
            "team":"not.is.null","order":"match_date.asc,player_key.asc,event_id.asc","limit":1000,"offset":off})
        r.raise_for_status()
        rows = r.json()
        if not isinstance(rows,list) or not all(isinstance(x,dict) for x in rows):
            raise ValueError("invalid player rows")
        if not rows:
            break
        off += len(rows)
        for row in rows:
            fid = native_target(row,today)
            if fid is None:
                skipped += 1
                continue
            pk = (row["player_key"],row["event_id"])
            if pk in observed:
                duplicates.add(pk)
            else:
                observed[pk] = row
    target_days = defaultdict(set)
    for row in observed.values():
        target_days[row["event_id"]].add(row["match_date"])
    for pk,row in observed.items():
        if pk not in duplicates and len(target_days[row["event_id"]]) == 1:
            pairs[row["match_date"]].append(row)
    print(f"Native eligible: {sum(map(len,pairs.values()))} | non-native/invalid: {skipped} | duplicates: {len(duplicates)}")
    if not pairs:
        print(f"API-Calls 0 | verified candidate rows 0 | dry_run={DRY}")
        return
    days = sorted(pairs)[:max(0,MAX_CALLS)]
    # Preserve the original whole inventory cohort. A status request plus
    # every selected date must fit; shrinking the cohort could hide conflicts.
    minimum_calls = len(days) + 1 if days else 0
    if not days or minimum_calls > MAX_CALLS:
        print(f"API quota preflight: selected_days={len(days)} minimum_calls={minimum_calls} cap={MAX_CALLS}; no patch | API-Calls 0")
        return
    ak = next(k.strip() for k in os.environ["API_FOOTBALL_KEYS"].replace("\n",",").split(",") if k.strip())
    transport = ResultTransport(ak, MAX_CALLS, timeout=40)
    calls = candidates = nomatch = 0
    inventory, conflicts = {}, set()
    # Inventory every selected day before any PATCH, so a later conflicting
    # native copy can never invalidate a row that was already changed.
    for day in days:
        try:
            r = transport.fetch_response("/fixtures", {"date":day})
        except HistoryQuotaPaused:
            print(f"API quota pause: {transport.guard.stopped}; no patch")
            return
        finally:
            calls = transport.calls
        if not r.ok:
            print(f"API pause HTTP {r.status_code}; no patch")
            return
        try:
            day_inventory, day_conflicts = fixture_inventory(r,day)
        except (ValueError,TypeError,AttributeError):
            print("Unverified fixture envelope; no patch")
            return
        conflicts.update(day_conflicts)
        for fid,fx in day_inventory.items():
            if fid in inventory:
                conflicts.add(fid)
            else:
                inventory[fid] = fx
        time.sleep(.2)
    for fid in conflicts:
        inventory.pop(fid,None)
    for day in days:
        for row in pairs[day]:
            values = measured_sides(row,inventory.get(int(row["event_id"][5:]),{}))
            if not values:
                nomatch += 1
                continue
            if not DRY:
                filters = {k:"eq."+row[k] for k in
                           ("player_key","event_id","source","player_id","match_date","team","league")}
                for side in ("home_team","away_team"):
                    filters[side] = "is.null" if row[side] is None else "eq."+row[side]
                w = requests.patch(f"{sb}/rest/v1/player_game_log",
                    headers={**h,"Content-Type":"application/json","Prefer":"return=minimal"},
                    params=filters,json=values,timeout=60)
                w.raise_for_status()
            candidates += 1
    # return=minimal confirms transport, not number of affected rows.
    print(f"API-Calls {calls} | verified candidate rows {candidates} | no proof {nomatch} | dry_run={DRY}")


if __name__ == "__main__":
    main()

