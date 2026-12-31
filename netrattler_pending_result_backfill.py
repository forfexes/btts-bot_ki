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


def plan(tips: List[Dict[str, Any]]):
    """Return {day: [(home, away, needs_ht)]} including adjacent days."""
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
        for off in (0, 1, -1):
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
        out.append((group[0][0], any(need for _, need in group)))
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


def held_score_conflict(day: str, home: str, away: str,
                        held: List[Tuple[str, Dict[str, Any]]]) -> bool:
    """Match the same ordered pair on the complete D±1 backfill window."""
    try:
        base = datetime.fromisoformat(day).date()
    except (TypeError, ValueError):
        return True
    adjacent = {(base + timedelta(days=offset)).isoformat() for offset in (-1, 0, 1)}
    return any(fetch_day in adjacent and team_match(home, row.get("home_team")) and
               team_match(away, row.get("away_team")) for fetch_day, row in held)


def rotate_days(days: List[str], limit: int, ordinal: int) -> List[str]:
    """Deterministic rotating slice so unresolvable days cannot starve others."""
    days = sorted(set(days))
    if limit <= 0 or not days:
        return []
    if len(days) <= limit:
        return days
    start = (ordinal * limit) % len(days)
    return [days[(start + i) % len(days)] for i in range(limit)]


def parse_espn_payload(payload: Any, day: str) -> List[Dict[str, Any]]:
    """Completed fixtures from ESPN's public scoreboard (full-time only)."""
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
        out.append({"source": "espn", "event_id": ev_id, "match_date": day, "home_team": hn,
                    "away_team": an, "home_score": hs, "away_score": as_,
                    "league": ((ev.get("season") or {}).get("slug") or ""), "country": "",
                    "status": "finished"})
    return out


def espn_day(day: str) -> List[Dict[str, Any]]:
    try:
        r = requests.get(ESPN_URL, params={"dates": day.replace("-", ""), "limit": "1000"},
                         headers=fr.HEADERS, timeout=25)
        return parse_espn_payload(r.json() if r.ok else None, day)
    except Exception:
        return []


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
    """Read the whole stored result day before matching, without provider quota.

    PostgREST caps each response to 1,000 rows. A partial response is unsafe:
    the other page may contain a second fixture with the same team names.
    On a failed, repeated or capped read, leave the entire source/day untrusted.
    """
    if table not in STORED_TABLES:
        return []
    next_day = (datetime.fromisoformat(day).date() + timedelta(days=1)).isoformat()
    sap = table == "sapiai_match"
    key = "fixture_id" if sap else "match_id"
    cols = ("fixture_id,league,home_team,away_team,home_score,away_score" if sap
            else "match_id,league,home_team,away_team,home_goals,away_goals,ht_home,ht_away")
    page_size, max_pages = 1000, 30
    items: List[Dict[str, Any]] = []
    seen = set()
    try:
        for page in range(max_pages):
            r = requests.get(f"{SB}/rest/v1/{table}", headers=H, timeout=30, params={
                "select": cols, "and": f"(match_date.gte.{day},match_date.lt.{next_day})",
                "order": f"{key}.asc", "limit": str(page_size), "offset": str(page * page_size)})
            if not r.ok:
                raise RuntimeError("stored result read failed")
            data = r.json()
            if not isinstance(data, list) or len(data) > page_size:
                raise RuntimeError("invalid stored result page")
            for item in data:
                identity = item.get(key) if isinstance(item, dict) else None
                if type(identity) not in (str, int) or not str(identity).strip():
                    raise RuntimeError("missing stored result identity")
                identity = str(identity)
                if identity in seen:
                    raise RuntimeError("repeated stored result identity")
                seen.add(identity)
                items.append(item)
            if len(data) < page_size:
                return parse_stored(table, items, day)
        raise RuntimeError("stored result page cap reached")
    except Exception:
        print(f"WARN stored result day incomplete: {table} {day}; no partial match used")
        return []


def unmatched(rows, wanted):
    """Wanted (home, away, ht) pairs for which no row matched."""
    return [w for w in wanted if not select_rows(rows, [w])]


def run() -> Dict[str, int]:
    stats = {"days": 0, "matched": 0, "ht": 0, "saved": 0}
    if not SB or not SK:
        return stats
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        recent = pending_tips()
        by_day = plan(recent)
        own = own_day_pairs(recent)
        deep_by_day = plan(pending_tips(DEEP_DAYS, MAX_DAYS)) if DEEP_MAX_DAYS > 0 and DEEP_DAYS > MAX_DAYS else {}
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
    apif_transport = apif.make_transport(apif_budget)
    found_all: List[Dict[str, Any]] = []
    held_score_conflicts: List[Tuple[str, Dict[str, Any]]] = []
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
        # Free scoreboard first. Its FT-only result must not suppress an
        # existing paid fallback for a tip requiring measured halftime scores.
        provisional_espn = []
        if rest and ESPN_FALLBACK:
            complete = []
            for row, need_ht in select_rows(espn_day(day), rest):
                if not need_ht or all(type(row.get(k)) is int and row[k] >= 0 for k in ("ht_home", "ht_away")):
                    complete.append((row, need_ht))
                else:
                    provisional_espn.append({k: v for k, v in row.items() if k not in ("ht_home", "ht_away")})
            stats["espn"] = stats.get("espn", 0) + len(complete)
            hits += complete
            rest = unmatched([r for r, _ in hits], rest)
            time.sleep(0.5)
        apif_hits = []
        if rest and apif_budget > 0 and not apif_transport.guard.stopped and day >= (datetime.now(timezone.utc).date() - timedelta(days=APIF_LOOKBACK_DAYS)).isoformat():  # explicit account-plan lookback
            apif_budget -= 1
            alt = apif.fetch_day(day, apif_transport)
            apif_hits = select_rows(alt, rest)
            stats["apif"] = stats.get("apif", 0) + len(apif_hits)
        # Both sources were already fetched for HT-required pairs. A conflicting
        # result must not become a settlement via source order.
        rejected_apif = set()
        for row in provisional_espn:
            covered = [w for w in rest if select_rows([row], [w])]
            same = [(i, r) for i, (r, _) in enumerate(apif_hits)
                    if any(select_rows([r], [w]) for w in covered)]
            if not same:
                extra = select_rows([row], rest)
                stats["espn"] = stats.get("espn", 0) + len(extra)
                hits += extra
            elif len(same) != 1 or any(
                    (r.get("home_score"), r.get("away_score")) !=
                    (row.get("home_score"), row.get("away_score")) for _, r in same):
                rejected_apif.update(i for i, _ in same)
                held_score_conflicts.extend((day, r) for r in [row] + [r for _, r in same])
                stats["espn_apif_conflict_held"] = stats.get("espn_apif_conflict_held", 0) + 1
        hits += [hit for i, hit in enumerate(apif_hits) if i not in rejected_apif]
        rest = unmatched([r for r, _ in hits], rest)
        stats.setdefault("unmatched", []).extend(f"{day} {h} vs {a}" for h, a, _ in rest[:6])
        found_all.extend(r for r, _ in hits)
        save = []
        for row, need_ht in hits:
            row = dict(row)
            if row.get("ht_home") is None or row.get("ht_away") is None:
                row.pop("ht_home", None)
                row.pop("ht_away", None)  # never overwrite a stored HT score with null
            # FotMob match details are keyed by FotMob IDs only. An ESPN /
            # API-Football / RapidAPI event id would fetch a DIFFERENT match.
            if need_ht and ht_budget > 0 and row.get("source") == "fotmob" and "ht_home" not in row:
                ht_budget -= 1
                ht = fr.fetch_halftime(row.get("event_id"))
                if ht is not None:
                    row["ht_home"], row["ht_away"] = ht
                    stats["ht"] += 1
                time.sleep(0.15)
            save.append(row)
        stats["matched"] += len(save)
        stats["saved"] += fr.persist(save)
        time.sleep(0.3)
    # Last resort, rate limited (free plan): only real match days; older tips remain PENDING.
    today_date = datetime.now(timezone.utc).date()
    # A conflict on an adjacent provider day also holds the original tip pair.
    # Keep the fetch day in the conflict record; do not trust a mislabeled row date.
    rapid_own = {day: {(h, a) for h, a in pairs if not
            held_score_conflict(day, h, a, held_score_conflicts)}
        for day, pairs in own.items()}
    candidates = rapid_candidate_days(rapid_own, found_all, today_date)
    for day in rotate_days(candidates, RAPID_MAX_DAYS, rotation_slot()):
        wanted = [(h, a, False) for h, a in sorted(rapid_own[day])]
        rows = rapid.fetch_day(day)
        extra = select_rows([row for row in rows if isinstance(row, dict)
                             and row.get("match_date") == day], wanted)
        extra = [(row, need) for row, need in extra if not
                 held_score_conflict(day, row.get("home_team"), row.get("away_team"),
                                     held_score_conflicts)]
        stats["rapid"] = stats.get("rapid", 0) + len(extra)
        stats["rapid_day"], stats["rapid_rows"] = day, len(rows)
        save = []
        for row, _ in extra:
            row = dict(row)
            if row.get("ht_home") is None or row.get("ht_away") is None:
                row.pop("ht_home", None)
                row.pop("ht_away", None)
            save.append(row)
        stats["matched"] += len(save)
        stats["saved"] += fr.persist(save)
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

