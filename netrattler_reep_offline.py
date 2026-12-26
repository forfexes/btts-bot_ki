"""Offline REEP identity-contract diagnostics; never touches network, DB or publishing.

Normalized contract only, not a parser for unverified v1 Parquet. The caller must
independently verify release contents, schema, SHA-256 and licensing. See:
https://reep.football/downloads/
https://reep.football/docs/python/concepts
An identity mapping is not a match roster, player stat or settlement receipt.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re

TYPES = dict(zip("ptclosmg", ("player", "team", "coach", "competition",
                             "referee", "season", "match", "stage")))
RUNGS = {"crosswalk", "name-nationality", "name-dob", "footprint",
         "corroborated-mint", "first-party", "operator", None}


def _text(x):
    return isinstance(x, str) and bool(x) and x.strip() == x


def _kind(x):
    if not isinstance(x, str) or not re.fullmatch(r"r[ptclosmg][0-9a-f]{14}", x):
        # Retained legacy IDs are intentionally not inferred from their spelling.
        return None
    return TYPES[x[1]]


def _utc(x):
    if not isinstance(x, str):
        raise ValueError("timestamp must be text")
    t = datetime.fromisoformat(x.replace("Z", "+00:00"))
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("timestamp needs timezone")
    return t.astimezone(timezone.utc)


def audit(meta, entities, bridges, redirects, *, observed_at):
    """Audit rows from an explicitly normalized, locally held release only.

    No external IDs are returned and no record is authorized for production.
    Counters describe the supplied set, not a claim of complete release coverage.
    """
    c = Counter()
    if not isinstance(meta, dict):
        return {"release": "unverified", "production_eligible": False,
                "counts": {"metadata_invalid": 1}}
    if meta.get("schema") == "v0":
        return {"release": "frozen_v0", "production_eligible": False,
                "counts": {"frozen_v0_not_supported": 1}}
    stamp = meta.get("release_stamp")
    if (meta.get("schema") != "v1" or meta.get("license") != "CC0-1.0"
            or not _text(stamp)):
        return {"release": "unverified", "production_eligible": False,
                "counts": {"metadata_invalid": 1}}
    try:
        if _utc(meta.get("source_as_of")) > _utc(observed_at):
            raise ValueError("future source")
    except (ValueError, TypeError):
        return {"release": "unverified", "production_eligible": False,
                "counts": {"metadata_invalid": 1}}
    ns_types = {}
    namespaces = meta.get("namespace_types")
    if not isinstance(namespaces, list) or not namespaces:
        return {"release": "unverified", "production_eligible": False,
                "counts": {"metadata_invalid": 1}}
    for row in namespaces:
        if not isinstance(row, dict):
            return {"release": "unverified", "production_eligible": False,
                    "counts": {"metadata_invalid": 1}}
        p, n, ts = (row.get(k) for k in ("provider", "namespace", "entity_types"))
        if (not _text(p) or not _text(n) or p != p.lower() or n != n.lower()
                or not isinstance(ts, list) or not ts
                or not all(isinstance(t, str) and t in TYPES.values() for t in ts)
                or (p,n) in ns_types):
            return {"release": "unverified", "production_eligible": False,
                    "counts": {"metadata_invalid": 1}}
        ns_types[(p,n)] = set(ts)
    entity = {}
    entity_conflicts = set()
    for row in entities:
        c["entity_rows"] += 1
        if not isinstance(row, dict):
            c["invalid_entity_rows"] += 1
            continue
        rid = row.get("reep_id")
        kind = _kind(rid)
        status = row.get("status")
        if not kind or row.get("entity_type") != kind or status not in ("active", "retired"):
            c["invalid_entity_rows"] += 1
            if kind:
                entity_conflicts.add(rid)
            continue
        if rid in entity:
            c["duplicate_entity_rows"] += 1
            entity_conflicts.add(rid)
        else:
            entity[rid] = (kind, status)

    targets = defaultdict(set)
    redirect_bad = set()
    for row in redirects:
        c["redirect_rows"] += 1
        if not isinstance(row, dict):
            c["invalid_redirect_rows"] += 1
            continue
        old, new = row.get("from_id"), row.get("to_id")
        if not _kind(old) or _kind(old) != _kind(new) or old == new:
            c["invalid_redirect_rows"] += 1
            if _kind(old):
                redirect_bad.add(old)
            continue
        if old in targets:
            c["duplicate_redirect_rows"] += 1
            redirect_bad.add(old)
        targets[old].add(new)

    def resolve(rid):
        visited = set()
        while rid in targets:
            if (rid in visited or rid in redirect_bad or rid in entity_conflicts
                    or len(targets[rid]) != 1
                    or (rid in entity and entity[rid][1] == "active")):
                return None
            visited.add(rid)
            rid = next(iter(targets[rid]))
        if rid in entity_conflicts or rid in redirect_bad:
            return None
        if rid in entity and entity[rid][1] == "active":
            return rid
        return None

    c["unresolved_redirect_keys"] = sum(resolve(k) is None for k in targets)
    owners = defaultdict(set)
    reverse = defaultdict(set)
    poisoned = set()
    seen = Counter()
    for row in bridges:
        c["bridge_rows"] += 1
        if not isinstance(row, dict):
            c["invalid_bridge_rows"] += 1
            continue
        p, n, e, rid = (row.get(k) for k in ("provider", "namespace", "external_id", "reep_id"))
        if not all(_text(x) for x in (p, n, e)) or p != p.lower() or n != n.lower():
            c["invalid_bridge_rows"] += 1
            continue
        key = (p, n, e)  # external_id is case-sensitive, no numeric coercion
        seen[key] += 1
        rung = row.get("rung")
        if (not _kind(rid) or _kind(rid) not in ns_types.get((p,n), set())
                or not (rung is None or isinstance(rung, str)) or rung not in RUNGS
                or "rung" not in row or "upstream_status" not in row
                or row.get("upstream_status") is not None):
            c["invalid_or_noncurrent_bridge_rows"] += 1
            poisoned.add(key)
        if not _kind(rid):
            continue
        current = resolve(rid)
        if current is None:
            c["unresolved_bridge_rows"] += 1
            poisoned.add(key)
            continue
        owners[key].add(current)
        reverse[(p, n, current)].add(e)
    c["duplicate_provider_key_groups"] = sum(v > 1 for v in seen.values())
    c["one_to_many_provider_key_groups"] = sum(len(v) > 1 for v in owners.values())
    c["reverse_multiple_id_groups"] = sum(len(v) > 1 for v in reverse.values())
    for key, ids in owners.items():
        if (key not in poisoned and seen[key] == 1 and len(ids) == 1
                and len(reverse[(key[0], key[1], next(iter(ids)))]) == 1):
            c["structurally_unambiguous_keys"] += 1
    return {"release": stamp, "production_eligible": False, "counts": dict(c)}
