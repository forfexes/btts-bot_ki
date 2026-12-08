"""Narrow, human-reviewed historical score facts. Never query or add unreviewed archive rows."""

from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
import json
import re

FIELD = "reviewed_h2h_v1"
ZURICH = ZoneInfo("Europe/Zurich")
_ALIASES = {
    "ascoli": "ascoli", "ascoli calcio 1898": "ascoli",
    "ascoli calcio 1898 fc": "ascoli", "ascoli calcio": "ascoli",
    "juve stabia": "juve_stabia", "ss juve stabia": "juve_stabia",
    "s s juve stabia": "juve_stabia",
}
# Exact current fixture anchors this manually reviewed Serie B sample.
# It is not an all-competition head-to-head history.
_FIXTURE = ("ascoli", "juve_stabia", "italy serie b", "2026-12-08T16:15:00+00:00")
_ROWS = (
    ("2020-02-07", "ascoli", "juve_stabia", 2, 2,
     "https://www.legab.it/news/epopea-del-primo-gol-di-provedel-con-la-juve-stabia",
     "https://www.ansa.it/marche/notizie/2020/02/07/serie-b-ascoli-juve-stabia-2-2_b5db7db9-f886-4b88-be0b-10b39afed9e2.html"),
    ("2019-09-21", "juve_stabia", "ascoli", 1, 5,
     "https://www.legab.it/seriebkt/ultime-news/ascoli-benevento-i-precedenti", ""),
    ("2013-03-16", "juve_stabia", "ascoli", 1, 1,
     "https://www.gazzetta.it/Calcio/Squadre/SerieB/2013-03-16/sassuolo-92506670483.shtml",
     "https://www.ascolicalcio1898.it/wp-content/uploads/2026/12/Opta-Preview-16-Ascoli-Juve-Stabia.pdf#page=4"),
)
_LABEL = "H2H BELEGT · SERIE B · TEAMREIHENFOLGE WIE OBEN"


def _key(value):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).split())


def _kickoff(tip):
    values = set()
    for field in ("commence_time","kickoff_utc","_kickoff","kickoff","starts","time_utc","time"):
        try:
            stamp = datetime.fromisoformat(str(tip.get(field) or "").strip().replace("Z", "+00:00"))
            if stamp.utcoffset() is not None:
                values.add(stamp.astimezone(timezone.utc))
        except (ValueError, TypeError, OverflowError):
            continue
    return next(iter(values)) if len(values) == 1 else None


def _proof(tip, *, legacy=False):
    teams = re.split(r"\s+vs\s+", str(tip.get("match","")), flags=re.I)
    if len(teams) != 2:
        return None
    kickoff = _kickoff(tip)
    if kickoff is None:
        return None
    identity = (*(_ALIASES.get(_key(t)) for t in teams), _key(tip.get("league")), kickoff.isoformat())
    if identity != _FIXTURE:
        return None
    cutoff = kickoff.astimezone(ZURICH).date()
    games = _ROWS[:2] if legacy else _ROWS
    for day, h, a, hg, ag, source, confirmation in games:
        if (date.fromisoformat(day) >= cutoff or {h,a} != set(_FIXTURE[:2])
                or any(type(g) is not int or not 0 <= g <= 50 for g in (hg,ag))
                or not source.startswith(("https://www.legab.it/", "https://www.gazzetta.it/"))):
            return None
    source = "Lega B" if legacy else "Lega B / La Gazzetta dello Sport"
    return {"fixture": identity, "source": source, "competition": "Serie B", "games": games}


def _serialize(proof):
    return json.dumps(proof, separators=(",", ":"), ensure_ascii=True)


def attach(tip):
    """Snapshot only vetted data before transport; remove any caller-forged scalar."""
    result = dict(tip)
    result.pop(FIELD, None)
    proof = _proof(result)
    if proof is not None:
        result[FIELD] = _serialize(proof)
    return result


def visible(tip, home, away):
    """Only a proven snapshot tied to this exact fixture survives settlement."""
    receipt = tip.get(FIELD)
    if not isinstance(receipt, str) or len(receipt) > 2048:
        return None
    proof = _proof(tip)
    if proof is None:
        return None
    if receipt != _serialize(proof):
        # The earlier published card deliberately keeps its exact two-row proof.
        proof = _proof(tip, legacy=True)
        if proof is None or receipt != _serialize(proof):
            return None
    orientation = (_ALIASES.get(_key(home)), _ALIASES.get(_key(away)))
    if orientation != _FIXTURE[:2]:
        return None
    rows = []
    for day,h,a,hg,ag,source,confirmation in proof["games"]:
        if h != orientation[0]:
            hg,ag = ag,hg
        rows.append((date.fromisoformat(day).strftime("%d.%m.%Y"),f"{hg}:{ag}"))
    return _LABEL, rows
