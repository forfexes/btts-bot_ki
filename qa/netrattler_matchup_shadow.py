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
