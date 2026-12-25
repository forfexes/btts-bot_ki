#!/usr/bin/env python3
"""Derive home/away pairing for player_game_log rows (root cause of the role-learning blocker).

Finding (2026-12-07): player_game_log has `team` on every row but home_team/away_team are empty on 100 % of
rows, and player_match_stats is intentionally not written any more (storage). Role learning therefore cannot
tell whether a player's team was home/away or who the opponent was.

This script fills ONLY home_team/away_team, ONLY where they are NULL, from exact (normalized, unique)
matches in match_results. Ambiguous or unmatched rows are skipped and counted. Dry-run is the default;
writing needs --write. No deletes, no other columns, no other tables.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta

import requests

from netrattler_identity_hub import normalize_team_name

PAGE = 1000


def derive(rows, results, *, window_days: int = 1):
    """rows: player_game_log dicts (event_id, team, match_date, home_team, away_team).
    results: match_results dicts (match_date, home_team, away_team).
    Returns (updates, stats); updates = {(event_id, team): (home_team, away_team)}.
    """
    from netrattler_result_source_guard import malformed_worldcup_result
    by_team_day = defaultdict(list)
    for res in results:
        if malformed_worldcup_result(res):
            continue
        d = str(res.get("match_date") or "")[:10]
        h, a = res.get("home_team"), res.get("away_team")
        if not d or not h or not a:
            continue
        for name in (h, a):
            key = normalize_team_name(name)
            if key:
                by_team_day[(key, d)].append((h, a))
    updates, stats = {}, defaultdict(int)
    for row in rows:
        stats["rows"] += 1
        if row.get("home_team") or row.get("away_team"):
            stats["already_set"] += 1
            continue
        team, event = row.get("team"), row.get("event_id")
        key = normalize_team_name(team)
        try:
            day = date.fromisoformat(str(row.get("match_date"))[:10])
        except ValueError:
            stats["bad_date"] += 1
            continue
        if not key or not event:
            stats["no_team_or_event"] += 1
            continue
        hits = set()
        for offset in range(-window_days, window_days + 1):
            hits.update(by_team_day.get((key, (day + timedelta(days=offset)).isoformat()), []))
        if not hits:
            stats["no_match"] += 1
        elif len(hits) > 1:
            stats["ambiguous"] += 1
        else:
            updates[(str(event), str(team))] = next(iter(hits))
            stats["matched"] += 1
    return updates, dict(stats)


def _headers():
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _fetch(table, params):
    url = os.environ["SUPABASE_URL"].rstrip("/") + f"/rest/v1/{table}"
    out, start = [], 0
    while True:
        r = requests.get(url, headers={**_headers(), "Range": f"{start}-{start + PAGE - 1}"}, params=params, timeout=60)
        r.raise_for_status()
        batch = r.json()
        out += batch
        if len(batch) < PAGE:
            return out
        start += PAGE


def apply_updates(updates, *, max_updates: int):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/player_game_log"
    done = 0
    for (event, team), (home, away) in list(updates.items())[:max_updates]:
        r = requests.patch(url, headers={**_headers(), "Content-Type": "application/json", "Prefer": "return=minimal"},
                           params={"event_id": f"eq.{event}", "team": f"eq.{team}", "home_team": "is.null", "away_team": "is.null"},
                           json={"home_team": home, "away_team": away}, timeout=60)
        r.raise_for_status()
        done += 1
    return done


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--since", default=(date.today() - timedelta(days=60)).isoformat())
    p.add_argument("--until", default=date.today().isoformat())
    p.add_argument("--write", action="store_true", help="actually PATCH player_game_log (default: dry run)")
    p.add_argument("--max-updates", type=int, default=100000)
    a = p.parse_args()
    rows = _fetch("player_game_log", {"select": "event_id,team,match_date,home_team,away_team", "home_team": "is.null",
                                      "match_date": f"gte.{a.since}", "and": f"(match_date.lte.{a.until})", "order": "match_date"})
    lo = (date.fromisoformat(a.since) - timedelta(days=1)).isoformat()
    hi = (date.fromisoformat(a.until) + timedelta(days=1)).isoformat()
    results = _fetch("match_results", {"select": "match_date,home_team,away_team,source", "home_score": "not.is.null",
                                       "match_date": f"gte.{lo}", "and": f"(match_date.lte.{hi})"})
    updates, stats = derive(rows, results)
    report = {"since": a.since, "until": a.until, "match_results": len(results), "event_team_updates": len(updates), "stats": stats, "write": a.write}
    if a.write:
        report["patched"] = apply_updates(updates, max_updates=a.max_updates)
    print(json.dumps(report, indent=1, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
