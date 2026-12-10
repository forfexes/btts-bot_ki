"""Display-only form snapshot from stored, finished match results."""
from datetime import date, timedelta

HOME_FORM = "card_home_form_l5"
AWAY_FORM = "card_away_form_l5"

# Explicit first-team equivalence observed in stored fixture names. Never
# fuzzy-match youth, women's, reserve or similarly named clubs.
_FREIBURG_NAMES = ("Freiburg", "SC Freiburg")


def _exact_team_names(team):
    return _FREIBURG_NAMES if team in _FREIBURG_NAMES else (team,)


def snapshot(rows, team, before):
    # A date-only source cannot safely include another fixture on kickoff day.
    # Keep duplicates from inflating the count and omit ambiguous dates.
    from netrattler_crest_identity import identity

    team_names = _exact_team_names(team)
    days = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "finished":
            continue
        home, away = row.get("home_team"), row.get("away_team")
        is_home, is_away = home in team_names, away in team_names
        if not home or not away or is_home == is_away:
            continue
        try:
            day = date.fromisoformat(row.get("match_date"))
        except (TypeError, ValueError):
            continue
        if not before - timedelta(days=120) <= day <= before:
            continue
        hs, aws = row.get("home_score"), row.get("away_score")
        if any(type(n) is not int or not 0 <= n <= 50 for n in (hs, aws)):
            continue
        own, other = (hs, aws) if is_home else (aws, hs)
        def opponent_key(name):
            key = identity(name)
            return {"tokyo verdy 1969": "tokyo verdy"}.get(key, key) or name

        opponent = opponent_key(away if is_home else home)
        days.setdefault(day, set()).add((is_home, opponent, own, other))
    letters = []
    for day, games in sorted((d, g) for d, g in days.items() if d < before)[-5:]:
        if len(games) != 1:
            continue
        game = next(iter(games))
        # Don't count two feeds' adjacent date aliases as two appearances.
        if any(game in days.get(day + timedelta(days=offset), ()) for offset in (-1, 1)):
            continue
        _, _, own, other = game
        letters.append("S" if own > other else "N" if own < other else "U")
    return "".join(letters)


def attach(tip):
    """Snapshot before rendering and persisting; never reads on settlement."""
    from netrattler_premium_live_bridge import _split_match
    from netrattler_stats_match_cards import _sb, requests
    from netrattler_strict_delivery import _regular_kickoff

    row = dict(tip)
    row[HOME_FORM] = row[AWAY_FORM] = ""
    try:
        from zoneinfo import ZoneInfo
        home, away = _split_match(row.get("match"))
        _, kickoff = _regular_kickoff(row)
        day = kickoff.astimezone(ZoneInfo("Europe/Zurich")).date()
        url, headers = _sb()
        if not url or not url.endswith("/rest/v1/netrattler_match_cards") or set(_exact_team_names(home)) & set(_exact_team_names(away)):
            return row

        def quoted(name):
            return '"' + name.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'

        filters = ",".join(f"{field}.eq.{quoted(team)}" for field in ("home_team", "away_team")
                           for team in (*_exact_team_names(home), *_exact_team_names(away)))
        response = requests.get(url.rsplit("/", 1)[0] + "/match_results",
                                headers=headers, timeout=(2, 3), params={
            "select": "match_date,home_team,away_team,home_score,away_score,status",
            "status": "eq.finished", "or": "(" + filters + ")",
            "and": f"(match_date.gte.{day - timedelta(days=120)},match_date.lte.{day})",
            "order": "match_date.desc", "limit": "100",
        })
        if response.ok:
            rows = response.json()
            if isinstance(rows, list):
                row[HOME_FORM] = snapshot(rows, home, day)
                row[AWAY_FORM] = snapshot(rows, away, day)
    except (requests.RequestException, AttributeError, TypeError, ValueError):
        pass
    return row
