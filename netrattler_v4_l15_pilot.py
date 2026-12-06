"""Read-only NETRATTLER V4 history pilot; requires an independent appearance manifest.

This tool does not discover appearances or certify the manifest. Use a first-party
finished lineup/game log with positive minutes to build the manifest. Do not use
a history table as its own completeness denominator. No merge, insert or cutover.
"""
import argparse
from datetime import date
import json
import os
import re
from urllib.parse import urlsplit

import requests

TABLE = "netrattler_player_history_staging"
SOURCE = "fpl_core_insights"
METRICS = ("tackles", "fouls_committed", "fouls_drawn", "sot")
COLS = "source,source_revision,source_url,fixture_evidence_url,source_fixture,event_id,player_id,player_name,team,opponent,played_on,minutes," + ",".join(METRICS)
NUM = re.compile(r"[1-9][0-9]{0,18}")
HOST = re.compile(r"[a-z0-9]+\.supabase\.co")
REV = re.compile(r"[0-9a-f]{40}")


def _https_url(value, allowed):
    if not isinstance(value, str):
        return None
    target = urlsplit(value)
    return target if (target.scheme == "https" and target.netloc in allowed and target.path.startswith("/")) else None


def _source_proof(row):
    revision = row.get("source_revision")
    url = _https_url(row.get("source_url"), {"github.com"})
    return bool(isinstance(revision, str) and REV.fullmatch(revision) and url
                and url.path.startswith(f"/olbauday/FPL-Core-Insights/blob/{revision}/")
                and url.path.endswith("/playermatchstats.csv")
                and _https_url(row.get("fixture_evidence_url"), {"premierleague.com", "www.premierleague.com"})
                and isinstance(row.get("source_fixture"), str) and row["source_fixture"].strip())


def validate_manifest(manifest):
    player = manifest["player_id"]
    team = manifest["team"]
    cutoff = date.fromisoformat(manifest["cutoff_date"])
    if type(player) is not int or not NUM.fullmatch(str(player)) or not isinstance(team, str) or not team.strip():
        raise ValueError("invalid exact identity")
    if cutoff > date.today():
        raise ValueError("future cutoff")
    items = manifest["appearances"]
    if not isinstance(items, list) or not 1 <= len(items) <= 15:
        raise ValueError("provide up to 15 latest verified appearances")
    dates = []
    for item in items:
        event = item["event_id"]
        played = date.fromisoformat(item["played_on"])
        if (not isinstance(event, str) or not NUM.fullmatch(event) or played >= cutoff
                or not _https_url(item.get("appearance_evidence_url"), {"premierleague.com", "www.premierleague.com"})):
            raise ValueError("invalid independent pre-cutoff fixture evidence")
        dates.append(played)
    if (len({item["event_id"] for item in items}) != len(items) or len(set(dates)) != len(items)
            or dates != sorted(dates, reverse=True)):
        raise ValueError("appearances must be unique and in latest-first date order")
    return player, team, items


def fetch_rows(base, key, player, items, get=None):
    get = get or requests.get
    if not key or not isinstance(base, str):
        raise ValueError("missing read-only V4 credentials")
    address = urlsplit(base.rstrip("/"))
    if (address.scheme != "https" or not HOST.fullmatch(address.netloc)
            or address.path or address.query or address.fragment):
        raise ValueError("invalid dedicated V4 Supabase URL")
    ids = ",".join(item["event_id"] for item in items)
    response = get(f"{address.scheme}://{address.netloc}/rest/v1/{TABLE}", timeout=(4, 12),
                   allow_redirects=False, headers={"apikey": key, "Authorization": f"Bearer {key}"},
                   params={"select": COLS, "source": f"eq.{SOURCE}", "player_id": f"eq.{player}",
                           "event_id": f"in.({ids})", "limit": "16"})
    if response.status_code != 200:
        raise ValueError("V4 read rejected")
    rows = response.json()
    if not isinstance(rows, list) or len(rows) > 15:
        raise ValueError("ambiguous or unbounded V4 response")
    return rows


def coverage(player, team, items, rows):
    grouped = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("event_id") not in {item["event_id"] for item in items}:
            raise ValueError("V4 returned an unexpected row")
        grouped.setdefault(row["event_id"], []).append(row)
    windows = {}
    for n in (5, 10, 15):
        expected = items[:n]
        records = []
        for item in expected:
            candidates = grouped.get(item["event_id"], [])
            row = candidates[0] if len(candidates) == 1 else {}
            if (row.get("source") != SOURCE or type(row.get("player_id")) is not int or row["player_id"] != player
                    or row.get("team") != team or row.get("played_on") != item["played_on"]
                    or type(row.get("minutes")) is not int or row["minutes"] <= 0 or not _source_proof(row)):
                row = {}
            records.append(row)
        windows[str(n)] = {"manifest_appearances": len(expected),
                           "eligible_rows": sum(bool(row) for row in records),
                           "observed": {metric: sum(type(row.get(metric)) is int and row[metric] >= 0
                                                    for row in records) for metric in METRICS}}
        result = windows[str(n)]
        result["covered"] = {metric: count == n for metric, count in result["observed"].items()}
    return windows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    options = parser.parse_args()
    try:
        with open(options.manifest, encoding="utf-8") as file:
            manifest = json.load(file)
        player, team, items = validate_manifest(manifest)
        rows = fetch_rows(os.environ.get("NETRATTLER_V4_URL"), os.environ.get("NETRATTLER_V4_READ_KEY"), player, items)
        windows = coverage(player, team, items, rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, requests.RequestException):
        print(json.dumps({"status": "input_or_read_failed"}))
        return 2
    print(json.dumps({"status": "manifest_coverage_only", "windows": windows}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
