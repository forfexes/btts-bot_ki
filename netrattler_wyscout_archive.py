"""Offline reader for the 2019 Wyscout public research dataset only.

Data citation: Pappalardo, Luca; Massucco, Emanuele (2019), Soccer match event
dataset, Figshare collection v5, https://doi.org/10.6084/m9.figshare.c.4415000.v5
CC BY 4.0: https://creativecommons.org/licenses/by/4.0/
Companion paper: Pappalardo et al., Scientific Data 6, 236 (2019),
https://doi.org/10.1038/s41597-019-0247-7
Transformation: select and validate source-native fields; no extrapolation.

Only local, already-authorized JSON input. Never imported by the live
harvester; no network, database, prediction or settlement client.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path

SOURCE = "wyscout_public_2019_v5"
PROVENANCE = {
    "source": SOURCE,
    "dataset": "https://doi.org/10.6084/m9.figshare.c.4415000.v5",
    "paper": "https://doi.org/10.1038/s41597-019-0247-7",
    "license": "https://creativecommons.org/licenses/by/4.0/",
    "authors": "Luca Pappalardo; Emanuele Massucco",
    "transformation": "Validated native match fields and observed event counts",
    "archive_only": True,
    "eligible_live": False,
    "eligible_l15": False,
}

def _nat(value, field, positive=False):
    if type(value) is not int or value < int(positive):
        raise ValueError(f"invalid {field}")
    return value

def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"invalid {field}")
    return value

def _list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"invalid {field}")
    return value

def _match(row):
    row = _object(row, "match")
    mid = _nat(row.get("wyId"), "wyId", True)
    competition = _nat(row.get("competitionId"), "competitionId", True)
    season = _nat(row.get("seasonId"), "seasonId", True)
    try:
        kickoff = datetime.strptime(row["dateutc"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid dateutc") from exc
    # Restrict to the historical release's documented era; not a live feed.
    if not (datetime(2016, 1, 1, tzinfo=timezone.utc) <= kickoff < datetime(2019, 1, 1, tzinfo=timezone.utc)):
        raise ValueError("outside archive era")
    if row.get("status") != "Played":
        raise ValueError("match not officially finished")
    if row.get("duration") != "Regular":
        raise ValueError("only regular-time finished matches supported")
    teams = _object(row.get("teamsData"), "teamsData")
    if len(teams) != 2:
        raise ValueError("expected exactly two teams")
    sides = {}
    for key, raw in teams.items():
        team = _object(raw, "team")
        tid = _nat(team.get("teamId"), "teamId", True)
        side = team.get("side")
        if key != str(tid) or side not in ("home", "away") or side in sides:
            raise ValueError("team identity/side conflict")
        ft = _nat(team.get("score"), "score")
        ht = _nat(team.get("scoreHT"), "scoreHT")
        if ht > ft:
            raise ValueError("HT exceeds FT")
        sides[side] = (tid, ht, ft)
    home, away = sides["home"], sides["away"]
    if home[0] == away[0]:
        raise ValueError("same team both sides")
    winner = _nat(row.get("winner"), "winner")
    expected = home[0] if home[2] > away[2] else away[0] if away[2] > home[2] else 0
    if winner != expected:
        raise ValueError("winner conflicts with score")
    return {
        "native_match_id": mid, "native_competition_id": competition,
        "native_season_id": season, "kickoff_utc": kickoff.isoformat(),
        "native_home_team_id": home[0], "native_away_team_id": away[0],
        "home_ht": home[1], "away_ht": away[1], "home_ft": home[2], "away_ft": away[2],
        **PROVENANCE,
    }

def audit(matches, events):
    """Return archive records and counts of observed event types, not totals.

    Event lists can be truncated; no unobserved event type or player is zero
    filled. No SOT, minutes, fouls-drawn or tackles are inferred from tags.
    Only events tied to exact native match and team IDs are accepted; extra
    time and unsupported matches remain out of this regular-time reader.
    """
    archive = {}
    for raw in _list(matches, "matches"):
        match = _match(raw)
        mid = match["native_match_id"]
        if mid in archive:
            raise ValueError("duplicate native match")
        archive[mid] = match
    event_ids = set()
    counts = {}
    player_teams = {}
    for raw in _list(events, "events"):
        event = _object(raw, "event")
        eid = _nat(event.get("id"), "event id", True)
        mid = _nat(event.get("matchId"), "matchId", True)
        tid = _nat(event.get("teamId"), "teamId", True)
        pid = _nat(event.get("playerId"), "playerId")
        kind = _nat(event.get("eventId"), "eventId", True)
        sec = event.get("eventSec")
        if type(sec) not in (int, float) or not math.isfinite(sec) or sec < 0:
            raise ValueError("invalid eventSec")
        if eid in event_ids:
            raise ValueError("duplicate native event")
        event_ids.add(eid)
        match = archive.get(mid)
        if match is None or tid not in (match["native_home_team_id"], match["native_away_team_id"]):
            raise ValueError("unknown match or team")
        if event.get("matchPeriod") not in ("1H", "2H"):
            raise ValueError("non-regular event")
        if not pid:
            continue  # Wyscout may have unassigned events; never invent player IDs.
        identity = (mid, pid)
        if identity in player_teams and player_teams[identity] != tid:
            raise ValueError("player team conflict")
        player_teams[identity] = tid
        key = (mid, tid, pid, kind)
        counts[key] = counts.get(key, 0) + 1
    return {
        "provenance": dict(PROVENANCE),
        "matches": list(archive.values()),
        "observed_player_event_counts": [
            {"native_match_id": mid, "native_team_id": tid, "native_player_id": pid,
             "native_event_type_id": kind, "observed_count": count, **PROVENANCE}
            for (mid, tid, pid, kind), count in sorted(counts.items())
        ],
        "input_completeness_verified": False,
    }

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matches", required=True, type=Path)
    parser.add_argument("--events", required=True, type=Path)
    args = parser.parse_args(argv)
    match_bytes, event_bytes = args.matches.read_bytes(), args.events.read_bytes()
    result = audit(json.loads(match_bytes), json.loads(event_bytes))
    result["input_sha256"] = {
        "matches": hashlib.sha256(match_bytes).hexdigest(),
        "events": hashlib.sha256(event_bytes).hexdigest(),
    }
    print(json.dumps(result, ensure_ascii=False))

if __name__ == "__main__":
    main()
