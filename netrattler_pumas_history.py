"""Conservative alias handling for the proven Liga MX Pumas history duplicates."""
import re
from collections import defaultdict

_MEX = {"mex", "liga mx", "mexico liga mx", "mexico - liga mx"}
_PUMAS = {"unam pumas", "u.n.a.m.- pumas"}


def _label(value):
    return " ".join(str(value or "").casefold().split())


def pumas_identity(row):
    """Only senior Liga MX and the two observed UNAM spellings qualify."""
    division = _label(row.get("division") or row.get("league"))
    if division not in _MEX:
        return None
    h, a = (_label(row.get(f"{side}_team")) for side in ("home", "away"))
    day = str(row.get("match_date") or "")[:10]
    if not h or not a or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        return None
    if (h in _PUMAS) == (a in _PUMAS):
        return None
    # Opponent punctuation is not an alias: use only the same spelling.
    return day, "unam pumas" if h in _PUMAS else h, "unam pumas" if a in _PUMAS else a


def _score(row, home, away):
    vals = row.get(home), row.get(away)
    if all(type(v) is int and v >= 0 for v in vals):
        return vals
    return None


def dedupe_pumas_history(rows):
    """Collapse agreeing observations; never select a winner for conflicting scores."""
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        key = pumas_identity(row)
        if key is not None:
            groups[key].append((i, row))
    omit = set()
    duplicates = conflicts = 0
    for observations in groups.values():
        if len(observations) < 2:
            continue
        ft_scores = {
            _score(row, "ft_home", "ft_away") if "ft_home" in row else _score(row, "home_score", "away_score")
            for _, row in observations
        }
        ht_values = [
            {row[field] for _, row in observations if type(row.get(field)) is int and row[field] >= 0}
            for field in ("ht_home", "ht_away")
        ]
        if len(ft_scores) != 1 or None in ft_scores or any(len(values) > 1 for values in ht_values):
            conflicts += 1
            omit.update(i for i, _ in observations)
            continue
        keep, _ = max(observations, key=lambda pair: (
            _score(pair[1], "ht_home", "ht_away") is not None,
            "unam pumas" in (_label(pair[1].get("home_team")), _label(pair[1].get("away_team"))),
            -pair[0],
        ))
        omit.update(i for i, _ in observations if i != keep)
        duplicates += len(observations) - 1
    return [row for i, row in enumerate(rows) if i not in omit], duplicates, conflicts
