"""Reject the proven malformed OpenFootball World Cup date-prefixed team labels."""
import re
from datetime import date

MONTHS = {name.casefold(): i for i, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"), 1)}
_MONTH_PATTERN = "|".join(MONTHS)
_BAD_TEAM = re.compile(r"^\s*(?:0?[1-9]|[12][0-9]|3[01])\s+(?:" + _MONTH_PATTERN + r")\s+\S", re.I)
WORLDCUP_SOURCE = "github:openfootball/worldcup"


def malformed_worldcup_result(row):
    return (isinstance(row, dict)
            and str(row.get("source") or "").strip().casefold() == WORLDCUP_SOURCE
            and any(_BAD_TEAM.match(str(row.get(key) or ""))
                    for key in ("home_team","away_team")))


def worldcup_path_year(path, target_year):
    """File-level exact year, never a year found in arbitrary file content."""
    years = set(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", str(path)))
    return str(target_year) if years == {str(target_year)} else None


def worldcup_dated_score(line, source_year, target_date):
    """Accept only an explicit calendar day on the score line itself."""
    if source_year != str(target_date)[:4]:
        return None
    # Native Football.TXT may use full month names before either day or team.
    # Explicit ISO dates must agree with the file year and target day as well.
    iso = re.match(r"^\s*(\d{4}-\d{2}-\d{2})\s+(.+)$", line)
    if iso:
        return iso.group(2) if iso.group(1) == target_date else None
    m = re.match(r"^\s*(\d{1,2})\s+(" + _MONTH_PATTERN + r")\b(?:\s+((?:19|20)\d{2}))?\s+(.+)$", line, re.I)
    if not m:
        return None
    day, month, declared, score = m.groups()
    if declared and declared != source_year:
        return None
    try:
        actual = date(int(source_year), MONTHS[month.casefold()], int(day)).isoformat()
    except ValueError:
        return None
    return score if actual == target_date else None
