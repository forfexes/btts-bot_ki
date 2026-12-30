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


def _complete_partial_surname(person):
    """An explicit null first name and a measured whole alphabetic surname."""
    if not isinstance(person, dict) or "firstname" not in person or person["firstname"] is not None:
        return None
    raw = person.get("lastname")
    if not isinstance(raw, str) or not raw.isascii():
        return None
    surname = _name(raw)
    # Initials, punctuation, malformed names and possible suffix syntax
    # remain unknown. This is exclusion evidence, never an identity bridge.
    return surname if surname and all(part.isalpha() and len(part) >= 2 for part in surname.split()) else None


def _surname_excludes_target(surname, target):
    """Reject only wholly incompatible surname tokens; possible suffixes stay vetoes."""
    words, part = target.split(), surname.split()
    if (not words or not part or not all(word.isascii() and word.isalpha() for word in (*words, *part))):
        return False
    if target == surname or target.endswith(" " + surname):
        return False
    # A shared whole token can be a compound surname or generation suffix
    # with an omitted/extra component. Decline rather than guess.
    return not bool(set(words) & set(part))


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


def attach_kambi_receipts(rows, *, get, same_club, get_envelope=None, now=None, max_calls=13, max_seconds=20):
    """Resolve only exact upcoming fixtures and unambiguous active-source names."""
    clock = _stamp(now or datetime.now(timezone.utc))
    budget_started = time.monotonic()
    deadline = budget_started + max_seconds
    budget_rejected = Counter()

    def count_budget_limit():
        # Preserve the original short-circuit precedence and aggregate reason.
        budget_rejected["request_cap" if calls >= max_calls else "deadline"] += 1
    calls = 0
    resolved = 0
    memo = {}
    lookup_failure = {}
    lookup_complete = {}
    squad_alias_eligible = {}
    fixture_no_match_shapes = Counter()
    fixture_shape_memo = {}

    def fetch(path, param, value):
        nonlocal calls
        key = (path, param, value)
        if key not in memo:
            if calls >= max_calls or time.monotonic() >= deadline:
                count_budget_limit()
                lookup_failure[key] = "budget_or_deadline"
                return None
            calls += 1
            memo[key] = None
            try:
                reply = get(path, {param: value})
                envelope = reply if isinstance(reply, dict) else None
                if envelope is not None:
                    reply = envelope.get("response")
                if isinstance(reply, list):
                    memo[key] = _records(reply)
                    # Original exact-name resolution keeps its list contract.
                    # New alias enrichment additionally requires complete raw
                    # native fixture/squad envelopes, without a second lookup.
                    echo = envelope.get("parameters") if envelope else None
                    pages = envelope.get("paging") if envelope else None
                    lookup_complete[key] = bool(envelope and envelope.get("get") == path[1:]
                        and "errors" in envelope and envelope.get("errors") in ([], {})
                        and isinstance(echo, dict) and str(echo.get(param)) == str(value)
                        and isinstance(pages, dict) and type(pages.get("current")) is int
                        and type(pages.get("total")) is int and pages["current"] == pages["total"] == 1
                        and type(envelope.get("results")) is int and envelope["results"] == len(reply)
                        and len(memo[key]) == len(reply))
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
        raw = blocks[0].get("players")
        players = _records(raw)
        squad_alias_eligible[tid] = (lookup_complete.get(("/players/squads","team",tid),False)
                                    and isinstance(raw,list) and len(players)==len(raw))
        return players, None if players else "empty_or_invalid_players"

    alias_memo = {}
    pending_alias = []
    alias_diagnostics = Counter()
    profile_name_rejections = Counter()
    profile_enrichment = Counter()
    profile_name_memo = {}

    def exact_profile(pid, person):
        nonlocal calls
        if pid not in profile_name_memo:
            remaining = deadline - time.monotonic()
            if calls >= max_calls or remaining <= 0:
                count_budget_limit()
                return None, "budget_or_deadline"
            calls += 1
            profile_name_memo[pid] = (None, "profile_provider_unavailable")
            try:
                reply = get_envelope("/players/profiles", {"player": pid}, timeout=min(4, remaining))
            except Exception:
                reply = None
            if isinstance(reply, dict):
                echo, paging, payload = reply.get("parameters"), reply.get("paging"), reply.get("response")
                if (reply.get("get") == "players/profiles" and "errors" in reply and reply["errors"] in ([], {})
                        and isinstance(echo, dict) and set(echo) == {"player"} and _id(echo.get("player")) == pid
                        and isinstance(paging, dict) and type(paging.get("current")) is int
                        and type(paging.get("total")) is int and paging["current"] == paging["total"] == 1
                        and type(reply.get("results")) is int and reply["results"] == 1
                        and isinstance(payload, list) and len(payload) == 1 and isinstance(payload[0], dict)
                        and isinstance(payload[0].get("player"), dict)):
                    candidate = payload[0]["player"]
                    if (_id(candidate.get("id")) == pid and all(isinstance(candidate.get(f), str)
                            and sum(c.isalpha() for c in candidate[f]) >= 2 for f in ("firstname", "lastname"))):
                        profile_name_memo[pid] = (candidate, None)
                    elif _id(candidate.get("id")) == pid and _complete_partial_surname(candidate):
                        profile_name_memo[pid] = (candidate, "profile_incomplete_firstname")
                    else:
                        profile_name_memo[pid] = (None, "profile_id_or_name_unproven")
                else:
                    profile_name_memo[pid] = (None, "invalid_exact_profile_envelope")
        candidate, reason = profile_name_memo[pid]
        if candidate is None:
            return None, reason
        # Existing non-null fields remain authoritative: never overwrite a conflicting name.
        for f in ("firstname", "lastname"):
            value = person.get(f)
            if value is not None and (not isinstance(value, str) or _name(value) != _name(candidate.get(f))):
                return None, "profile_existing_name_conflict"
        if reason == "profile_incomplete_firstname":
            return None, reason
        return _name(candidate["firstname"] + " " + candidate["lastname"]), None

    def alternate_names(tid, season, wanted, known_people, squad_by_id):
        """All pages, exact native identity; no target-league proof from this query."""
        nonlocal calls
        names, seen_ids = {}, set()
        page, total = 1, None
        while total is None or page <= total:
            remaining = deadline - time.monotonic()
            if calls >= max_calls or remaining <= 0:
                count_budget_limit()
                return None, "budget_or_deadline"
            calls += 1
            params = {"team": tid, "season": season, "page": page}
            try:
                reply = get_envelope("/players", params, timeout=min(4, remaining))
            except Exception:
                reply = None
            if not isinstance(reply, dict):
                return None, "team_season_provider_unavailable"
            echo, paging, payload = reply.get("parameters"), reply.get("paging"), reply.get("response")
            if (reply.get("get") != "players" or "errors" not in reply or reply["errors"] not in ([], {})
                    or not isinstance(echo, dict) or set(echo) != set(params)
                    or not all(_id(echo.get(k)) == str(v) for k, v in params.items())
                    or not isinstance(paging, dict) or type(paging.get("current")) is not int
                    or type(paging.get("total")) is not int or paging["current"] != page or paging["total"] < page
                    or not isinstance(payload, list) or not payload or len(payload) > 20
                    or type(reply.get("results")) is not int or reply["results"] != len(payload)):
                return None, "invalid_team_season_envelope"
            if total is None:
                total = paging["total"]
                if total - page > max_calls - calls:
                    budget_rejected["remaining_pages_infeasible"] += 1
                    return None, "budget_or_deadline"
            if paging["total"] != total or (page < total and len(payload) != 20):
                return None, "incomplete_team_season_pages"
            for item in payload:
                if not isinstance(item, dict) or not isinstance(item.get("player"), dict):
                    return None, "invalid_team_season_row"
                person = item["player"]
                pid = _id(person.get("id"))
                if not pid or pid in seen_ids:
                    return None, "duplicate_or_invalid_team_season_id"
                seen_ids.add(pid)
                if pid not in wanted:
                    continue
                stats = item.get("statistics")
                if not isinstance(stats, list) or not any(
                    isinstance(st, dict) and isinstance(st.get("team"), dict)
                    and isinstance(st.get("league"), dict)
                    and _id(st["team"].get("id")) == tid
                    and _id(st["league"].get("season")) == season
                    and _id(st["league"].get("id")) for st in stats
                ):
                    return None, "team_season_stats_unproven"
                for field in ("firstname", "lastname"):
                    value = person.get(field)
                    if value is None:
                        continue
                    if not isinstance(value, str) or sum(c.isalpha() for c in value) < 2:
                        return None, "invalid_team_season_name"
                    prior_profile, _ = profile_name_memo.get(pid, (None, None))
                    for known in (known_people.get(pid, {}), squad_by_id[pid], prior_profile or {}):
                        prior = known.get(field)
                        if prior is not None and (not isinstance(prior, str) or _name(prior) != _name(value)):
                            return None, "team_season_name_conflict"
                names[pid] = {field: person[field] for field in ("firstname", "lastname")
                              if person.get(field) is not None}
            page += 1
        return names, None

    def alias_key(tid, lid, season, squad):
        return (tid, lid, season, tuple(sorted(_id(p.get("id")) for p in squad)))

    def full_names(tid, lid, season, squad):
        nonlocal calls
        # The current native squad is the authoritative membership list.
        # Historical season profiles are only an exact name bridge by ID.
        squad_ids = [_id(p.get("id")) for p in squad]
        if not squad_ids or not all(squad_ids) or len(set(squad_ids)) != len(squad_ids):
            return None, "invalid_squad_ids"
        wanted = set(squad_ids)
        key = alias_key(tid, lid, season, squad)
        if key in alias_memo:
            return alias_memo[key]

        def done(value, reason):
            alias_memo[key] = (value, reason)
            return alias_memo[key]

        matched, seen_ids, missing_names, known_people = {}, set(), {}, {}
        page, total = 1, None
        while total is None or page <= total:
            remaining = deadline - time.monotonic()
            if calls >= max_calls or remaining <= 0:
                count_budget_limit()
                return done(None, "budget_or_deadline")
            # Every callback is a single actual request in the live wrapper.
            calls += 1
            params = {"team": tid, "league": lid, "season": season, "page": page}
            try:
                reply = get_envelope("/players", params, timeout=min(4, remaining))
            except Exception:
                return done(None, "provider_unavailable")
            if not isinstance(reply, dict):
                return done(None, "provider_unavailable")
            echo, paging, payload = reply.get("parameters"), reply.get("paging"), reply.get("response")
            if (reply.get("get") != "players" or "errors" not in reply or reply.get("errors") not in ([], {})
                    or not isinstance(echo, dict) or not all(_id(echo.get(k)) == str(v) for k, v in params.items())
                    or not isinstance(paging, dict) or type(paging.get("current")) is not int
                    or type(paging.get("total")) is not int or paging["current"] != page or paging["total"] < page
                    or not isinstance(payload, list) or not payload or len(payload) > 20
                    or type(reply.get("results")) is not int or reply["results"] != len(payload)):
                return done(None, "invalid_profile_envelope")
            if total is None:
                total = paging["total"]
                if total - page > max_calls - calls:
                    budget_rejected["remaining_pages_infeasible"] += 1
                    return done(None, "budget_or_deadline")
            if paging["total"] != total or (page < total and len(payload) != 20):
                return done(None, "incomplete_or_unstable_pages")
            for item in payload:
                if not isinstance(item, dict) or not isinstance(item.get("player"), dict):
                    return done(None, "invalid_profile_row")
                person = item["player"]
                pid = _id(person.get("id"))
                if not pid or pid in seen_ids:
                    return done(None, "duplicate_or_invalid_profile_id")
                seen_ids.add(pid)
                if pid not in wanted:
                    continue  # departed/non-current player never becomes a squad member
                stats = item.get("statistics")
                if not isinstance(stats, list) or not any(
                    isinstance(st, dict) and isinstance(st.get("team"), dict)
                    and isinstance(st.get("league"), dict)
                    and _id(st["team"].get("id")) == tid and _id(st["league"].get("id")) == lid
                    and _id(st["league"].get("season")) == season for st in stats
                ):
                    return done(None, "profile_team_league_season_unproven")
                known_people[pid] = person
                # Keep the existing full-name gate exactly. Record only the
                # first failing FIELD/category on this actual profile lookup,
                # not each quote row that later reuses the memoized failure.
                name_failure = None
                for field in ("firstname", "lastname"):
                    value = person.get(field)
                    if field not in person:
                        name_failure = field + "_missing"
                    elif value is None:
                        name_failure = field + "_null"
                    elif not isinstance(value, str):
                        name_failure = field + "_nontext"
                    elif not value.strip():
                        name_failure = field + "_blank"
                    elif sum(c.isalpha() for c in value) < 2:
                        name_failure = field + "_insufficient_letters"
                    if name_failure:
                        break
                if name_failure:
                    profile_name_rejections[name_failure] += 1
                    # Only absent/null fields are candidates for enrichment.
                    # Other invalid values are not assumed to be missing.
                    if not all(person.get(f) is None or isinstance(person.get(f), str)
                            and sum(c.isalpha() for c in person[f]) >= 2 for f in ("firstname", "lastname")):
                        return done(None, "full_name_unproven")
                    missing_names[pid] = person
                else:
                    matched[pid] = _name(person["firstname"] + " " + person["lastname"])
            page += 1
        season_proven = set(matched) | set(missing_names)
        # Official /players is statistics coverage, not the current roster.
        # Complete /players/squads supplies membership. Fill names of absent
        # registered players only for a full two-squad ambiguity census;
        # they cannot themselves be approved without season statistics proof.
        absent = wanted - season_proven
        if absent:
            profile_enrichment["current_squad_ids_absent_from_stats"] += len(absent)
        squad_by_id = {_id(p.get("id")): p for p in squad}
        for pid in sorted(absent):
            missing_names[pid] = squad_by_id[pid]
        uncached = set(missing_names) - profile_name_memo.keys()
        if len(uncached) > max_calls - calls:
            # One bounded alternate query may cover several missing names:
            # team+season statistics across competitions, not a new source.
            # Keep the original league proof immutable. This response only
            # contributes exact-name ambiguity vetoes by current squad ID.
            if calls >= max_calls or time.monotonic() >= deadline:
                count_budget_limit()
                return done(None, "budget_or_deadline")
            alternate, reason = alternate_names(tid, season, wanted, known_people, squad_by_id)
            if alternate is None:
                profile_enrichment[reason] += 1
                return done(None, reason)
            for pid in list(missing_names):
                if pid not in alternate:
                    continue
                proven_names = alternate[pid]
                if not all(field in proven_names for field in ("firstname", "lastname")):
                    # If a later singleton completes this name, it must also
                    # agree with the known fields in the alternate response.
                    missing_names[pid] = {**missing_names[pid], **proven_names}
                    continue
                matched[pid] = _name(proven_names["firstname"] + " " + proven_names["lastname"])
                del missing_names[pid]
                profile_enrichment["team_season_name_resolved"] += 1
                if pid in absent:
                    profile_enrichment["ambiguity_only_name_resolved"] += 1
            if len(set(missing_names) - profile_name_memo.keys()) > max_calls - calls:
                budget_rejected["missing_name_census_infeasible"] += 1
                return done(None, "budget_or_deadline")
        partial_surnames = {}
        for pid, person in missing_names.items():
            # The previous all-name gate stopped on the first incomplete
            # profile. A partial surname must not extend provider lookups.
            if partial_surnames and pid not in profile_name_memo:
                return done(None, "full_name_unproven")
            full, reason = exact_profile(pid, person)
            if full is None and reason == "profile_incomplete_firstname" and pid not in absent:
                official = known_people.get(pid)
                candidate, _ = profile_name_memo.get(pid, (None, None))
                surname = _complete_partial_surname(official)
                squad_person = squad_by_id[pid]
                squad_name = _name(squad_person.get("name"))
                squad_last = squad_person.get("lastname")
                if (surname and surname == _complete_partial_surname(candidate)
                        and surname == _complete_partial_surname(person)
                        and (squad_last is None or isinstance(squad_last, str)
                             and squad_last.isascii() and _name(squad_last) == surname)
                        and squad_person.get("firstname") is None
                        and (squad_name == surname or squad_name.endswith(" " + surname))):
                    partial_surnames[pid] = surname
                    profile_enrichment["exact_native_id_partial_surname_proven"] += 1
                    continue
            if full is None:
                if reason == "profile_incomplete_firstname":
                    reason = "profile_id_or_name_unproven"
                profile_enrichment[reason] += 1
                return done(None, "incomplete_current_squad_coverage" if pid in absent else "full_name_unproven")
            profile_enrichment["exact_native_id_name_resolved"] += 1
            if pid in absent:
                profile_enrichment["ambiguity_only_name_resolved"] += 1
            matched[pid] = full
        if (set(matched) | set(partial_surnames)) != wanted:
            return done(None, "incomplete_current_squad_coverage")
        return done((matched, season_proven, partial_surnames), None)

    def finish(row, rec, fixture_id, home_id, away_id, exact, seen, start, shared_native):
        nonlocal resolved
        player_id, team_id, team = exact
        if row.get("team") and not same_club(row["team"], team):
            rejected["official_player_team_mismatch"] += 1
            return False
        written_at = _stamp(now or datetime.now(timezone.utc))
        if not seen <= written_at < start or written_at - seen > _MAX_AGE:
            rejected["observation_expired_before_receipt"] += 1
            return False
        quote_id = ":".join(("kambi", rec["brand"], rec["event_id"], rec["offer_id"], rec["outcome_id"], rec["participant_id"]))
        row.update(fixture_id=fixture_id, fixture_provider="apifootball", home_id=home_id, away_id=away_id,
                   player_id=player_id, player_team_id=team_id, team=team, starts=start.isoformat(),
                   kickoff=start.isoformat(), quote_id=quote_id, quote_observed_at=seen.isoformat(),
                   quote_observed=True, odds_observed=True, price_estimated=False)
        resolved += 1
        if shared_native:
            conflict_shape["outcome_participant_officially_resolved"] += 1
        return True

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
        target = row.get("_kambi_target")
        if "_kambi_target" in row and (not isinstance(target, dict) or _stamp(target.get("kickoff")) != start):
            rejected["requested_fixture_kickoff_mismatch"] += 1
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
                league = f.get("league") if isinstance(f.get("league"), dict) else {}
                fixtures.append((_id(fx.get("id")), _id(home.get("id")), _id(away.get("id")),
                                 _id(league.get("id")), _id(league.get("season"))))
        if len(fixtures) != 1:
            rejected["official_fixture_not_unique"] += 1
            lookup_rejected["fixture_ambiguous" if fixtures else "fixture_no_match"] += 1
            if not fixtures:
                # Exclusive *observed shape*, not an inferred matching fixture.
                # Reuse this in-memory daily payload; no new provider request.
                shape_key = (h, a, start)
                if shape_key not in fixture_shape_memo:
                    pair_other_time = pair_at_time_non_ns = one_club_at_time = malformed = False
                    for f in payload:
                        try:
                            fx, teams = f.get("fixture"), f.get("teams")
                            if not isinstance(fx, dict) or not isinstance(teams, dict):
                                malformed = True
                                continue
                            home, away, status = teams.get("home"), teams.get("away"), fx.get("status")
                            when = _stamp(fx.get("date"))
                            if (not isinstance(home, dict) or not isinstance(away, dict)
                                    or not isinstance(status, dict) or not when
                                    or not all(isinstance(value, str) and value.strip()
                                               for value in (home.get("name"), away.get("name"), status.get("short")))):
                                malformed = True
                                continue
                            same_time = when == start
                            home_same, away_same = same_club(h, home.get("name")), same_club(a, away.get("name"))
                            pair_at_time_non_ns |= bool(same_time and home_same and away_same
                                                         and status.get("short") != "NS")
                            pair_other_time |= bool(not same_time and home_same and away_same)
                            one_club_at_time |= bool(same_time and bool(home_same) != bool(away_same))
                        except Exception:
                            # Diagnostics must never add a receipt failure.
                            malformed = True
                    fixture_shape_memo[shape_key] = (
                        "ordered_pair_exact_time_non_ns" if pair_at_time_non_ns else
                        "ordered_pair_other_time" if pair_other_time else
                        "one_ordered_club_at_exact_time" if one_club_at_time else
                        "malformed_rows_unclassified" if malformed else
                        "no_ordered_pair_or_one_club_at_time")
                fixture_no_match_shapes[fixture_shape_memo[shape_key]] += 1
            continue
        fixture_id, home_id, away_id, lid, season = fixtures[0]
        if isinstance(target, dict) and "native" in target:
            expected = target["native"]
            observed = dict(zip(("fixture_id", "home_id", "away_id", "league_id", "season"), fixtures[0]))
            if (not isinstance(expected, dict) or not all(_id(expected.get(field)) for field in ("fixture_id", "home_id", "away_id"))
                    or any(key not in observed or not _id(value) or observed[key] != _id(value)
                           for key, value in expected.items())):
                rejected["requested_fixture_native_identity_mismatch"] += 1
                continue
        if not all(fixtures[0][:3]) or home_id == away_id:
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
        if not exact and get_envelope is not None:
            if not lid or not season:
                alias_diagnostics["fixture_league_season_unproven"] += 1
            elif not (lookup_complete.get(("/fixtures","date",start.date().isoformat()),False)
                      and squad_alias_eligible.get(home_id) and squad_alias_eligible.get(away_id)):
                alias_diagnostics["incomplete_fixture_or_squad_shape"] += 1
            else:
                # Never consume alias budget ahead of other original exact rows.
                pending_alias.append((row, rec, fixture_id, home_id, away_id, lid, season, hs, as_, h, a,
                                      seen, start, shared_native))
                continue
        if len(exact) != 1 or not exact[0][0]:
            rejected["official_player_not_found" if not exact else "official_player_ambiguous" if len(exact) != 1 else "official_player_id_invalid"] += 1
            continue
        # A unique display name cannot prove unique native membership if
        # the selected player ID also occurs under a different name in
        # either cached squad. Keep the existing exact-name ambiguity
        # reason above and block only this selected native ID conflict.
        selected_id = exact[0][0]
        if sum(_id(p.get("id")) == selected_id for players in (hs, as_) for p in players) != 1:
            rejected["official_player_native_id_conflict"] += 1
            continue
        finish(row, rec, fixture_id, home_id, away_id, exact[0], seen, start, shared_native)

    for row, rec, fixture_id, home_id, away_id, lid, season, hs, as_, h, a, seen, start, shared_native in pending_alias:
        # Re-check observation age before spending any alias lookup.
        current = _stamp(now or datetime.now(timezone.utc))
        if not seen <= current < start or current - seen > _MAX_AGE:
            rejected["observation_expired_before_receipt"] += 1
            continue
        home_ids, away_ids = {_id(p.get("id")) for p in hs}, {_id(p.get("id")) for p in as_}
        if "" in home_ids or "" in away_ids or len(home_ids) != len(hs) or len(away_ids) != len(as_):
            alias_diagnostics["invalid_squad_ids"] += 1
            rejected["official_player_not_found"] += 1
            continue
        if home_ids & away_ids:
            alias_diagnostics["cross_squad_id_conflict"] += 1
            rejected["official_player_not_found"] += 1
            continue
        hn, reason = full_names(home_id, lid, season, hs)
        if hn is None:
            alias_diagnostics[reason] += 1
            rejected["official_player_not_found"] += 1
            continue
        if hn[2] and alias_key(away_id, lid, season, as_) not in alias_memo:
            # The original first-team failure did not request the other team.
            # Only already acquired complete memo evidence may be considered.
            alias_diagnostics["full_name_unproven"] += 1
            rejected["official_player_not_found"] += 1
            continue
        an, reason = full_names(away_id, lid, season, as_)
        if an is None:
            alias_diagnostics[reason] += 1
            rejected["official_player_not_found"] += 1
            continue
        raw_target = rec.get("player")
        name = _name(raw_target)
        partials = (*hn[2].values(), *an[2].values())
        if partials and (not isinstance(raw_target, str) or not raw_target.isascii()
                         or any(not _surname_excludes_target(surname, name) for surname in partials)):
            alias_diagnostics["partial_surname_target_ambiguous"] += 1
            rejected["official_player_not_found"] += 1
            continue
        exact = [(pid, club_id, label) for (names, proven, partials), club_id, label in ((hn, home_id, h), (an, away_id, a))
                 for pid, full in names.items() if full == name]
        if len(exact) != 1:
            alias_diagnostics["full_name_ambiguous" if exact else "full_name_not_found"] += 1
            rejected["official_player_not_found"] += 1
            continue
        if exact[0][0] not in (hn[1] if exact[0][1] == home_id else an[1]):
            alias_diagnostics["target_season_stats_unproven"] += 1
            rejected["official_player_not_found"] += 1
            continue
        if finish(row, rec, fixture_id, home_id, away_id, exact[0], seen, start, shared_native):
            alias_diagnostics["exact_full_name_resolved"] += 1
    stats = {"resolved": resolved, "requests": calls, "rejected": dict(sorted(rejected.items()))}
    if conflict_shape:
        # Aggregate counts only. Never include native IDs, players, prices or payloads in logs.
        stats["native_conflict_shape"] = dict(sorted(conflict_shape.items()))
    if conflict_rejected:
        stats["native_conflict_rejected"] = dict(sorted(conflict_rejected.items()))
    if lookup_rejected:
        stats["official_lookup_rejected"] = dict(sorted(lookup_rejected.items()))
    if fixture_no_match_shapes:
        stats["official_fixture_no_match_shape"] = dict(sorted(fixture_no_match_shapes.items()))
    if alias_diagnostics:
        stats["official_full_name_alias"] = dict(sorted(alias_diagnostics.items()))
    if profile_name_rejections:
        stats["official_profile_name_rejected"] = dict(sorted(profile_name_rejections.items()))
    if profile_enrichment:
        stats["official_profile_enrichment"] = dict(sorted(profile_enrichment.items()))
    if budget_rejected:
        # Count actual blocked budget checks, not every row sharing a memoized failure.
        # Keep legacy reasons unchanged; no native IDs or unbounded timing data.
        stats["official_budget_rejected"] = dict(sorted(budget_rejected.items()))
        stats["official_budget_elapsed_ms"] = min(60_000, max(0, round((time.monotonic() - budget_started) * 1000)))
    return stats
