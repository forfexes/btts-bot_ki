#!/usr/bin/env python3
"""Targeted result backfill for still-pending tips.

The daily FotMob job only fetches *yesterday* and fills half-time scores for the
first 150 matches.  Tips whose day was missed, or whose HT score was never
fetched, stay pending forever.  This job re-reads the FotMob day feed for every
day that still has pending tips (plus the adjacent days) and fetches half-time
scores only for matches that a pending tip refers to.  Only real reported
scores are written; nothing is estimated.
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

import netrattler_fotmob_results as fr
import netrattler_apifootball_results as apif
import netrattler_rapid_results as rapid

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": SK, "Authorization": f"Bearer {SK}"}
MAX_DAYS = int(os.getenv("BACKFILL_MAX_DAYS", "21"))
MAX_HT = int(os.getenv("BACKFILL_MAX_HT", "400"))
APIF_MAX_DAYS = int(os.getenv("BACKFILL_APIF_MAX_DAYS", "10"))
APIF_LOOKBACK_DAYS = max(1,min(180,int(os.getenv('BACKFILL_APIF_LOOKBACK_DAYS','1'))))
RAPID_MAX_DAYS = int(os.getenv("BACKFILL_RAPID_MAX_DAYS", "1"))  # free plan: 100 requests/MONTH
# Deep window: tips older than MAX_DAYS were never revisited, so their days
# stayed PENDING forever (e.g. 2026-09-01..13 had no stored results at all).
# Each run additionally revisits a rotating slice of older pending days.
DEEP_DAYS = int(os.getenv("BACKFILL_DEEP_DAYS", "120"))
DEEP_MAX_DAYS = int(os.getenv("BACKFILL_DEEP_MAX_DAYS", "8"))
ESPN_FALLBACK = os.getenv("BACKFILL_ESPN", "1").lower() in {"1", "true", "yes", "on"}
ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard"
ESPN_SUMMARY_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/summary"

_STOP = {"fc", "cf", "sc", "ac", "afc", "cd", "ud", "sd", "fk", "sk", "if", "bk", "club", "de", "the"}
_PAIR = re.compile(r"<b>\s*([^<]+?)\s+vs\.?\s+([^<]+?)\s*</b>", re.I)


# Letters that NFKD does not decompose (Polish ł, Nordic ø, ...).
_TRANSLIT = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D",
                           "ß": "ss", "æ": "ae", "Æ": "AE", "ı": "i", "œ": "oe", "Œ": "OE"})


def norm_team(name: Any) -> str:
    t = unicodedata.normalize("NFKD", str(name or "").translate(_TRANSLIT)).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    toks = [x for x in t.split() if x not in _STOP]
    return " ".join(toks)


# Only named, unambiguous editorial short forms. Never generic substring
# matching: "Paris" could be Paris FC or Paris Saint-Germain, and a shared
# "United" does not identify any single football club.
_VERIFIED_TEAM_ALIASES = {
    "wolverhampton": "wolverhampton wanderers",
    "wolves": "wolverhampton wanderers",
    # ESPN's short form "Hapoel Be'er" (stored rows of 2026-10/11, same fixtures as FotMob).
    "hapoel be er": "hapoel beer sheva",
    "hapoel be er sheva": "hapoel beer sheva",
    "hapoel beer": "hapoel beer sheva",
}


def team_match(a: Any, b: Any) -> bool:
    """Conservative club identity match; do not accept a shared generic word.

    The old substring fallback matched e.g. "Paris FC" to "Paris
    Saint-Germain", or "United" to "Manchester United", potentially
    settling a real Telegram pick against the wrong club's score. A data
    gap is preferable to false WIN/LOSS or a fabricated HT settlement.
    """
    x, y = norm_team(a), norm_team(b)
    x = _VERIFIED_TEAM_ALIASES.get(x, x)
    y = _VERIFIED_TEAM_ALIASES.get(y, y)
    if not x or not y:
        return False
    if x == y:
        return True
    # Never collapse reserve/youth/women's squads into the senior club.
    squad = {"ii", "b", "reserves", "reserve", "u17", "u18", "u19", "u20",
             "u21", "u23", "women", "womens", "femenino", "feminino"}
    xt, yt = x.split(), y.split()
    if (set(xt) & squad) != (set(yt) & squad):
        return False
    # Partial club names are NOT verified aliases, even with two matching
    # words: "Boca Juniors" can mean Boca Juniors (Argentina) or Boca Juniors
    # de Cali (Colombia). Full normalized identity is mandatory. Teams that
    # cannot be verified remain PENDING for a canonical-ID source lookup.
    return False


def tip_pair(row: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    match = str(row.get("match") or row.get("fixture") or "")
    # Real bookmaker and builder legs use several explicit fixture separators.
    # Never split on bare hyphens: they occur inside club names.
    parts = re.split(r"\s+(?:vs\.?|v\.?|[-–—])\s+", match, maxsplit=1, flags=re.I)
    if len(parts) == 2 and all(part.strip() for part in parts):
        return parts[0].strip(), parts[1].strip()
    m = _PAIR.search(str(row.get("message_text") or ""))
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return None


_AGE_RE = re.compile(r"\bu[- ]?(17|18|19|20|21|23)\b", re.I)
_WOMEN_RE = re.compile(r"\b(womens?|femenino|feminino|feminine|ladies)\b", re.I)


def category_variant(league: Any, home: str, away: str) -> Optional[Tuple[str, str]]:
    """Feed names of a youth/women fixture ('Arsenal U21', 'Racing Club W').

    Tip feeds name such sides like the senior club and put the category only in
    the league, so the exact-identity match never found their result. Returns
    the suffixed pair, or None when the league names no category or the team
    names already carry one."""
    league = str(league or "")
    if any(_AGE_RE.search(n) or _WOMEN_RE.search(n) or re.search(r"\sW$", n) for n in (home, away)):
        return None
    age = _AGE_RE.search(league)
    if age:
        return f"{home} U{age.group(1)}", f"{away} U{age.group(1)}"
    if _WOMEN_RE.search(league):
        return f"{home} W", f"{away} W"
    return None


def tip_day(row: Dict[str, Any]) -> Optional[str]:
    explicit = row.get("date") or row.get("match_date")
    if explicit:
        return str(explicit)[:10]
    m = re.search(r"(20\d\d-\d\d-\d\d)", str(row.get("tip_id") or ""))
    if m:
        return m.group(1)
    c = str(row.get("created_at") or "")
    return c[:10] if len(c) >= 10 else None


class QuotaThrottled(RuntimeError):
    """Supabase antwortet dauerhaft mit 402/429 (Quota-Drosselung) - kein Code-Fehler."""


def _get_retry(url: str, params: Dict[str, str], tries: int = 3) -> Any:
    """GET mit Backoff bei 402/429/5xx. Gibt das Response-Objekt zurueck oder wirft QuotaThrottled."""
    last = None
    for i in range(tries):
        r = requests.get(url, headers=H, timeout=40, params=params)
        if r.status_code not in (402, 429, 500, 502, 503, 504):
            r.raise_for_status()
            return r
        last = r.status_code
        time.sleep(2 * (i + 1))
    raise QuotaThrottled(f"HTTP {last} nach {tries} Versuchen: {url.rsplit('/', 1)[-1]}")


def _all_pages(table: str, params: Dict[str, str], page: int = 1000, max_pages: int = 30) -> List[Dict[str, Any]]:
    """Supabase liefert hoechstens 1000 Zeilen je Antwort, auch bei groesserem limit.

    Ohne Blaettern sah der Nachtrag von den aelteren offenen Tipps nur eine zufaellige
    Teilmenge (2026-12-13: ~2900 offen, 1000 gelesen), viele Spieltage nie."""
    out: List[Dict[str, Any]] = []
    for n in range(max_pages):
        data = _get_retry(f"{SB}/rest/v1/{table}", {
            **params, "order": "tip_id.asc", "limit": str(page), "offset": str(n * page)}).json()
        if not isinstance(data, list):
            raise RuntimeError("Invalid pending-tip response")
        out.extend(data)
        if len(data) < page:
            return out
    raise RuntimeError("Incomplete pending backfill read")


def pending_tips(since_days: int = None, until_days: float = None) -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=MAX_DAYS if since_days is None else since_days)).isoformat()
    until = (now - (timedelta(hours=6) if until_days is None else timedelta(days=until_days))).isoformat()
    tips = _all_pages("tips", {
        "select": "tip_id,market,match,league,date,builder_legs,message_text,created_at", "status": "eq.pending",
        "created_at": f"gte.{since}", "and": f"(created_at.lte.{until})"})
    # Builders are stored separately; include all published legs and their own dates.
    builders = _all_pages("netrattler_builder_picks", {
        "select": "tip_id,match_date,legs,created_at", "status": "eq.pending",
        "telegram_msg_id": "not.is.null", "created_at": f"gte.{since}",
        "and": f"(created_at.lte.{until})"})
    return tips + builders


def plan(tips: List[Dict[str, Any]], offsets=(0, 1, -1)):
    """Return {day: [(home, away, needs_ht)]} for the requested day offsets."""
    by_day: Dict[str, List[Tuple[str, str, bool]]] = {}
    expanded = []
    for t in tips:
        legs = t.get("legs") or t.get("builder_legs")
        if isinstance(legs, list) and legs:
            for leg in legs:
                if isinstance(leg, dict):
                    expanded.append({**t, **leg})
        else:
            expanded.append(t)
    for t in expanded:
        pair, d = tip_pair(t), tip_day(t)
        if not pair or not d:
            continue
        needs_ht = str(t.get("market") or "").endswith("_ht")
        try:
            base = datetime.fromisoformat(d).date()
        except ValueError:
            continue
        variant = category_variant(t.get("league"), *pair)
        for off in offsets:
            wanted = by_day.setdefault((base + timedelta(days=off)).isoformat(), [])
            wanted.append((pair[0], pair[1], needs_ht))
            if variant:  # additional only; settlement still enforces the category
                wanted.append((variant[0], variant[1], needs_ht))
    return by_day


def select_rows(rows: List[Dict[str, Any]], wanted: List[Tuple[str, str, bool]]):
    """Select exact official fixtures; reject ambiguous duplicate match events.

    A finished fixture must have an unambiguous opponent pair AND a unique
    source event on that calendar day. If a feed contains two separate games
    with the same club names, neither can safely settle a tip by name alone.
    """
    candidates = []
    for row in rows:
        needs = [
            bool(ht) for h, a, ht in wanted
            if team_match(h, row.get("home_team"))
            and team_match(a, row.get("away_team"))
        ]
        if needs:
            candidates.append((row, any(needs)))
    groups: Dict[Tuple[str, str], List[Tuple[Dict[str, Any], bool]]] = {}
    for row, need in candidates:
        key = norm_team(row.get("home_team")), norm_team(row.get("away_team"))
        groups.setdefault(key, []).append((row, need))
    out = []
    for group in groups.values():
        if len(group) > 1:
            signatures = {
                (str(row.get("event_id") or ""), str(row.get("home_score")),
                 str(row.get("away_score")))
                for row, _ in group
            }
            # Distinct event identifiers OR conflicting full-time scores
            # must never be silently collapsed into a fictitious settlement.
            if len(signatures) != 1 or not next(iter(signatures))[0]:
                continue
        # Identical feed duplicates count as one real fixture and inherit the
        # strongest halftime-evidence requirement across pending tips.
        chosen = group[0][0]
        # Multiple native HT observations may disagree even when FT and ID agree.
        # Keep the FT receipt, but never silently select a conflicting HT score.
        halves = {(row.get("ht_home"), row.get("ht_away")) for row, _ in group
                  if _valid_ht((row.get("ht_home"), row.get("ht_away")), row)}
        if len(halves) > 1:
            chosen = dict(chosen)
            chosen.pop("ht_home", None)
            chosen.pop("ht_away", None)
            chosen["_conflicting_ht"] = True
        out.append((chosen, any(need for _, need in group)))
    return out


def rotation_slot(now: Optional[datetime] = None) -> int:
    """Rotation counter that advances every hour (each settlement run gets a new slice)."""
    now = now or datetime.now(timezone.utc)
    return now.date().toordinal() * 24 + now.hour


def own_day_pairs(tips: List[Dict[str, Any]]) -> Dict[str, Set[Tuple[str, str]]]:
    """{day: {(home, away)}} only for the tip's own match day (no adjacent days)."""
    out: Dict[str, Set[Tuple[str, str]]] = {}
    for t in tips:
        legs = t.get("legs") or t.get("builder_legs")
        items = [{**t, **l} for l in legs if isinstance(l, dict)] if isinstance(legs, list) and legs else [t]
        for item in items:
            pair, d = tip_pair(item), tip_day(item)
            if pair and d:
                out.setdefault(d, set()).add(pair)
    return out


def rapid_candidate_days(own: Dict[str, Set[Tuple[str, str]]], found: List[Dict[str, Any]],
                         today, window: int = 3) -> List[str]:
    """Recent real match days that still have a fixture without any result.

    The single RapidAPI request per run must not be spent on an adjacent day
    (D-1/D+1) on which the pending fixture was never played.
    """
    lo = (today - timedelta(days=window)).isoformat()
    return sorted(d for d, pairs in own.items()
                  if lo <= d < today.isoformat()
                  and any(not select_rows(found, [(h, a, False)]) for h, a in pairs))


def rotate_days(days: List[str], limit: int, ordinal: int) -> List[str]:
    """Deterministic rotating slice so unresolvable days cannot starve others."""
    days = sorted(set(days))
    if limit <= 0 or not days:
        return []
    if len(days) <= limit:
        return days
    start = (ordinal * limit) % len(days)
    return [days[(start + i) % len(days)] for i in range(limit)]


def _goal_count(value):
    if type(value) is int and value >= 0:
        return value
    if type(value) is float and value >= 0 and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        return int(value)
    return None


def _valid_ht(ht, row):
    return (isinstance(ht, (list, tuple)) and len(ht) == 2
            and all(type(n) is int and n >= 0 for n in ht)
            and all(type(f) is int and h <= f for h, f in
                    zip(ht, (row.get("home_score"), row.get("away_score")))))


def _espn_first_period(side):
    """Read explicit first-period goals; never derive them from the final score."""
    lines = side.get("linescores")
    if not isinstance(lines, list) or len(lines) < 2:
        return None
    if not all(isinstance(entry, dict) for entry in lines[:2]):
        return None
    # Native ESPN ordered linescores put first and second periods first. If
    # explicit period markers are supplied they must agree with that ordering.
    for idx, entry in enumerate(lines[:2], 1):
        if "period" in entry and _goal_count(entry["period"]) != idx:
            return None
    observations = [_goal_count(lines[0][key]) for key in ("value", "displayValue")
                    if key in lines[0]]
    return observations[0] if observations and None not in observations and len(set(observations)) == 1 else None


def parse_espn_payload(payload: Any, day: str) -> List[Dict[str, Any]]:
    """Completed ESPN fixtures; include half-time only when explicitly reported."""
    out: List[Dict[str, Any]] = []
    if not isinstance(payload, dict):
        return out
    for ev in payload.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0] or {}
        if not ((comp.get("status") or {}).get("type") or {}).get("completed"):
            continue
        sides = {c.get("homeAway"): c for c in comp.get("competitors") or [] if isinstance(c, dict)}
        h, a = sides.get("home") or {}, sides.get("away") or {}
        try:
            hs, as_ = int(h.get("score")), int(a.get("score"))
        except (TypeError, ValueError):
            continue
        ev_id = str(comp.get("id") or ev.get("id") or "")
        hn = (h.get("team") or {}).get("displayName") or ""
        an = (a.get("team") or {}).get("displayName") or ""
        if not ev_id or not hn or not an:
            continue
        row = {"source": "espn", "event_id": ev_id, "match_date": day, "home_team": hn,
               "away_team": an, "home_score": hs, "away_score": as_,
               "league": ((ev.get("season") or {}).get("slug") or ""), "country": "",
               "status": "finished"}
        ht = (_espn_first_period(h), _espn_first_period(a))
        if len(comp.get("competitors") or []) == 2 and _valid_ht(ht, row):
            row["ht_home"], row["ht_away"] = ht
        out.append(row)
    return out


def espn_day(day: str) -> List[Dict[str, Any]]:
    try:
        r = requests.get(ESPN_URL, params={"dates": day.replace("-", ""), "limit": "1000"},
                         headers=fr.HEADERS, timeout=25)
        return parse_espn_payload(r.json() if r.ok else None, day)
    except Exception:
        return []


def _same_score_fixture(left, right):
    return (left.get("match_date") == right.get("match_date")
            and team_match(left.get("home_team"), right.get("home_team"))
            and team_match(left.get("away_team"), right.get("away_team"))
            and (left.get("home_score"), left.get("away_score")) ==
                (right.get("home_score"), right.get("away_score")))


def espn_ht_detail(row):
    """Try the already-supported free ESPN summary using only its native event ID."""
    if row.get("source") != "espn" or not re.fullmatch(r"[0-9]+", str(row.get("event_id") or "")):
        return None
    try:
        r = requests.get(ESPN_SUMMARY_URL, params={"event": row["event_id"]},
                         headers=fr.HEADERS, timeout=15)
        header = r.json().get("header") if r.ok else None
        if not isinstance(header, dict):
            return None
        # Both header and its sole competition must identify the requested event.
        comps = header.get("competitions") or []
        if len(comps) != 1 or str(comps[0].get("id") or "") != str(row["event_id"]):
            return None
        if header.get("id") is not None and str(header["id"]) != str(row["event_id"]):
            return None
        candidates = parse_espn_payload({"events": [header]}, row["match_date"])
        if len(candidates) != 1 or not _same_score_fixture(row, candidates[0]):
            return None
        ht = (candidates[0].get("ht_home"), candidates[0].get("ht_away"))
        return ht if _valid_ht(ht, row) else None
    except Exception:
        return None


def paid_ht_match(row, free_rows):
    """Use paid HT only as additional evidence for a unique, agreeing free fixture."""
    if not _valid_ht((row.get("ht_home"), row.get("ht_away")), row):
        return False
    matching = select_rows(free_rows, [(row.get("home_team"), row.get("away_team"), True)])
    return len(matching) == 1 and _same_score_fixture(matching[0][0], row)


def parse_stored(table: str, items: Any, day: str) -> List[Dict[str, Any]]:
    """Finished matches already stored by our own collectors (both keep full-time games only)."""
    out: List[Dict[str, Any]] = []
    sap = table == "sapiai_match"
    for m in items if isinstance(items, list) else []:
        ev = m.get("fixture_id" if sap else "match_id")
        hs = m.get("home_score" if sap else "home_goals")
        aw = m.get("away_score" if sap else "away_goals")
        if ev is None or hs is None or aw is None or not m.get("home_team") or not m.get("away_team"):
            continue
        out.append({"source": "sportapiai" if sap else "footballdata_io", "event_id": str(ev),
                    "match_date": day, "home_team": m["home_team"], "away_team": m["away_team"],
                    "home_score": int(hs), "away_score": int(aw),
                    "ht_home": m.get("ht_home"), "ht_away": m.get("ht_away"),
                    "league": m.get("league") or "", "country": "", "status": "finished"})
    return out


STORED_TABLES = ("sapiai_match", "fdio_match_stats")


def stored_day(table: str, day: str) -> List[Dict[str, Any]]:
    """DB read only (no provider quota). A failed read just leaves the tips pending."""
    next_day = (datetime.fromisoformat(day).date() + timedelta(days=1)).isoformat()
    cols = ("fixture_id,league,home_team,away_team,home_score,away_score" if table == "sapiai_match"
            else "match_id,league,home_team,away_team,home_goals,away_goals,ht_home,ht_away")
    try:
        r = requests.get(f"{SB}/rest/v1/{table}", headers=H, timeout=30, params={
            "select": cols, "and": f"(match_date.gte.{day},match_date.lt.{next_day})", "limit": "1000"})
        return parse_stored(table, r.json() if r.ok else None, day)
    except Exception:
        return []


def unmatched(rows, wanted):
    """Wanted (home, away, ht) pairs for which no row matched."""
    return [w for w in wanted if not select_rows(rows, [w])]


def reserve_wanted(day, gaps, actual_days, known_by_day, today):
    """A D +/- 1 search is useful only while at least one actual tip date lacks FT.

    Never spend reserve on a neighbouring date just because the actual fixture
    was not repeated there. Keep the original adjacent-day fallback for genuinely
    unresolved fixtures, including repeated pairs with different actual dates.
    """
    date = datetime.fromisoformat(day).date()
    relevant = [(date + timedelta(days=off)).isoformat() for off in (-1, 0, 1)]
    return [w for w in gaps if any(
        d < today and w in actual_days.get(d, [])
        and not select_rows(known_by_day.get(d, []), [w])
        for d in relevant)]


def run() -> Dict[str, int]:
    stats = {"days": 0, "matched": 0, "ht": 0, "saved": 0}
    if not SB or not SK:
        return stats
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        recent = pending_tips()
        by_day = plan(recent)
        own = own_day_pairs(recent)
        deep = pending_tips(DEEP_DAYS, MAX_DAYS) if DEEP_MAX_DAYS > 0 and DEEP_DAYS > MAX_DAYS else []
        deep_by_day = plan(deep) if deep else {}
        actual_days = plan(recent + deep, offsets=(0,))
    except QuotaThrottled as exc:
        print(f"WARN pending backfill uebersprungen (Supabase-Quota): {exc}")
        stats["quota_throttled"] = str(exc)
        return stats
    # Hourly slot, not the calendar day: settlement runs 2-4x per day and a daily
    # ordinal re-scanned the same 20 days in every run (2026-12-04: 3x identical).
    deep_pick = rotate_days([d for d in deep_by_day if d not in by_day], DEEP_MAX_DAYS,
                            rotation_slot())
    for d in deep_pick:
        by_day[d] = deep_by_day[d]
    for d in set(deep_by_day) & set(by_day):
        if d not in deep_pick:
            by_day[d] = by_day[d] + deep_by_day[d]
    stats["deep_days"] = deep_pick
    ht_budget = MAX_HT
    apif_budget = APIF_MAX_DAYS
    paid_since = (datetime.fromisoformat(today).date() - timedelta(days=APIF_LOOKBACK_DAYS)).isoformat()
    gaps_by_day = {}
    known_by_day = {}
    espn_ht_gaps = {}
    found_all: List[Dict[str, Any]] = []
    for day in sorted(by_day):
        if day >= today:
            continue
        payload = None
        compact = day.replace("-", "")
        for url, params in (("https://www.fotmob.com/api/data/matches", {"date": compact}),
                            ("https://www.fotmob.com/api/matches", {"date": compact})):
            payload = fr._fetch_json(url, params)
            if isinstance(payload, dict) and (payload.get("leagues") or payload.get("matches")):
                break
        rows = fr.parse_daily_payload(payload, day)
        stats["days"] += 1
        hits = select_rows(rows, by_day[day])
        rest = unmatched(rows, by_day[day])
        for table in STORED_TABLES:  # free: our own collected results, before any provider quota
            if not rest:
                break
            extra = select_rows(stored_day(table, day), rest)
            stats["stored"] = stats.get("stored", 0) + len(extra)
            hits = hits + extra
            rest = unmatched([r for r, _ in hits], rest)
        if rest and ESPN_FALLBACK:
            extra = select_rows(espn_day(day), rest)
            stats["espn"] = stats.get("espn", 0) + len(extra)
            hits = hits + extra
            rest = unmatched([r for r, _ in hits], rest)
            time.sleep(0.5)
        gaps_by_day[day] = rest
        known_by_day[day] = [r for r, _ in hits]
        found_all.extend(known_by_day[day])
        save = []
        for row, need_ht in hits:
            row = dict(row)
            ht_conflict = row.pop("_conflicting_ht", False)
            if ht_conflict:
                stats["ht_conflicts_held"] = stats.get("ht_conflicts_held", 0) + 1
            if not _valid_ht((row.get("ht_home"), row.get("ht_away")), row):
                row.pop("ht_home", None)
                row.pop("ht_away", None)  # never overwrite a stored HT score with null
            # FotMob match details are keyed by FotMob IDs only. An ESPN /
            # API-Football / RapidAPI event id would fetch a DIFFERENT match.
            if need_ht and not ht_conflict and ht_budget > 0 and row.get("source") == "fotmob" and "ht_home" not in row:
                ht_budget -= 1
                ht = fr.fetch_halftime(row.get("event_id"))
                if _valid_ht(ht, row):
                    row["ht_home"], row["ht_away"] = ht
                    stats["ht"] += 1
                time.sleep(0.15)
            if need_ht and not ht_conflict and row.get("source") == "espn" and "ht_home" not in row:
                # Older/adjacent-date ESPN rows are already serviced by the
                # dedicated free HT backfill. Only reserve-eligible own dates
                # get a summary attempt here, sharing the existing HT cap.
                actual_ht = select_rows([row], [w for w in actual_days.get(day, []) if w[2]])
                if ht_budget > 0 and apif_budget > 0 and day >= paid_since and actual_ht:
                    ht_budget -= 1
                    ht = espn_ht_detail(row)
                    if _valid_ht(ht, row):
                        row["ht_home"], row["ht_away"] = ht
                        stats["ht"] += 1
                    else:
                        # Only after the free summary was tried. Only real
                        # tip dates, not adjacent-date probes, can spend on HT.
                        espn_ht_gaps.setdefault(day, []).append(row)
                        # Defer persistence until the paid check (if admitted)
                        # so a known disagreement cannot be published as FT.
                        time.sleep(0.15)
                        continue
                    time.sleep(0.15)
            save.append(row)
        known_by_day[day] = save + espn_ht_gaps.get(day, [])
        stats["matched"] += len(save)
        stats["saved"] += fr.persist(save)
        time.sleep(0.3)
    # Quota-limited free source, before spending API-Football reserve. Only
    # actual match days with remaining gaps are eligible.
    today_date = datetime.now(timezone.utc).date()
    candidates = rapid_candidate_days(own, found_all, today_date)
    for day in rotate_days(candidates, RAPID_MAX_DAYS, rotation_slot()):
        # Rapid supplies FT only; it cannot fill a missing HT result. Do not
        # let an FT-only match suppress the reserve for a required HT score.
        day_gaps = gaps_by_day.get(day, [])
        wanted = [w for w in day_gaps if (w[0], w[1]) in own[day]
                  and not any(ht and team_match(w[0], h) and team_match(w[1], a)
                              for h, a, ht in day_gaps)]
        if not wanted:
            continue
        rows = rapid.fetch_day(day)
        extra = select_rows(rows, wanted)
        known_by_day[day].extend(r for r, _ in extra)
        gaps_by_day[day] = unmatched([r for r, _ in extra], gaps_by_day[day])
        stats["rapid"] = stats.get("rapid", 0) + len(extra)
        stats["rapid_day"], stats["rapid_rows"] = day, len(rows)
        save = []
        for row, _ in extra:
            row = dict(row)
            row.pop("_conflicting_ht", None)
            if row.get("ht_home") is None or row.get("ht_away") is None:
                row.pop("ht_home", None)
                row.pop("ht_away", None)
            save.append(row)
        stats["matched"] += len(save)
        stats["saved"] += fr.persist(save)
    # API-Football is a reserve, not a daily consumption target. All enabled
    # free score sources above have had their bounded chance. A verified FT
    # result with unresolved ESPN HT may use reserve only after a free native
    # event summary attempt, and only if the paid FT agrees exactly.
    apif_transport = None
    for day, rest in sorted(gaps_by_day.items()):
        paid_wanted = reserve_wanted(day, rest, actual_days, known_by_day, today)
        missing_espn_ht = espn_ht_gaps.get(day, [])
        ht_wanted = [w for w in actual_days.get(day, []) if w[2]
                     and select_rows(missing_espn_ht, [w])]
        stats["espn_ht_reserve_candidates"] = stats.get("espn_ht_reserve_candidates", 0) + len(set(ht_wanted))
        held_espn = set()
        replaced_espn = set()
        if (paid_wanted or ht_wanted) and apif_budget > 0 and day >= paid_since:
            if apif_transport is None:
                apif_transport = apif.make_transport(apif_budget)
            if not apif_transport.guard.stopped:
                apif_budget -= 1
                paid_rows = apif.fetch_day(day, apif_transport)
                raw = select_rows(paid_rows, paid_wanted + ht_wanted)
                extra = []
                # Hold BOTH sides when a paid check reveals an unambiguous or
                # ambiguous conflicting score for the same provisional fixture.
                for free in missing_espn_ht:
                    same = [r for r in paid_rows if r.get("match_date") == day
                            and team_match(r.get("home_team"), free.get("home_team"))
                            and team_match(r.get("away_team"), free.get("away_team"))]
                    if any(not _same_score_fixture(free, r) for r in same):
                        held_espn.add(free["event_id"])
                        stats["espn_apif_conflict_held"] = stats.get("espn_apif_conflict_held", 0) + 1
                for row, need_ht in raw:
                    match = select_rows(missing_espn_ht, [(row.get("home_team"), row.get("away_team"), True)])
                    if match:
                        free = match[0][0]
                        if free["event_id"] in held_espn or not paid_ht_match(row, missing_espn_ht):
                            continue
                        replaced_espn.add(free["event_id"])
                        stats["apif_ht"] = stats.get("apif_ht", 0) + 1
                    elif not select_rows([row], paid_wanted):
                        continue
                    extra.append((row, need_ht))
                stats["apif"] = stats.get("apif", 0) + len(extra)
                # Keep the existing unique FT anchor for supplemental HT hits.
                known_by_day[day].extend(r for r, _ in extra if select_rows([r], paid_wanted))
                rest = unmatched([r for r, _ in extra], rest)
                save = []
                for row, _ in extra:
                    row = dict(row)
                    row.pop("_conflicting_ht", None)
                    if not _valid_ht((row.get("ht_home"), row.get("ht_away")), row):
                        row.pop("ht_home", None)
                        row.pop("ht_away", None)
                    save.append(row)
                stats["matched"] += len(save)
                stats["saved"] += fr.persist(save)
        # No paid evidence (or guarded transport stopped): retain the exact FT
        # anchor for the existing dedicated free HT job. Never save known
        # conflicts or an FT-only duplicate of a successful paid HT receipt.
        deferred = [r for r in missing_espn_ht
                    if r["event_id"] not in held_espn | replaced_espn]
        if deferred:
            stats["matched"] += len(deferred)
            stats["saved"] += fr.persist(deferred)
        stats.setdefault("unmatched", []).extend(f"{day} {h} vs {a}" for h, a, _ in rest[:6])
    print(f"Pending result backfill: {stats}")
    try:
        requests.post(f"{SB}/rest/v1/netrattler_card_diag", timeout=20,
                      json={"info": {"probe": "pending_backfill", "stats": stats, "apif_key": bool(apif._key()),
                                     "pending": sum(len(v) for v in by_day.values()), "days": sorted(by_day)[:25]}},
                      headers={**H, "Content-Type": "application/json"})
    except Exception:
        pass
    return stats


if __name__ == "__main__":
    run()

