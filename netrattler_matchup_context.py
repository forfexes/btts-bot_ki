"""Offline descriptive context only; never imported by the live selector."""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Anchor:
    provider: str
    league_id: str
    player_id: str
    team_id: str


@dataclass(frozen=True)
class Appearance:
    anchor: Anchor
    fixture_id: str
    ended_at: datetime
    known_at: datetime
    minutes: int


@dataclass(frozen=True)
class Stat:
    anchor: Anchor
    fixture_id: str
    known_at: datetime
    metric: str
    value: int


@dataclass(frozen=True)
class Manifest:
    anchor: Anchor
    complete_as_of: datetime
    known_at: datetime
    played: tuple[Appearance, ...]


@dataclass(frozen=True)
class Window:
    observed: int
    count: int | None
    minutes: int | None

    @property
    def per90(self):
        return 90 * self.count / self.minutes if self.count is not None else None


def _utc(t):
    return isinstance(t, datetime) and t.utcoffset() is not None


def _anchor(a):
    return all(isinstance(x, str) and x and x == x.strip()
               for x in (a.provider, a.league_id, a.player_id, a.team_id))


def _window(anchor, fixture, cutoff, manifest, stats, metric):
    unknown = Window(0, None, None)
    if (manifest is None or manifest.anchor != anchor
            or not _utc(manifest.known_at) or not _utc(manifest.complete_as_of)
            or manifest.complete_as_of != cutoff or manifest.known_at > cutoff):
        return unknown

    # A transfer or malformed identity must not be replaced by an older same-team match.
    matches = {}
    for p in manifest.played:
        if (p.anchor != anchor or not p.fixture_id or p.fixture_id == fixture
                or not _utc(p.ended_at) or not _utc(p.known_at)
                or not p.ended_at <= p.known_at <= manifest.known_at
                or p.ended_at >= cutoff or type(p.minutes) is not int or p.minutes <= 0
                or p.fixture_id in matches):
            return unknown
        matches[p.fixture_id] = p

    latest = sorted(matches.values(), key=lambda p: p.ended_at, reverse=True)
    if len(latest) > 15 and latest[14].ended_at == latest[15].ended_at:
        return unknown
    latest = latest[:15]
    valid = []
    for p in latest:
        values = [s.value for s in stats
                  if s.anchor == anchor and s.fixture_id == p.fixture_id
                  and s.metric == metric and _utc(s.known_at)
                  and p.ended_at <= s.known_at <= cutoff]
        if values and all(type(v) is int and v >= 0 and v == values[0] for v in values):
            valid.append((values[0], p.minutes))
    if len(valid) != 15:
        return Window(len(valid), None, None)
    return Window(15, sum(v for v, _ in valid), sum(m for _, m in valid))


def matchup_context(*, player, opponent, fixture_id, kickoff, decision_at,
                    home_id, away_id, manifests, stats, metric):
    """Return only descriptive candidate-local evidence; never adjust odds/probability.

    Manifests independently attest all played appearances through decision_at.
    Scope is same team and league; a manifest with mixed identities is rejected.
    Evidence valid at the decision is sufficient, but evidence learned later is not.
    No inferred rain, team-strength, derby or head-to-head signal.
    """
    complements = {"fouls_committed": "fouls_drawn", "fouls_drawn": "fouls_committed"}
    if metric not in {*complements, "tackles", "tackles_won"}:
        raise ValueError("unsupported metric")
    if (not fixture_id or not _anchor(player) or not _anchor(opponent)
            or player.provider != opponent.provider or player.league_id != opponent.league_id
            or player.player_id == opponent.player_id or home_id == away_id
            or {home_id, away_id} != {player.team_id, opponent.team_id}
            or not _utc(kickoff) or not _utc(decision_at) or decision_at >= kickoff):
        return None
    stats = tuple(stats)
    own = _window(player, fixture_id, decision_at, manifests.get(player), stats, metric)
    other = None
    if metric in complements:
        other = _window(opponent, fixture_id, decision_at, manifests.get(opponent),
                        stats, complements[metric])
    # A foul drawn rate is not evidence of a direct duel; tackle-opportunity evidence
    # would require a separately validated team-pressure feed, never foul proxies.
    return own, other


@dataclass(frozen=True)
class VenueForecast:
    provider: str
    fixture_id: str
    venue_id: str
    forecast_for: datetime
    known_at: datetime
    roof: str
    rain_mm: float | None
    wind_kmh: float | None


@dataclass(frozen=True)
class FixtureContext:
    provider: str
    league_id: str
    fixture_id: str
    home_id: str
    away_id: str
    venue_id: str
    kickoff: datetime
    known_at: datetime
    manifests: dict
    stats: tuple
    # Only independently confirmed same-provider candidate starters, not name matches.
    starters: dict
    forecast: VenueForecast | None = None


def _timestamp(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return t if _utc(t) else None


def _forecast_ok(f, fixture, decision_at):
    from math import isfinite
    return bool(
        f is not None and f.provider and f.fixture_id == fixture.fixture_id
        and fixture.venue_id and f.venue_id == fixture.venue_id
        and _utc(f.forecast_for) and f.forecast_for == fixture.kickoff
        and _utc(f.known_at) and f.known_at <= decision_at
        and f.roof == "open"
        and any(v is not None for v in (f.rain_mm, f.wind_kmh))
        and all(v is None or (type(v) in (int, float) and isfinite(v) and v >= 0)
                for v in (f.rain_mm, f.wind_kmh))
    )


def production_snapshot(rows, fixtures, decision_at):
    """Read verified inputs for the existing Builder run; output diagnostics only.

    No changes to candidates, selection scores, odds, sends or persistence.
    Weather is descriptive and only usable from an exact as-of venue forecast.
    """
    markets = {"fouls": "fouls_committed", "fouls_committed": "fouls_committed",
               "fouls_drawn": "fouls_drawn", "fouls_won": "fouls_drawn",
               "tackles": "tackles", "tackles_made": "tackles",
               "tackles_committed": "tackles", "tackles_won": "tackles_won"}
    result = dict(eligible=0, fixture_verified=0, own_l15=0, opposing_foul_l15=0, venue_forecast=0)
    by_event = {}
    for f in fixtures.values():
        if isinstance(f, FixtureContext):
            by_event.setdefault((f.provider, f.fixture_id), []).append(f)
    for row in rows:
        if not isinstance(row, dict):
            continue
        metric = markets.get(str(row.get("category") or "").strip().lower())
        if metric is None:
            continue
        result["eligible"] += 1
        provider, league, fixture_id = (row.get(k) for k in
                                       ("identity_provider", "provider_league_id", "fixture_id"))
        if not provider:
            # This is the namespace of the original fixture receipt, not the odds book.
            raw_provider = row.get("fixture_provider")
            if raw_provider in ("apif", "api_football", "api-football"):
                provider = "apif"
        if not _utc(decision_at) or not all(isinstance(x, (str, int)) and x for x in
                                           (provider, fixture_id)):
            continue
        fixture_id = str(fixture_id)
        possible = by_event.get((provider, fixture_id), [])
        if len(possible) != 1:
            continue
        f = possible[0]
        if ((league is not None and str(league) != f.league_id)
                or not _utc(f.known_at)
                or not _utc(f.kickoff) or not f.known_at <= decision_at < f.kickoff
                or _timestamp(row.get("kickoff")) != f.kickoff
                or (str(row.get("home_id")), str(row.get("away_id"))) != (f.home_id, f.away_id)):
            continue
        league = f.league_id
        result["fixture_verified"] += 1
        player = Anchor(provider, league, row.get("player_id"), row.get("player_team_id"))
        if not _anchor(player) or player.team_id not in (f.home_id, f.away_id):
            continue
        def starter(a):
            known = f.starters.get(a)
            return _utc(known) and known <= decision_at
        if not starter(player):
            continue
        own = _window(player, fixture_id, decision_at, f.manifests.get(player), f.stats, metric)
        result["own_l15"] += own.count is not None
        result["venue_forecast"] += _forecast_ok(f.forecast, f, decision_at)
        other = Anchor(provider, league, row.get("opposing_player_id"),
                       f.away_id if player.team_id == f.home_id else f.home_id)
        if metric.startswith("fouls_") and _anchor(other) and starter(other):
            context = matchup_context(player=player, opponent=other, fixture_id=fixture_id,
                                      kickoff=f.kickoff, decision_at=decision_at,
                                      home_id=f.home_id, away_id=f.away_id,
                                      manifests=f.manifests, stats=f.stats, metric=metric)
            result["opposing_foul_l15"] += bool(context and all(w.count is not None for w in context))
    return result

def apif_bulk_fixture_contexts(response, *, observed_at):
    """Build fixture-only context from the existing successful bulk fetch."""
    if not _utc(observed_at) or not isinstance(response, list):
        return {}
    events, conflicts = {}, set()
    for raw in response:
        try:
            event, teams = raw["fixture"], raw["teams"]
            ids = (event["id"], raw["league"]["id"], teams["home"]["id"], teams["away"]["id"])
            kickoff = _timestamp(event["date"])
            if (any(type(x) is not int or x < 1 for x in ids) or ids[2] == ids[3]
                    or event["status"]["short"] != "NS" or kickoff is None
                    or not observed_at < kickoff):
                continue
        except (KeyError, TypeError):
            continue
        fid, league, home, away = map(str, ids)
        f = FixtureContext("apif", league, fid, home, away, "", kickoff, observed_at, {}, (), {})
        if fid in events and events[fid] != f:
            conflicts.add(fid)
        events[fid] = f
    return {(f.provider, f.league_id, fid): f for fid, f in events.items() if fid not in conflicts}
