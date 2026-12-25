"""Exact Kambi -> API-Football player/fixture join for Builder receipts.

An original Kambi observation is not an API-Football identity. Keep both
separate until the ordered teams, kickoff and exact player all agree.
"""
import math
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone

_MAX_AGE = timedelta(minutes=15)
_NATIVE_ID = re.compile(r"[1-9][0-9]*\Z")


def _id(value):
    v = str(value or "")
    return v if _NATIVE_ID.fullmatch(v) else ""


def _stamp(value):
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _name(value):
    return " ".join(unicodedata.normalize("NFC", str(value or "")).casefold().split())


def native_quote(event, offer, outcome, *, detail, brand, observed_at, category, market, player, line, odds):
    """Preserve native IDs only for explicit active pre-match player outcomes."""
    from netrattler_prop_routing import valid_market

    event_id = _id(event.get("id"))
    offer_id = _id(offer.get("id"))
    quote_id = _id(outcome.get("id"))
    participant = _id(outcome.get("eventParticipantId"))
    start = _stamp(event.get("start"))
    seen = _stamp(observed_at)
    changed = _stamp(outcome.get("changedDate"))
    h, a = str(event.get("homeName") or ""), str(event.get("awayName") or "")
    if not (event_id and offer_id and quote_id and participant and start and seen and changed
            and h and a and _name(h) != _name(a) and changed <= seen < start
            and event.get("state") == "NOT_STARTED" and outcome.get("status") == "OPEN"
            and _id(offer.get("eventId")) == event_id
            and _id(outcome.get("betOfferId")) == offer_id
            and re.fullmatch(r"[a-z0-9]+", str(brand or ""))):
        return {}
    events = detail.get("events") if isinstance(detail, dict) else None
    if not isinstance(events, list):
        return {}
    matches = [
        e for raw in events
        if isinstance(raw, dict)
        for e in [raw.get("event") or raw]
        if isinstance(e, dict) and _id(e.get("id")) == event_id
    ]
    if len(matches) != 1:
        return {}
    current = matches[0]
    if (current.get("state") != "NOT_STARTED" or _stamp(current.get("start")) != start
            or _name(current.get("homeName")) != _name(h) or _name(current.get("awayName")) != _name(a)):
        return {}
    # Do not infer identity or direction from criterion fragments or a default line.
    explicit = str(outcome.get("participant") or "").strip()
    if "," in explicit:
        last, first = explicit.split(",", 1)
        explicit = f"{first.strip()} {last.strip()}"
    parts = _name(explicit).split()
    if (len(parts) < 2 or any(len([c for c in part if c.isalpha()]) < 2 for part in (parts[0], parts[-1]))
            or _name(explicit) != _name(player) or not valid_market(category, market)
            or re.search(r"\b(?:headed|header|outside|inside|free kick|penalty|both|either|combined|"
                         r"substitute|substitution|including extra time)\b", market, re.I)):
        return {}
    label = str(outcome.get("label") or "").strip().casefold()
    selection_type = outcome.get("type")
    try:
        if isinstance(line, bool) or isinstance(odds, bool) or not (math.isfinite(line) and 1.20 < odds <= 100):
            return {}
        raw_line = outcome.get("line")
        if isinstance(raw_line, bool) or float(outcome.get("odds")) / 1000 != odds:
            return {}
        if selection_type == "OT_YES":
            if label != "yes" or line != .5 or raw_line not in (None, "", 500, "500"):
                return {}
            if category != "score" and not (
                category == "yellow_cards" and re.search(r"\b(?:to be booked|yellow card)\b", market, re.I)
                and not re.search(r"\b(?:red|total|points|combined|either|both)\b", market, re.I)
            ):
                return {}
        elif selection_type == "OT_OVER":
            if not re.fullmatch(r"over(?:\s+[0-9]+(?:\.[0-9]+)?)?", label):
                return {}
            if (category not in {"shots", "sot", "fouls", "fouls_won", "tackles_committed", "saves", "offsides"}
                    or float(raw_line) / 1000 != line or line < .5 or line % 1 != .5
                    or (label != "over" and float(label.split()[1]) != line)):
                return {}
        else:
            return {}
    except (TypeError, ValueError, OverflowError):
        return {}
    return {"_kambi_observation": {
        "event_id": event_id, "kickoff": start.isoformat(), "home": h, "away": a,
        "brand": brand, "offer_id": offer_id, "outcome_id": quote_id, "participant_id": participant, "outcome_participant_id": _id(outcome.get("participantId")),
        "observed_at": seen.isoformat(), "changed_at": changed.isoformat(),
        "player": explicit, "line": line, "odds": odds, "market": market, "category": category,
    }}


def _records(payload):
    if not isinstance(payload, list):
        return []
    return [r for r in payload if isinstance(r, dict)]


def attach_kambi_receipts(rows, *, get, same_club, now=None, max_calls=13, max_seconds=20):
    """Resolve only exact upcoming fixtures and unambiguous active-source names."""
    clock = _stamp(now or datetime.now(timezone.utc))
    deadline = time.monotonic() + max_seconds
    calls = 0
    resolved = 0
    memo = {}
    lookup_failure = {}

    def fetch(path, param, value):
        nonlocal calls
        key = (path, param, value)
        if key not in memo:
            if calls >= max_calls or time.monotonic() >= deadline:
                lookup_failure[key] = "budget_or_deadline"
                return None
            calls += 1
            memo[key] = None
            try:
                reply = get(path, {param: value})
                if isinstance(reply, list):
                    memo[key] = _records(reply)
                    if not memo[key]:
                        lookup_failure[key] = "empty_or_invalid_rows"
                else:
                    lookup_failure[key] = "invalid_response"
            except Exception:
                lookup_failure[key] = "transport_or_provider_failure"
        return memo[key]

    def norm_squad(tid):
        blocks = fetch("/players/squads", "team", tid)
        if blocks is None:
            return None, lookup_failure.get(("/players/squads", "team", tid), "unavailable")
        if len(blocks) != 1:
            return None, "empty_or_ambiguous_block"
        if _id((blocks[0].get("team") or {}).get("id")) != tid:
            return None, "team_id_mismatch"
        players = _records(blocks[0].get("players"))
        return players, None if players else "empty_or_invalid_players"

    identities = {}
    alternative_ids = {}
    alternative_names = {}
    alternative_offers = {}
    incomplete_native_keys = set()
    outcome_identities = {}
    conflict_shape = Counter()
    conflict_rejected = Counter()
    lookup_rejected = Counter()
    rejected = Counter()
    for rec in (row.get("_kambi_observation") for row in rows):
        if isinstance(rec, dict):
            key = tuple(str(rec.get(k) or "") for k in ("brand", "event_id", "participant_id"))
            name = _name(rec.get("player"))
            identities.setdefault(key, set()).add(name)
            alternate = _id(rec.get("outcome_participant_id"))
            if not alternate or alternate == key[2]:
                incomplete_native_keys.add(key)
            if alternate:
                alt_key = (*key[:2], alternate)
                alternative_ids.setdefault(alt_key, set()).add(name)
                alternative_names.setdefault((*key[:2], name), set()).add(alternate)
                offer_id = _id(rec.get("offer_id"))
                if offer_id and _id(rec.get("outcome_id")):
                    marker = (*alt_key, name, str(rec.get("observed_at") or ""))
                    alternative_offers.setdefault(marker, {}).setdefault(offer_id, set()).add(
                        (str(rec.get("category")), str(rec.get("market")), str(rec.get("line")))
                    )
            outcome_key = (*key[:2], _id(rec.get("outcome_id")))
            outcome_identities.setdefault(outcome_key, set()).add(
                (_id(rec.get("offer_id")), key[2], alternate, name)
            )

    for row in rows:
        rec = row.get("_kambi_observation")
        if not isinstance(rec, dict) or row.get("fixture_id"):
            rejected["not_unresolved_native_quote"] += 1
            continue
        if not all(_id(rec.get(k)) for k in ("event_id", "offer_id", "outcome_id", "participant_id")):
            rejected["conflicting_native_identity"] += 1
            conflict_shape["invalid_native_id"] += 1
            conflict_rejected["invalid_native_id"] += 1
            continue
        key = tuple(str(rec.get(k) or "") for k in ("brand", "event_id", "participant_id"))
        outcome_key = (*key[:2], _id(rec.get("outcome_id")))
        if len(outcome_identities[outcome_key]) != 1:
            rejected["conflicting_native_identity"] += 1
            conflict_shape["outcome_identity_changed"] += 1
            conflict_rejected["outcome_identity_changed"] += 1
            continue
        shared_native = len(identities[key]) != 1
        if shared_native:
            alternate = _id(rec.get("outcome_participant_id"))
            name = _name(rec.get("player"))
            alt_key = (*key[:2], alternate)
            if not alternate:
                conflict_shape["outcome_participant_absent"] += 1
            elif len(alternative_ids[alt_key]) != 1:
                conflict_shape["outcome_participant_also_shared"] += 1
            else:
                conflict_shape["outcome_participant_distinguishes_name"] += 1
            # participantId is not an official player ID. Require a complete
            # source split and repeated corroboration across distinct offers;
            # the official two-squad exact match below remains mandatory.
            offers = alternative_offers.get((*alt_key, name, str(rec.get("observed_at") or "")), {})
            terms = set().union(*offers.values())
            # Exclusive first failing predicate; unlike shape counts this
            # denominator is exactly the native-identity rejected rows.
            reason = None
            if key in incomplete_native_keys:
                reason = "incomplete_or_same_native_participant"
            elif alternative_ids.get(alt_key) != {name}:
                reason = "alternate_id_not_unique_name"
            elif alternative_names.get((*key[:2], name)) != {alternate}:
                reason = "name_not_unique_alternate_id"
            elif len(offers) < 2:
                reason = "distinct_offers_below_two"
            elif len(terms) < 2:
                reason = "distinct_terms_below_two"
            if reason is not None:
                rejected["conflicting_native_identity"] += 1
                conflict_rejected[reason] += 1
                continue
        start, seen, changed = (_stamp(rec.get(k)) for k in ("kickoff", "observed_at", "changed_at"))
        if not (start and seen and changed and clock and changed <= seen <= clock < start):
            rejected["invalid_or_closed_observation"] += 1
            continue
        if clock - seen > _MAX_AGE:
            rejected["stale_observation"] += 1
            continue
        if not (row.get("source") == f"kambi_{rec.get('brand')}" and _name(row.get("player")) == _name(rec.get("player"))
                and all(row.get(k) == rec.get(k) for k in ("category", "market", "line", "odds"))):
            rejected["normalized_row_mismatch"] += 1
            continue
        h, sep, a = str(row.get("match") or "").partition(" vs ")
        if not (sep and same_club(h, rec.get("home")) and same_club(a, rec.get("away"))
                and not same_club(h, a)):
            rejected["ordered_club_mismatch"] += 1
            continue
        payload = fetch("/fixtures", "date", start.date().isoformat())
        if not payload:
            rejected["official_fixtures_unavailable"] += 1
            lookup_rejected["fixture_" + lookup_failure.get(("/fixtures", "date", start.date().isoformat()), "unavailable")] += 1
            continue
        fixtures = []
        for f in payload:
            fx, teams = f.get("fixture") or {}, f.get("teams") or {}
            home, away = teams.get("home") or {}, teams.get("away") or {}
            if (_stamp(fx.get("date")) == start and same_club(h, home.get("name"))
                    and same_club(a, away.get("name")) and (fx.get("status") or {}).get("short") == "NS"):
                fixtures.append((_id(fx.get("id")), _id(home.get("id")), _id(away.get("id"))))
        if len(fixtures) != 1:
            rejected["official_fixture_not_unique"] += 1
            lookup_rejected["fixture_ambiguous" if fixtures else "fixture_no_match"] += 1
            continue
        fixture_id, home_id, away_id = fixtures[0]
        if not all(fixtures[0]) or home_id == away_id:
            rejected["official_fixture_native_id_invalid"] += 1
            continue
        (hs, home_reason), (as_, away_reason) = norm_squad(home_id), norm_squad(away_id)
        if not hs or not as_:
            rejected["official_squad_unavailable"] += 1
            # One exclusive reason for each rejected row (home first), no IDs.
            lookup_rejected["squad_" + (home_reason or away_reason or "unavailable")] += 1
            continue
        exact = [(_id(p.get("id")), club_id, label)
                 for players, club_id, label in ((hs, home_id, h), (as_, away_id, a))
                 for p in players if _name(p.get("name")) == _name(rec.get("player"))]
        if len(exact) != 1 or not exact[0][0]:
            rejected["official_player_not_found" if not exact else "official_player_ambiguous" if len(exact) != 1 else "official_player_id_invalid"] += 1
            continue
        player_id, team_id, team = exact[0]
        if row.get("team") and not same_club(row["team"], team):
            rejected["official_player_team_mismatch"] += 1
            continue
        written_at = _stamp(now or datetime.now(timezone.utc))
        if not seen <= written_at < start or written_at - seen > _MAX_AGE:
            rejected["observation_expired_before_receipt"] += 1
            continue
        quote_id = ":".join(("kambi", rec["brand"], rec["event_id"], rec["offer_id"], rec["outcome_id"], rec["participant_id"]))
        row.update(fixture_id=fixture_id, fixture_provider="apifootball", home_id=home_id, away_id=away_id,
                   player_id=player_id, player_team_id=team_id, team=team, starts=start.isoformat(),
                   kickoff=start.isoformat(), quote_id=quote_id, quote_observed_at=seen.isoformat(),
                   quote_observed=True, odds_observed=True, price_estimated=False)
        resolved += 1
        if shared_native:
            conflict_shape["outcome_participant_officially_resolved"] += 1
    stats = {"resolved": resolved, "requests": calls, "rejected": dict(sorted(rejected.items()))}
    if conflict_shape:
        # Aggregate counts only. Never include native IDs, players, prices or payloads in logs.
        stats["native_conflict_shape"] = dict(sorted(conflict_shape.items()))
    if conflict_rejected:
        stats["native_conflict_rejected"] = dict(sorted(conflict_rejected.items()))
    if lookup_rejected:
        stats["official_lookup_rejected"] = dict(sorted(lookup_rejected.items()))
    return stats
