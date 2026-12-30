"""Offline-only FPLCI shot repair diagnostic; no network, writes or signature claims."""
from datetime import datetime, timedelta, timezone
from netrattler_apif_history import (
    APIF_PROOF_FIELDS, PLAYER_STATS, verified_fixture_player_rows,
)
from netrattler_apif_window_planner import _envelope, fixture_identity

CONTEXT = ("match_id", "player_id", "source", "player_name", "team", "opponent",
           "league", "match_date", "minutes", "is_home", "position")
PROOF = APIF_PROOF_FIELDS + ("apif_observation_sha256",)
SHOT_FIELDS = ("shots", "shots_on")
RAW_STAT_FIELDS = {
    "shots": ("shots", "total"), "shots_on": ("shots", "on"),
    "fouls_committed": ("fouls", "committed"), "fouls_drawn": ("fouls", "drawn"),
    "tackles": ("tackles", "total"), "interceptions": ("tackles", "interceptions"),
    "yellow": ("cards", "yellow"), "red": ("cards", "red"),
    "goals": ("goals", "total"), "assists": ("goals", "assists"), "saves": ("goals", "saves"),
}


def _integer(value):
    return type(value) is int and value >= 0


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("explicit timezone-aware datetime required")
    return value.astimezone(timezone.utc)


def plan(fixture_body, fixture_http, players_body, players_http, *,
         expected_identity, observed_at, evaluated_at, inventory, inventory_count,
         proof_columns_absent=False):
    """Validate supplied envelopes and count-verified inventory; return proposed values only.

    expected_identity: trusted supplied (fixture id, league id, season,
      aware kickoff datetime, ordered home id, ordered away id).
    Inventory completeness, observation timestamps, provenance are caller attestations;
    this diagnostic is not a provider signature or authorization to apply.
    """
    obs, now = _utc(observed_at), _utc(evaluated_at)
    if not timedelta(0) <= now - obs <= timedelta(hours=24):
        raise ValueError("observation timestamp outside supplied review window")
    if (not isinstance(expected_identity, tuple) or len(expected_identity) != 6
            or any(not _integer(expected_identity[i]) or expected_identity[i] == 0
                   for i in (0, 1, 2, 4, 5))
            or not isinstance(expected_identity[3], datetime)
            or expected_identity[3].utcoffset() != timedelta(0)
            or expected_identity[4] == expected_identity[5]):
        raise ValueError("invalid expected native fixture identity")
    fid = expected_identity[0]
    fixtures = _envelope(fixture_body, "fixtures", {"id": fid, "timezone": "UTC"}, fixture_http)
    if len(fixtures) != 1:
        raise ValueError("exactly one fixture required")
    fx = fixtures[0]
    exact = fixture_identity(fx)
    if exact != expected_identity or exact[3].date() >= obs.date():
        raise ValueError("fixture identity or completed historical date mismatch")
    raw = _envelope(players_body, "fixtures/players", {"fixture": fid}, players_http)
    reasons, invalid = [], {}
    rows = verified_fixture_player_rows(raw, fx, reasons, invalid)
    if not rows or invalid:
        raise ValueError("incomplete or malformed provider squad")
    if any(r["match_date"] != exact[3].date().isoformat() for r in rows):
        raise ValueError("fixture date not UTC-consistent")
    if type(proof_columns_absent) is not bool:
        raise ValueError("invalid schema attestation")
    if (not isinstance(inventory, list) or not _integer(inventory_count)
            or inventory_count != len(inventory) or inventory_count > 200):
        raise ValueError("inventory count incomplete or excessive")
    old = {}
    for row in inventory:
        if (not isinstance(row, dict) or row.get("match_id") != f"apif:{fid}"
                or row.get("source") != "apif" or not _integer(row.get("player_id"))
                or row["player_id"] == 0 or row["player_id"] in old
                or not all(key in row for key in CONTEXT + PLAYER_STATS)):
            raise ValueError("invalid or duplicate target inventory")
        old[row["player_id"]] = row
    fresh = {row["player_id"]: row for row in rows}
    if set(old) - set(fresh):
        raise ValueError("existing participant missing from provider roster")
    # The generic normalizer accepts numeric-string counts; this diagnostic demands
    # explicit original integer shot values, not inferred or coerced zeros.
    raw_counts = {}
    raw_existing = {}
    raw_minutes = {}
    for block in raw:
        for player in block["players"]:
            stat = player["statistics"][0]
            pid = player["player"].get("id")
            if (_integer(stat["games"].get("minutes")) and
                    stat["games"]["minutes"] > 0 and pid in fresh):
                if pid in raw_counts:
                    raise ValueError("duplicate raw participant")
                shots = stat.get("shots") or {}
                raw_counts[pid] = (shots.get("total"), shots.get("on"))
                raw_minutes[pid] = stat["games"]["minutes"]
                raw_existing[pid] = {k: (stat.get(group) or {}).get(field)
                                     for k, (group, field) in RAW_STAT_FIELDS.items()}
    result = {"candidates": [], "held": [], "unchanged": 0,
              "missing_roster_ids": sorted(set(fresh) - set(old)),
              "caller_supplied_observation_utc": obs.isoformat(),
              "provider_signature_verified": False}
    def hold(pid, reason):
        result["held"].append({"player_id": pid, "reason": reason})
    for pid, prior in sorted(old.items()):
        nxt = fresh.get(pid)
        if any(prior.get(key) is not None for key in PROOF):
            hold(pid, "compact_proof_present")
            continue
        if (proof_columns_absent and any(key in prior for key in PROOF)) or (
                not proof_columns_absent and not all(key in prior for key in PROOF)):
            hold(pid, "compact_proof_inventory_unknown")
            continue
        if (nxt is None or any(prior[key] != nxt.get(key) or
                type(prior[key]) is not type(nxt.get(key)) for key in CONTEXT)
                or not _integer(prior["minutes"]) or prior["minutes"] == 0
                or type(prior["is_home"]) is not bool
                or raw_minutes.get(pid) != prior["minutes"]):
            hold(pid, "native_context_mismatch")
            continue
        if any(prior[k] is not None and (not _integer(prior[k]) or
                not _integer(nxt.get(k)) or prior[k] != nxt[k]
                or not _integer(raw_existing.get(pid, {}).get(k))
                or prior[k] != raw_existing[pid][k]) for k in PLAYER_STATS):
            hold(pid, "existing_measurement_not_reproduced")
            continue
        if all(prior[k] is not None for k in SHOT_FIELDS):
            result["unchanged"] += 1
            continue
        total, sot = raw_counts.get(pid, (None, None))
        if not (_integer(total) and _integer(sot) and total >= sot
                and nxt.get("shots") == total and nxt.get("shots_on") == sot):
            hold(pid, "unmeasured_or_invalid_shot_pair")
            continue
        values = {k: nxt[k] for k in SHOT_FIELDS if prior[k] is None}
        result["candidates"].append({"match_id": prior["match_id"],
                                     "player_id": pid, "proposed_null_values": values})
    return result
