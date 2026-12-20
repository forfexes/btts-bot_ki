"""Measured, dated team corner history; no league-average fallback or invented zeros."""
from datetime import date, datetime
from netrattler_identity_hub import normalize_team_name, teams_match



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

def team_corner_profile(rows, team, target_date=None, window=15, min_games=5):
    cutoff = min(date.fromisoformat(str(target_date or date.today())[:10]), date.today())
    games = {}
    for row in rows or []:
        home, away = row.get('HomeTeam') or row.get('home_team'), row.get('AwayTeam') or row.get('away_team')
        if not home or not away:
            continue
        is_home, is_away = teams_match(team, home), teams_match(team, away)
        if is_home == is_away:
            continue
        day = None
        for fmt in ('%d/%m/%Y', '%d/%m/%y', '%Y-%m-%d'):
            try:
                day = datetime.strptime(str(row.get('Date') or row.get('match_date') or ''), fmt).date()
                break
            except ValueError:
                pass
        if day is None or day >= cutoff:
            continue
        # FTHG/FTAG prove the row has been played. Missing corners are not zero.
        try:
            hc_raw = row.get('HC') if row.get('HC') is not None else row.get('home_corners')
            ac_raw = row.get('AC') if row.get('AC') is not None else row.get('away_corners')
            hg_raw = row.get('FTHG') if row.get('FTHG') is not None else row.get('home_goals')
            ag_raw = row.get('FTAG') if row.get('FTAG') is not None else row.get('away_goals')
            if hc_raw in (None, '') or ac_raw in (None, ''):
                continue
            int(hg_raw); int(ag_raw)
            hc, ac = int(hc_raw), int(ac_raw)
            if min(hc, ac) < 0 or max(hc, ac) > 30:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        key = (day, str(home), str(away))
        duplicate = next((k for k in games if k[0] == day
                          and teams_match(k[1], home) and teams_match(k[2], away)), None)
        if duplicate is not None:
            key = duplicate
        pair = (hc, ac) if is_home else (ac, hc)
        games[key] = (*pair, row.get('_source') or row.get('source') or 'football-data.co.uk')
    selected = [v for _, v in sorted(games.items(), reverse=True)[:window]]
    if len(selected) < min_games:
        return None
    return {'avg_corners_for': sum(v[0] for v in selected)/len(selected),
            'avg_corners_against': sum(v[1] for v in selected)/len(selected),
            'games': len(selected), 'source': '+'.join(sorted({v[2] for v in selected})), 'window': window}


def corner_card_history(rows, home_team, away_team, target_date=None):
    """Card-only measured windows; do not change prediction eligibility/model inputs."""
    cutoff = min(date.fromisoformat(str(target_date or date.today())[:10]), date.today())
    home, away = map(normalize_team_name, (home_team, away_team))
    if not home or not away or home == away:
        return {}

    def unsigned(raw):
        if type(raw) not in (str, int):
            return None
        txt = str(raw).strip()
        return int(txt) if len(txt) <= 3 and txt.isascii() and txt.isdecimal() else None

    def measured(row, first_key, second_key):
        raw = row.get(first_key)
        return unsigned(row.get(second_key) if raw is None else raw)

    # League-local rows from the existing measured-history input. Exact
    # canonical team equality only; never join fuzzy name similarities.
    fixtures, conflicts = {}, set()
    for row in rows or ():
        h = normalize_team_name(row.get("HomeTeam") or row.get("home_team"))
        a = normalize_team_name(row.get("AwayTeam") or row.get("away_team"))
        if not h or not a or h == a or not {home, away}.intersection((h, a)):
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
        hc = measured(row, "HC", "home_corners")
        ac = measured(row, "AC", "away_corners")
        hg = measured(row, "FTHG", "home_goals")
        ag = measured(row, "FTAG", "away_goals")
        if None in (hc, ac, hg, ag) or max(hc, ac) > 30:
            continue
        key = (day, h, a)
        result = hc, ac, hg, ag
        if key in fixtures and fixtures[key] != result:
            conflicts.add(key)
        fixtures[key] = result

    # No exact kickoff ordering is available from the source input. If
    # different rows imply more than one fixture for a team on one date,
    # do not silently pick from that ambiguous day's observations.
    ambiguous = {}
    for day, h, a in fixtures:
        for team in (h, a):
            ambiguous[(day, team)] = ambiguous.get((day, team), 0) + 1
    games = [(key, result) for key, result in sorted(fixtures.items(), reverse=True)
             if key not in conflicts and all(ambiguous[(key[0], team)] == 1 for team in key[1:])]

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
