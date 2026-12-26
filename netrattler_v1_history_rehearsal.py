"""Offline-only NETRATTLER V1 historical reconciliation rehearsal.

Input is a LOCAL JSON document, never a service URL or credentials. Scope is
the authorized 2026-10-13..19 interval; fixture identities must come from an
independently verified manifest (not extracted from the same envelopes).
The caller must verify that provenance before supplying it. This module does
not access the API, databases, or Telegram, and does not implement writes.
Output is a proposed NULL-only cell plan, not SQL or evidence of import.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
from pathlib import Path

START = date(2026, 10, 13)
END = date(2026, 10, 19)
MAX_FIXTURES = 200
MAX_TARGETS = 2362
FIELDS = {
    "passes": ("passes", "total"),
    "shots": ("shots", "total"),
    "sot": ("shots", "on"),
    "fouls_committed": ("fouls", "committed"),
    "fouls_won": ("fouls", "drawn"),
    "tackles": ("tackles", "total"),
    "yellow_cards": ("cards", "yellow"),
    "red_cards": ("cards", "red"),
}
PATCH_FIELDS = {"passes", "shots", "sot"}
ID_FIELDS = ("fixture_id", "league_id", "season", "home_id", "away_id")
FINAL = {"FT", "AET", "PEN"}


class Rejected(ValueError):
    pass


def require(test, reason):
    if not test:
        raise Rejected(reason)


def integer(v, minimum=0):
    return type(v) is int and v >= minimum


def get(obj, *keys):
    for key in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def eligible_fixture(f):
    require(isinstance(f, dict), "fixture_shape")
    require(all(integer(f.get(k), 1) for k in ID_FIELDS), "native_fixture_identity")
    require(f["home_id"] != f["away_id"], "same_team")
    require(type(f.get("date")) is str, "date_shape")
    try:
        day = date.fromisoformat(f["date"])
    except ValueError:
        raise Rejected("date_shape")
    require(day.isoformat() == f["date"] and START <= day <= END, "outside_week")
    require(f.get("source") == "apifootball", "fixture_source")
    require(f.get("status") in FINAL, "manifest_not_final")


def manifest_key(row):
    require(isinstance(row, dict), "target_shape")
    require(isinstance(row.get("target_key"), str) and bool(row["target_key"].strip()),
            "target_key_missing")
    require(row.get("source") == "apif", "target_source")
    require(all(integer(row.get(k), 1) for k in (*ID_FIELDS, "player_id", "team_id")),
            "target_native_identity")
    require(integer(row.get("minutes"), 1), "target_not_played")
    require(isinstance(row.get("existing"), dict), "existing_shape")
    require(set(row["existing"]) == set(FIELDS), "existing_fields")
    require(all(v is None or integer(v) for v in row["existing"].values()),
            "existing_stat_shape")
    require(isinstance(row.get("measured"), list)
            and all(type(x) is str and x in FIELDS for x in row["measured"])
            and len(set(row["measured"])) == len(row["measured"]), "measured_shape")
    require(all(row["existing"][k] is not None for k in row["measured"]),
            "measured_null")
    require(len(row["measured"]) >= 2, "insufficient_existing_evidence")
    return (row["fixture_id"], row["player_id"])


def envelope(e, expected_route, expected_parameter, fixture_id):
    require(isinstance(e, dict), "envelope_missing")
    require(e.get("get") == expected_route, "wrong_route")
    require(e.get("errors") in ([], {}), "provider_error")
    params = e.get("parameters")
    require(isinstance(params, dict) and set(params) == {expected_parameter},
            "parameter_mismatch")
    value = params[expected_parameter]
    require((type(value) is str and value == str(fixture_id))
            or (integer(value, 1) and value == fixture_id), "parameter_mismatch")
    require(e.get("paging") == {"current": 1, "total": 1}
            and all(type(v) is int for v in e["paging"].values()), "paging_unverified")
    rows = e.get("response")
    require(isinstance(rows, list) and integer(e.get("results"))
            and len(rows) == e["results"], "result_count")
    return rows


def utc_datetime(raw, reason):
    require(type(raw) is str, reason)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise Rejected(reason)
    require(dt.tzinfo is not None and dt.utcoffset() == timezone.utc.utcoffset(dt), reason)
    return dt


def receipt_metadata(e, kickoff):
    meta = e.get("receipt")
    require(isinstance(meta, dict) and meta.get("source") == "apifootball",
            "receipt_source")
    require(type(meta.get("http_status")) is int and meta["http_status"] == 200,
            "receipt_http_status")
    observed = utc_datetime(meta.get("observed_at_utc"), "receipt_observation_time")
    require(observed > kickoff, "receipt_before_kickoff")


def check_fixture(f, e):
    rows = envelope(e, "fixtures", "id", f["fixture_id"])
    require(len(rows) == 1, "fixture_response_not_unique")
    row = rows[0]
    observed = {
        "fixture_id": get(row, "fixture", "id"),
        "league_id": get(row, "league", "id"),
        "season": get(row, "league", "season"),
        "home_id": get(row, "teams", "home", "id"),
        "away_id": get(row, "teams", "away", "id"),
    }
    require(all(integer(observed[k], 1) and observed[k] == f[k] for k in ID_FIELDS),
            "fixture_identity_mismatch")
    require(get(row, "fixture", "status", "short") == f["status"], "final_status_mismatch")
    require(get(row, "fixture", "timezone") == "UTC", "fixture_timezone")
    dt = utc_datetime(get(row, "fixture", "date"), "fixture_date_parse")
    require(dt.date().isoformat() == f["date"], "fixture_date_mismatch")
    receipt_metadata(e, dt)
    return dt


def player_rows(f, e, kickoff):
    blocks = envelope(e, "fixtures/players", "fixture", f["fixture_id"])
    receipt_metadata(e, kickoff)
    require(len(blocks) == 2, "team_blocks_not_two")
    seen = set()
    observed = {}
    for block in blocks:
        team = get(block, "team", "id")
        require(integer(team, 1) and team in (f["home_id"], f["away_id"])
                and team not in seen, "ambiguous_team_block")
        seen.add(team)
        rows = get(block, "players")
        require(isinstance(rows, list) and bool(rows), "empty_player_block")
        for row in rows:
            pid = get(row, "player", "id")
            require(integer(pid, 1) and pid not in observed, "ambiguous_player")
            stats = get(row, "statistics")
            require(isinstance(stats, list) and len(stats) == 1
                    and isinstance(stats[0], dict), "ambiguous_stat_block")
            observed[pid] = (team, stats[0])
    return observed


def reconcile(data):
    """Return a bounded plan. Any structural conflict rejects affected fixture.
    No live calls are made; two anticipated provider calls per eligible fixture.
    """
    require(isinstance(data, dict), "document_shape")
    require(data.get("project") == "NETRATTLER_V1", "wrong_project")
    require(data.get("week") == [START.isoformat(), END.isoformat()], "wrong_week")
    fixtures = data.get("fixtures")
    targets = data.get("targets")
    receipts = data.get("receipts")
    require(isinstance(fixtures, list) and 0 < len(fixtures) <= MAX_FIXTURES,
            "fixture_cap")
    require(isinstance(targets, list) and 0 < len(targets) <= MAX_TARGETS,
            "target_cap")
    require(isinstance(receipts, dict), "receipts_shape")
    fm = {}
    for f in fixtures:
        eligible_fixture(f)
        require(f["fixture_id"] not in fm, "duplicate_fixture_manifest")
        fm[f["fixture_id"]] = f
    keys = Counter()
    opaque = Counter()
    for row in targets:
        key = manifest_key(row)
        require(key[0] in fm, "unknown_manifest_fixture")
        keys[key] += 1
        opaque[row["target_key"]] += 1
    require(all(n == 1 for n in keys.values()) and all(n == 1 for n in opaque.values()),
            "ambiguous_target_manifest")
    eligible = []
    for row in targets:
        f = fm[row["fixture_id"]]
        require(all(row[k] == f[k] for k in ID_FIELDS) and row.get("date") == f["date"]
                and row["team_id"] in (f["home_id"], f["away_id"]),
                "target_fixture_identity_mismatch")
        if any(row["existing"][field] is None for field in PATCH_FIELDS):
            eligible.append(row)
    used = {row["fixture_id"] for row in eligible}
    require(set(receipts) <= {str(fid) for fid in used}, "unexpected_receipts")
    rejected = Counter()
    proven = {}
    for fid in sorted(used):
        try:
            r = receipts.get(str(fid))
            require(isinstance(r, dict), "receipt_missing")
            kickoff = check_fixture(fm[fid], r.get("fixture"))
            proven[fid] = player_rows(fm[fid], r.get("players"), kickoff)
        except Rejected as e:
            rejected[str(e)] += 1
    changes = []
    tiers = Counter()
    # Fail closed, per row; even non-measured existing overlaps cannot conflict.
    for row in eligible:
        fid, pid = row["fixture_id"], row["player_id"]
        if fid not in proven:
            continue
        try:
            observed = proven[fid].get(pid)
            require(observed is not None, "player_not_found")
            team, stats = observed
            require(team == row["team_id"], "player_team_mismatch")
            minutes = get(stats, "games", "minutes")
            require(integer(minutes, 1) and minutes == row["minutes"], "minutes_mismatch")
            raw = {key: get(stats, *path) for key, path in FIELDS.items()}
            require(all(value is None or integer(value) for value in raw.values()),
                    "unmeasured_stat_type")
            require(all(raw[k] is None or row["existing"][k] is None
                        or raw[k] == row["existing"][k] for k in FIELDS),
                    "existing_stat_conflict")
            evidence = [k for k in row["measured"] if raw[k] == row["existing"][k]]
            require(len(evidence) >= 2, "insufficient_matching_stats")
            effective = {k: row["existing"][k] if row["existing"][k] is not None
                         else raw[k] for k in ("shots", "sot")}
            require(effective["shots"] is None or effective["sot"] is None
                    or effective["sot"] <= effective["shots"], "effective_shot_conflict")
            for field in sorted(PATCH_FIELDS):
                if row["existing"][field] is None and raw[field] is not None:
                    changes.append({
                        "target_key": row["target_key"], **{k: row[k] for k in ID_FIELDS},
                        "player_id": pid, "team_id": team, "date": row["date"],
                        "field": field, "expected_old": None, "new_value": raw[field],
                        "matching_measured_stats": len(evidence),
                    })
                    tiers["six_plus" if len(evidence) >= 6 else "two_to_five"] += 1
        except Rejected as e:
            rejected[str(e)] += 1
    return {
        "mode": "offline_plan_only", "project": "NETRATTLER_V1",
        "week": [START.isoformat(), END.isoformat()],
        "eligible_fixtures": len(used), "eligible_targets": len(eligible),
        "anticipated_fixture_requests": len(used),
        "anticipated_player_requests": len(used),
        "anticipated_total_requests": 2 * len(used),
        "provider_requests_made": 0, "database_writes": 0,
        "proven_fixture_envelopes": len(proven),
        "rejections": dict(rejected), "evidence_tiers": dict(tiers),
        "proposed_cells": changes,
    }


def unique_json_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate_json_key")
        obj[key] = value
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        plan = reconcile(json.loads(args.manifest.read_text(encoding="utf-8"),
                                    object_pairs_hook=unique_json_object))
    except (Rejected, OSError, ValueError) as exc:
        parser.exit(1, f"rejected: {exc}\n")
    # stdout only, never modify the input or write a database/file.
    print(json.dumps(plan, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
