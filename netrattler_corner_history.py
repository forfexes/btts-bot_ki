"""Measured, dated team corner history; no league-average fallback or invented zeros."""
from datetime import date, datetime
from netrattler_identity_hub import normalize_team_name



def observed_corner_lines(quotes):
    """Observed half lines only; integer/quarter lines need different settlement."""
    import math
    lines = set()
    for raw in quotes or {}:
        try:
            line = float(raw)
        except (ValueError, TypeError):
            continue
        if math.isfinite(line) and 6.5 <= line <= 14.5 and line % 1 == 0.5:
            lines.add(line)
    return sorted(lines)

def _unsigned(raw):
    """Explicit integer measurement; booleans/floats/empty are never zero."""
    if type(raw) not in (str, int):
        return None
    txt = str(raw).strip()
    return int(txt) if len(txt) <= 3 and txt.isascii() and txt.isdecimal() else None


def _measured(row, first_key, second_key):
    raw = row.get(first_key)
    return _unsigned(row.get(second_key) if raw is None else raw)


def _measured_games(rows, teams, cutoff, diagnostics=None):
    """One unambiguous exact canonical fixture, with paired full-time evidence."""
    fixtures, conflicts = {}, set()
    for row in rows or ():
        h = normalize_team_name(row.get("HomeTeam") or row.get("home_team"))
        a = normalize_team_name(row.get("AwayTeam") or row.get("away_team"))
        if not h or not a or h == a or not teams.intersection((h, a)):
            continue
        if row.get("status") not in (None, "", "FT"):
            continue
        raw_date = str(row.get("Date") or row.get("match_date") or "")
        for form in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
            try:
                day = datetime.strptime(raw_date, form).date()
                break
            except ValueError:
                continue
        else:
            continue
        if day >= cutoff:
            continue
        hc = _measured(row, "HC", "home_corners")
        ac = _measured(row, "AC", "away_corners")
        hg = _measured(row, "FTHG", "home_goals")
        ag = _measured(row, "FTAG", "away_goals")
        if None in (hc, ac, hg, ag) or max(hc, ac) > 30:
            continue
        key = (day, h, a)
        result = hc, ac, hg, ag
        if key in fixtures and fixtures[key][0] != result:
            conflicts.add(key)
        source = row.get("_source") or row.get("source") or "football-data.co.uk"
        fixtures[key] = (result, source)

    ambiguous = {}
    for day, h, a in fixtures:
        for team in (h, a):
            ambiguous[(day, team)] = ambiguous.get((day, team), 0) + 1
    accepted = [(key, result, source) for key, (result, source) in sorted(fixtures.items(), reverse=True)
                if key not in conflicts and all(ambiguous[(key[0], team)] == 1 for team in key[1:])]
    if diagnostics is not None:
        # Cohort counters, not distinct database rows; conflict takes precedence.
        for field, count in (
            ("measured_history_cohorts", 1),
            ("measured_history_candidate_keys", len(fixtures)),
            ("measured_history_conflict_keys", len(conflicts)),
            ("measured_history_ambiguous_keys", len(fixtures) - len(conflicts) - len(accepted)),
            ("measured_history_accepted_keys", len(accepted)),
        ):
            diagnostics[field] = diagnostics.get(field, 0) + count
    return accepted


def team_corner_profile(rows, team, target_date=None, window=15, min_games=5, context_teams=(), diagnostics=None):
    cutoff = min(date.fromisoformat(str(target_date or date.today())[:10]), date.today())
    name = normalize_team_name(team)
    if not name:
        return None
    selected = []
    names = {name} | {normalize_team_name(x) for x in context_teams}
    names.discard("")
    for key, values, source in _measured_games(rows, names, cutoff, diagnostics=diagnostics):
        if name not in key[1:]:
            continue
        index = 0 if key[1] == name else 1
        selected.append((values[index], values[1-index], source))
    selected = selected[:window]
    if len(selected) < min_games:
        return None
    return {'avg_corners_for': sum(v[0] for v in selected)/len(selected),
            'avg_corners_against': sum(v[1] for v in selected)/len(selected),
            'games': len(selected), 'source': '+'.join(sorted({v[2] for v in selected})), 'window': window}


def api_corner_row(payload, fx):
    """Parse only a complete, paired, exact finished API-Football fixture."""
    if not isinstance(fx, dict):
        return None
    fixture, league = fx.get("fixture") or {}, fx.get("league") or {}
    if not isinstance(fixture, dict) or not isinstance(league, dict) or not isinstance(fx.get("teams"), dict):
        return None
    h, a = (fx.get("teams") or {}).get("home") or {}, (fx.get("teams") or {}).get("away") or {}
    if not isinstance(h, dict) or not isinstance(a, dict) or not isinstance(fixture.get("status"), dict):
        return None
    if fixture["status"].get("short") != "FT":
        return None
    fid, lid, hid, aid = [obj.get("id") for obj in (fixture, league, h, a)]
    if any(type(x) is not int or x <= 0 for x in (fid, lid, hid, aid)) or hid == aid:
        return None
    if not all(isinstance(team.get("name"), str) and team["name"].strip() for team in (h, a)):
        return None
    raw_date = fixture.get("date")
    try:
        day = date.fromisoformat(str(raw_date)[:10])
    except (ValueError, TypeError):
        return None
    if day >= date.today() or not isinstance(payload, list):
        return None
    # A duplicated Corner Kicks entry is ambiguous, even if one value parses.
    values = {hid: [], aid: []}
    for item in payload:
        if not isinstance(item, dict):
            return None
        team = item.get("team")
        if not isinstance(team, dict):
            return None
        tid = team.get("id")
        if type(tid) is not int or tid not in values:
            continue
        stats = item.get("statistics")
        if not isinstance(stats, list):
            return None
        for stat in stats:
            if not isinstance(stat, dict):
                return None
            if stat.get("type") == "Corner Kicks":
                values[tid].append(_unsigned(stat.get("value")))
    if any(len(values[k]) != 1 or values[k][0] is None for k in values):
        return None
    hc, ac = values[hid][0], values[aid][0]
    goals = fx.get("goals") or {}
    if not isinstance(goals, dict):
        return None
    gh, ga = _unsigned(goals.get("home")), _unsigned(goals.get("away"))
    if None in (gh, ga) or max(hc, ac) > 30:
        return None
    return dict(fixture_id=fid, league_id=lid, match_date=day.isoformat(),
                home_team=h["name"], away_team=a["name"], home_corners=hc, away_corners=ac,
                home_goals=gh, away_goals=ga)


def corner_card_history(rows, home_team, away_team, target_date=None):
    """Card-only measured windows; do not change prediction eligibility/model inputs."""
    cutoff = min(date.fromisoformat(str(target_date or date.today())[:10]), date.today())
    home, away = map(normalize_team_name, (home_team, away_team))
    if not home or not away or home == away:
        return {}

    games = [(key, result) for key, result, _ in _measured_games(rows, {home, away}, cutoff)]

    stats = {}
    for side, team, venue in (("home", home, 1), ("away", away, 2)):
        overall, at_venue = [], []
        for key, result in games:
            if team not in key[1:]:
                continue
            index = 1 if key[1] == team else 2
            own_corners = result[index - 1]
            overall.append(own_corners)
            if index == venue:
                at_venue.append(own_corners)
        for size in (10, 15):
            for field, counts in (("corners", overall), ("venue_corners", at_venue)):
                if len(counts) >= size:
                    stats[f"{side}_{field}_l{size}"] = round(sum(counts[:size]) / size, 2)

    meetings = [v[0] + v[1] for (_, h, a), v in games if {h, a} == {home, away}][:15]
    if meetings:
        stats.update(h2h_matches=len(meetings), h2h_avg_corners=round(sum(meetings) / len(meetings), 2))
    return stats
