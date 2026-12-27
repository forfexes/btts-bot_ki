"""Strict preflight for NETRATTLER screenshot-style image cards.

No fictitious photographs, club badges, kickoff times, player form, or
bookmaker-combination prices. Runs before Telegram to avoid sending a partial
visual. Read-only metadata lookups; no extra Supabase tables or writes.
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import os
import re
import unicodedata
from dataclasses import replace, is_dataclass
from functools import lru_cache

import requests
from PIL import Image


def strict_enabled():
    return os.getenv("NETRATTLER_STRICT_VISUAL_CARDS", "1").lower() not in ("0", "false", "off", "no")


def clean(value):
    s = unicodedata.normalize("NFKD", str(value or "").casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", s)


_LEGAL_PREFIX = {"fc", "afc", "cf", "sc", "sv", "fk", "ac", "as", "1"}
_LEGAL_SUFFIX = {"fc", "afc", "cf", "sc", "fk"}


def _core_name(value):
    """Club name without legal-form words and trailing founding numbers ("FC Augsburg",
    "Red Star FC 93"). Women, youth and reserve markers stay, so those remain distinct."""
    s = unicodedata.normalize("NFKD", str(value or "").casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    tokens = re.findall(r"[a-z0-9]+", s)
    while len(tokens) > 1 and tokens[0] in _LEGAL_PREFIX:
        tokens = tokens[1:]
    while len(tokens) > 1 and (tokens[-1] in _LEGAL_SUFFIX or re.fullmatch(r"\d{2}|\d{4}", tokens[-1])):
        tokens = tokens[:-1]
    return "".join(tokens)


def club_same(a, b):
    aliases = {
        "wolverhampton": "wolverhamptonwanderers",
        "athleticopr": "athleticoparanaense",
        "atleticopr": "athleticoparanaense",
        "atleticoparanaense": "athleticoparanaense",
        "athleticoparanaense": "athleticoparanaense",
        "chapecoensesc": "chapecoense",
    }
    core_a, core_b = _core_name(a), _core_name(b)
    core_a, core_b = aliases.get(core_a, core_a), aliases.get(core_b, core_b)
    if len(core_a) >= 3 and core_a == core_b:
        return True
    a, b = clean(a), clean(b)
    a, b = aliases.get(a, a), aliases.get(b, b)
    if not a or not b or len(a) < 4 or len(b) < 4:
        return False
    if a == b:
        return True
    # Suffix variants are common in source odds (e.g. "Chapecoense-sc").
    suffixes = ("fc", "sc", "afc", "cf", "pr")
    variants = lambda s: {s} | {s[:-len(x)] for x in suffixes if s.endswith(x) and len(s) >= len(x) + 4}
    return bool(variants(a) & variants(b))


def _match_teams(match):
    from netrattler_stats_match_cards import _teams
    home, away = _teams(match)
    return home, away


def _credentials():
    return ((os.getenv("SUPABASE_PLAYERS_URL") or os.getenv("SUPABASE_URL") or "").rstrip("/"),
            os.getenv("SUPABASE_PLAYERS_SERVICE_KEY") or
            os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or "")


@lru_cache(maxsize=300)
def club_for_player(name, match, day):
    home, away = _match_teams(match)
    if not (name and home and away and day):
        return ""
    found = _club_from_log(name, home, away, day)
    if found:
        return found
    # Fall back to the current squads, requiring both rosters and a unique match.
    try:
        from netrattler_player_club import club_from_squads
        rows = []
        base = dt.date.fromisoformat(day[:10])
        for off in range(4):
            rows.extend(_day_fixtures((base + dt.timedelta(days=off)).isoformat()))
        return club_from_squads(name, home, away, rows, club_same)
    except (ValueError, TypeError, requests.RequestException):
        return ""


def _literal_player_name_filter(name):
    # ILIKE without wildcards is a case-only exact match. PostgREST
    # treats * as %, and LIKE also supports _, % and backslash.
    return ("eq." if any(c in name for c in "%_*\\") else "ilike.") + name


def _club_from_log(name, home, away, day):
    url, key = _credentials()
    if not (url.startswith("https://") and key):
        return ""
    try:
        r = requests.get(
            url + "/rest/v1/player_game_log",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            params={"select": "player_name,team,match_date", "player_name": _literal_player_name_filter(name),
                    "match_date": "lt." + day[:10], "order": "match_date.desc", "limit": "40"},
            timeout=6)
        if not r.ok:
            return ""
        rows = r.json()
        if not isinstance(rows, list):
            return ""
        teams = {str(row.get("team") or "") for row in rows
                 if isinstance(row, dict) and str(row.get("player_name") or "").lower() == name.lower()
                 and any(club_same(row.get("team"), side) for side in (home, away))}
        # Retain the exact stored team spelling for strict L15 photo/stat lookup.
        return next(iter(teams)) if len(teams) == 1 else ""
    except (requests.RequestException, ValueError, TypeError):
        return ""


def _iso_future(value, match_date):
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        stamp = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            return ""
        if stamp.astimezone(dt.timezone.utc).date().isoformat() < str(match_date)[:10]:
            return ""
        return stamp.isoformat()
    except (ValueError, OverflowError, TypeError):
        return ""


@lru_cache(maxsize=8)
def _day_fixtures(day):
    """At most one bounded date request per process; only confirmed provider dates."""
    keys = (os.getenv("API_FOOTBALL_KEYS") or "").replace("\n", ",").split(",")
    keys = [k.strip() for k in keys if k.strip()]
    # Every key is tried: the single free key is regularly exhausted by the
    # daily player/history jobs ("request limit for the day"), which left
    # every Builder without a kickoff (missing_confirmed_kickoff).
    for key in keys[:4]:
        try:
            response = requests.get(
                "https://v3.football.api-sports.io/fixtures",
                headers={"x-apisports-key": key},
                params={"date": day}, timeout=9)
            data = response.json() if response.ok else {}
        except (requests.RequestException, ValueError, TypeError):
            continue
        if not isinstance(data, dict) or data.get("errors"):
            continue
        rows = data.get("response")
        if isinstance(rows, list) and rows:
            return tuple(rows[:500])
    return _espn_day_fixtures(day)


ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard"


def parse_espn_fixtures(payload):
    """ESPN scoreboard events in API-Football row shape (kickoff + names only).

    Team ids are deliberately omitted: ESPN ids are not API-Football ids, so
    squad lookups (club_from_squads) stay fail-closed on these rows.
    """
    out = []
    if not isinstance(payload, dict):
        return out
    for ev in payload.get("events") or []:
        if not isinstance(ev, dict):
            continue
        comp = (ev.get("competitions") or [{}])[0] or {}
        sides = {c.get("homeAway"): c for c in comp.get("competitors") or [] if isinstance(c, dict)}
        h = ((sides.get("home") or {}).get("team") or {}).get("displayName") or ""
        a = ((sides.get("away") or {}).get("team") or {}).get("displayName") or ""
        stamp = str(comp.get("date") or ev.get("date") or "").strip()
        if not (h and a and stamp):
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z", stamp):
            stamp = stamp[:-1] + ":00+00:00"
        out.append({"fixture": {"date": stamp, "source": "espn"},
                    "teams": {"home": {"name": h, "id": None}, "away": {"name": a, "id": None}}})
    return out


def _espn_day_fixtures(day):
    if os.getenv("NETRATTLER_ESPN_KICKOFF_FALLBACK", "1").lower() in ("0", "false", "off", "no"):
        return ()
    try:
        response = requests.get(ESPN_SCOREBOARD,
                                params={"dates": str(day)[:10].replace("-", ""), "limit": "1000"},
                                headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        return tuple(parse_espn_fixtures(response.json() if response.ok else None)[:1000])
    except (requests.RequestException, ValueError, TypeError):
        return ()


def _iso_swiss_fixture_day(value, day):
    """Only a zoned timestamp for the intended Swiss fixture day is valid."""
    from zoneinfo import ZoneInfo
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        stamp = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if stamp.utcoffset() is None:
            return ""
        return (stamp.astimezone(dt.timezone.utc).isoformat()
                if stamp.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() == str(day)[:10] else "")
    except (ValueError, TypeError, OverflowError):
        return ""


def kickoff_for_match(match, day, *, exact_swiss_day=False):
    home, away = _match_teams(match)
    if not (home and away and day):
        return ""
    possibilities = []
    # The tip day is often earlier than the kickoff (overnight / next-day games):
    # search the tip day and the following three days.
    rows = []
    try:
        base = dt.date.fromisoformat(day[:10])
        for off in ((-1, 0, 1) if exact_swiss_day else range(0, 4)):
            rows.extend(_day_fixtures((base + dt.timedelta(days=off)).isoformat()))
    except ValueError:
        rows = list(_day_fixtures(day[:10]))
    for x in rows:
        if not isinstance(x, dict):
            continue
        teams = x.get("teams") or {}
        h = (teams.get("home") or {}).get("name")
        a = (teams.get("away") or {}).get("name")
        if not (club_same(home, h) and club_same(away, a)):
            continue
        fixture = x.get("fixture") or {}
        stamp = (_iso_swiss_fixture_day if exact_swiss_day else _iso_future)(fixture.get("date"), day)
        if stamp:
            possibilities.append(stamp)
    return possibilities[0] if len(set(possibilities)) == 1 else ""


def _real_player_photo(payload):
    """A real photo: valid image and not a provider's grey default avatar."""
    if not _picture_ok(payload):
        return False
    try:
        from netrattler_visual_review import _looks_like_grey_placeholder
        with Image.open(io.BytesIO(payload)) as im:
            return not _looks_like_grey_placeholder(im, (0, 0, im.width, im.height))
    except Exception:
        return False


def _picture_ok(payload):
    if not isinstance(payload, bytes) or len(payload) < 150:
        return False
    try:
        with Image.open(io.BytesIO(payload)) as im:
            im.verify()
        with Image.open(io.BytesIO(payload)) as im:
            return im.width >= 60 and im.height >= 60
    except (ValueError, OSError, TypeError):
        return False


def _with(leg, **kwargs):
    if is_dataclass(leg):
        return replace(leg, **kwargs)
    cp = copy.copy(leg)
    for key, value in kwargs.items():
        setattr(cp, key, value)
    return cp


def _missing_provider_receipt_fields(leg):
    """Aggregate field names only; one rejected leg can miss several fields."""
    ids = {key: str(getattr(leg, key, "") or "").strip()
           for key in ("fixture_id", "home_id", "away_id", "player_id", "quote_id")}
    missing = {key for key, value in ids.items() if not value}
    if ids["home_id"] and ids["home_id"] == ids["away_id"]:
        missing.add("home_away_id_conflict")
    if getattr(leg, "odds_observed", None) is not True:
        missing.add("odds_observed_not_true")
    if not str(getattr(leg, "quote_observed_at", "") or "").strip():
        missing.add("quote_observed_at")
    return missing


def _check_leg(leg, day, neon, engine, cards, *, cheap_first=False):
    """Per-leg card requirements. Returns (updated_leg_or_None, reasons)."""
    reasons = set()
    if cheap_first:
        # Dieselbe Pflicht wie netrattler_premium_live_bridge.builder_candidate_record:
        # ohne Anbieter-IDs und beobachtete Quote kann die Karte nie gesendet werden.
        if _missing_provider_receipt_fields(leg):
            return None, {"missing_provider_receipt"}
    match, player = str(getattr(leg, "match", "") or ""), str(getattr(leg, "player", "") or "")
    h, a = _match_teams(match)
    club = str(getattr(leg, "team", "") or "")
    if not club or not (club_same(club, h) or club_same(club, a)):
        club = club_for_player(player, match, day)
    if not club:
        return None, {"missing_verified_team"}
    kickoff = (_iso_swiss_fixture_day(getattr(leg, "kickoff", ""), day)
               or kickoff_for_match(match, day, exact_swiss_day=True))
    if not kickoff:
        return None, {"missing_confirmed_kickoff"}
    updated = _with(leg, team=club, kickoff=kickoff)
    series = neon._stat_series(updated, engine, day)
    if len(series) < 15:
        reasons.add("missing_measured_l15")
    book_quote = neon._number(getattr(leg, "odds", None))
    if (book_quote is None or book_quote <= 1.01 or
        getattr(leg, "estimated", False) or not getattr(leg, "source", None)):
        reasons.add("missing_real_leg_price")
    if reasons and cheap_first:
        return updated, reasons  # the leg is out; skip the slow image lookups
    # Only exact pre-existing native identity + confirmed XI permits a
    # name-only visual; no inference from names or absent media.
    from netrattler_premium_live_bridge import names_only_identity
    original_club = getattr(leg, "team", "")
    identity = dict(home=h, away=a, player_name=player, player_team=original_club,
                    **{k:getattr(leg,k,None) for k in ("fixture_id","home_id","away_id",
                                                      "player_id","player_team_id")})
    omit = bool(getattr(leg, "confirmed_starter", None) is True and
                names_only_identity(identity, player=True))
    if not _real_player_photo(cards._player_photo(player, club)) and not omit:
        reasons.add("missing_verified_photo")
    if not _picture_ok(cards._badge_bytes(club)) and not omit:
        reasons.add("missing_verified_crest")
    return updated, reasons


def builder_leg_filter(day, stats=None):
    """Pre-selection filter so builders are only combined from legs that can be
    drawn on a card. Same requirements as validate_builder; None if not strict."""
    if not strict_enabled():
        return None
    import netrattler_neon_design as neon
    import netrattler_builder_engine as engine
    import netrattler_stats_match_cards as cards

    import time
    day = str(day or "")[:10]
    # Jedes Bein kostet Netzwerkabfragen (Spielhistorie, Anstoss, Foto). Die Beine kommen
    # nach Qualitaet sortiert; nach Ablauf des Budgets gelten die restlichen als ungeprueft.
    deadline = time.monotonic() + float(os.getenv("NETRATTLER_BUILDER_GATE_BUDGET_S", "420"))
    cache = {}

    def allow(leg):
        # Names alone are not evidence: one line/source can be anonymous while
        # a later line has a real provider receipt. Neither inherits a verdict.
        key = tuple(repr(getattr(leg, field, None)) for field in (
            "player", "team", "match", "category", "market", "line", "side", "direction",
            "source", "fixture_provider", "fixture_id", "home_id", "away_id",
            "player_id", "player_team_id", "quote_id", "quote_observed_at",
            "odds_observed", "odds", "estimated", "kickoff", "confirmed_starter",
        ))
        if key in cache:
            return cache[key]
        if time.monotonic() > deadline:
            if stats is not None:
                stats["budget_exhausted"] = stats.get("budget_exhausted", 0) + 1
            return False  # nicht gecacht: nur dieses Bein, kein Urteil ueber das Bein
        try:
            _, reasons = _check_leg(leg, day, neon, engine, cards, cheap_first=True)
        except Exception:
            reasons = {"gate_error"}
        if stats is not None:
            for reason in reasons or {"ok"}:
                stats[reason] = stats.get(reason, 0) + 1
            if "missing_provider_receipt" in reasons:
                # Nested multi-counts retain the independent overall rejection
                # count; cache hits above never inflate either denominator.
                fields = stats.setdefault("missing_provider_receipt_fields_multi_count", {})
                for field in sorted(_missing_provider_receipt_fields(leg)):
                    fields[field] = fields.get(field, 0) + 1
        cache[key] = not reasons
        return cache[key]

    return allow


def validate_builder(pick):
    """Return (prepared_pick, reasons); reasons!=[] means no photo send."""
    if not strict_enabled():
        return pick, []
    import netrattler_neon_design as neon
    import netrattler_builder_engine as engine
    import netrattler_stats_match_cards as cards

    legs = list(getattr(pick, "legs", []) or [])
    if not (2 <= len(legs) <= 7):
        return None, ["invalid_leg_count"]

    day = str(getattr(pick, "match_date", "") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None, ["missing_date"]
    # A missing combined bookmaker quote is not a reason to suppress a builder.
    # Individual leg-price provenance is checked below; unverified combined
    # prices are clearly distinguished by the premium renderer.

    reasons, fixed = set(), []
    for leg in legs:
        updated, leg_reasons = _check_leg(leg, day, neon, engine, cards)
        reasons.update(leg_reasons)
        if updated is not None:
            fixed.append(updated)
    if len(fixed) != len(legs):
        reasons.add("incomplete_player_identity")
    if len(fixed) == len(legs):
        probabilities = [getattr(x, "probability", None) for x in fixed]
        try:
            import math
            ps = [float(v) for v in probabilities]
            if not all(0.01 <= v <= 0.99 for v in ps):
                reasons.add("missing_valid_model_probability")
            else:
                # Independently modelled leg estimates; do not claim a verified
                # correlation-adjusted number without an empirical pair model.
                model_joint = math.prod(ps)
        except (TypeError, ValueError, OverflowError):
            reasons.add("missing_valid_model_probability")
    # Combined-price absence is informational, never a rejection reason.
    if reasons:
        return None, sorted(reasons)
    prepared = copy.copy(pick)
    prepared.legs = fixed
    prepared.joint_probability = model_joint
    # Only label high confidence from verified sample depth *and* all leg
    # quality scores; do not promote an uncertain selection to HIGH.
    q = [getattr(x, "quality", None) for x in fixed]
    try:
        qs = [float(v) for v in q]
    except (TypeError, ValueError):
        qs = []
    prepared.confidence = ("HOCH" if len(qs) == len(fixed) and min(qs) >= 0.70
                           else "MITTEL" if len(qs) == len(fixed) and min(qs) >= 0.55
                           else "NIEDRIG")
    return prepared, []


def enrich_scorer(tip, day):
    """Display-only scorer context from observed games; no fabricated averages."""
    from netrattler_neon_design import _observed_game_log, _number
    row = dict(tip)
    player = str(row.get("player") or "").strip()
    team = str(row.get("team") or "").strip()
    if not team:
        team = club_for_player(player, str(row.get("match") or ""), str(day or "")[:10])
        if team:
            row["team"] = team
    gpg = _number(row.get("goals_per_game"))
    if team and (gpg is None or gpg < 0):
        measured = _observed_game_log(player, team, "score", str(day or "")[:10])
        if len(measured) >= 10:
            row["goals_per_game"] = round(sum(measured) / len(measured), 2)
            row["goals_per_game_sample"] = len(measured)
    # Only an offset-aware, verified fixture timestamp may appear on the card.
    # Prefer original source metadata; use a uniquely matched fixture as fallback.
    match_day = str(day or "")[:10]
    kickoff = ""
    for field in ("_kickoff", "kickoff", "kickoff_utc", "fixture_kickoff",
                  "start_time", "commence_time"):
        kickoff = _iso_future(row.get(field), match_day)
        if kickoff:
            break
    if not kickoff:
        kickoff = kickoff_for_match(str(row.get("match") or ""), match_day)
    if kickoff:
        row["_kickoff"] = kickoff  # Also persisted by save_card for result edits.
    else:
        row.pop("_kickoff", None)  # Never reuse an unverified time.
    return row


def validate_scorer(tip, day):
    if not strict_enabled():
        return []
    import netrattler_stats_match_cards as cards
    name, team = str(tip.get("player") or ""), str(tip.get("team") or "")
    home, away = _match_teams(tip.get("match", ""))
    reasons = []
    if not _iso_future(tip.get("_kickoff"), str(day or "")[:10]):
        reasons.append("missing_confirmed_kickoff")
    if not name or not team or not (club_same(team, home) or club_same(team, away)):
        reasons.append("unverified_scorer_team")
    if not (_real_player_photo(cards._player_photo(name, team))):
        reasons.append("missing_scorer_photo")
    if any(not _picture_ok(cards._badge_bytes(s)) for s in (home, away)):
        reasons.append("missing_scorer_crest")
    odds = cards._price(tip)
    prob = cards._pct(tip.get("probability"))
    source = str(tip.get("_source") or tip.get("source") or
                 tip.get("bookmaker") or tip.get("odds_source") or "").strip()
    if odds is None or prob is None:
        reasons.append("missing_scorer_odds_or_probability")
    else:
        from netrattler_scorer_qualification import qualifies
        approved, why = qualifies(odds, prob, source)
        if not approved:
            reasons.append("scorer_quote_gate_" + why)
        fair = cards._number(tip.get("fairOdds") if tip.get("fairOdds") is not None
                             else tip.get("fair_odds"))
        if fair is not None and (fair <= 0 or abs(fair - 100.0 / prob) > 0.10):
            reasons.append("inconsistent_scorer_fair_odds")
    if (tip.get("_synthetic") or tip.get("synthetic") or
            tip.get("estimated_odds") or tip.get("_no_real_odds") or
            source.lower() in ("test", "test_only", "demo", "synthetic")):
        reasons.append("unverified_scorer_quote_origin")
    gpg = cards._number(tip.get("goals_per_game"))
    if gpg is None or gpg < 0:
        reasons.append("missing_scorer_goals_per_game")
    elif name and team:
        # A supplied rate must agree with actual pre-kickoff player logs when
        # there are enough observations; never trust an unexplained 0.30/0.40.
        from netrattler_neon_design import _observed_game_log
        measured = _observed_game_log(name, team, "score", str(day or "")[:10])
        if len(measured) >= 10:
            actual = sum(measured) / len(measured)
            if abs(actual - gpg) > 0.025:
                reasons.append("inconsistent_scorer_goals_per_game")
    return reasons
