"""Narrow, human-reviewed historical score facts. Never query or add unreviewed archive rows."""

from datetime import datetime, date, timezone
from zoneinfo import ZoneInfo
import json
import re

FIELD = "reviewed_h2h_v1"
FIELD_V2 = "reviewed_h2h_v2"
ZURICH = ZoneInfo("Europe/Zurich")
_ALIASES = {
    "ascoli": "ascoli", "ascoli calcio 1898": "ascoli",
    "ascoli calcio 1898 fc": "ascoli", "ascoli calcio": "ascoli",
    "juve stabia": "juve_stabia", "ss juve stabia": "juve_stabia",
    "s s juve stabia": "juve_stabia",
    "vissel kobe": "vissel_kobe", "shimizu s pulse": "shimizu_spulse",
    "stevenage": "stevenage", "stevenage fc": "stevenage",
    "gillingham": "gillingham", "gillingham fc": "gillingham",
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


# Append-only reviewed samples, anchored to an exact current fixture and
# sporting competition. These are individual public match facts, not copied
# tables, inferred from counters, or a claim of exhaustive H2H coverage.
_CUP_SAMPLES = {
    ("vissel_kobe", "shimizu_spulse", "japan cup", "2026-12-09T10:00:00+00:00"): (
        "Emperor's Cup", "JFA",
        "https://www.s-pulse.co.jp/english/result/2026120901",
        (("2019-12-21", "vissel_kobe", "shimizu_spulse", 3, 1,
          "https://www.jfa.jp/eng/news/00024002/",
          "https://www.jfa.jp/match/emperorscup_2019/schedule_result/pdf/Tournament_eng.pdf"),),
    ),
    ("stevenage", "gillingham", "england efl trophy", "2026-12-08T19:00:00+00:00"): (
        "EFL Trophy", "Stevenage Football Archive",
        "https://www.11v11.com/matches/stevenage-v-gillingham-08-december-2026-396567/",
        (("2024-11-12", "stevenage", "gillingham", 1, 1,
          "https://www.stevenagefootballarchive.co.uk/matchdetails.php?id=1475",
          "https://www.youtube.com/watch?v=EE1jUzV4xH0"),
         ("2014-09-02", "stevenage", "gillingham", 0, 1,
          "https://www.stevenagefootballarchive.co.uk/matchdetails.php?id=451",
          "https://www.11v11.com/teams/stevenage/tab/opposingTeams/opposition/Gillingham/")),
    ),
}


def _club(value):
    key = _key(value)
    return _ALIASES.get(key, key)


def _identity(tip):
    teams = re.split(r"\s+vs\s+", str(tip.get("match", "")), flags=re.I)
    kickoff = _kickoff(tip)
    league = _key(tip.get("league"))
    if len(teams) != 2 or kickoff is None or not league:
        return None
    h, a = (_club(x) for x in teams)
    if not h or not a or h == a:
        return None
    return h, a, league, kickoff.isoformat()


def _cup_proof(identity):
    if identity not in _CUP_SAMPLES:
        return None
    competition, source, anchor, games = _CUP_SAMPLES[identity]
    cutoff = datetime.fromisoformat(identity[3]).astimezone(ZURICH).date()
    days = [date.fromisoformat(row[0]) for row in games]
    if (not 1 <= len(days) <= 3 or days != sorted(set(days), reverse=True)
            or any(day >= cutoff for day in days)):
        return None
    for _, h, a, hg, ag, url, confirm in games:
        if ({h, a} != set(identity[:2]) or h == a
                or any(type(g) is not int or not 0 <= g <= 50 for g in (hg, ag))
                or not url.startswith(("https://www.jfa.jp/",
                                      "https://www.stevenagefootballarchive.co.uk/"))
                or not confirm.startswith("https://")):
            return None
    return dict(fixture=identity, source=source, competition=competition,
                fixture_anchor=anchor, games=games)


def _unavailable_proof(identity):
    return {"fixture": identity, "status": "unavailable"}


def unavailable(tip, home, away):
    identity = _identity(tip)
    return (identity is not None and (_club(home), _club(away)) == identity[:2]
            and tip.get(FIELD_V2) == _serialize(_unavailable_proof(identity)))


def _serialize(proof):
    return json.dumps(proof, separators=(",", ":"), ensure_ascii=True)


def attach(tip):
    """Snapshot only vetted data before transport; remove any caller-forged scalar."""
    result = dict(tip)
    result.pop(FIELD, None)
    result.pop(FIELD_V2, None)
    proof = _proof(result)
    if proof is not None:
        result[FIELD] = _serialize(proof)
    else:
        identity = _identity(result)
        if identity is not None:
            result[FIELD_V2] = _serialize(_cup_proof(identity) or _unavailable_proof(identity))
    return result


def visible(tip, home, away):
    """Only a proven snapshot tied to this exact fixture survives settlement."""
    receipt = tip.get(FIELD)
    if not isinstance(receipt, str) or len(receipt) > 2048:
        identity = _identity(tip)
        if identity is None or (_club(home), _club(away)) != identity[:2]:
            return None
        proof = _cup_proof(identity)
        if proof is None or tip.get(FIELD_V2) != _serialize(proof):
            return None
        rows = []
        for day, h, _, hg, ag, _, _ in proof["games"]:
            if h != identity[0]:
                hg, ag = ag, hg
            rows.append((date.fromisoformat(day).strftime("%d.%m.%Y"), f"{hg}:{ag}"))
        return (f"H2H · {proof['competition'].upper()} · {len(rows)} BELEGT · TEAMREIHENFOLGE WIE OBEN", rows)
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
