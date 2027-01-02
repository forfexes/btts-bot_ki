"""
NETRATTLER — Extra Player-Prop Sources (fault-tolerant fallback chain)
=====================================================================

Ziel: Zusaetzliche Player-Prop-Quellen neben Pinnacle und bet365/SofaScore.
Jede Quelle ist in try/except gekapselt: liefert sie nichts (Block, Timeout,
Strukturaenderung), wird sie uebersprungen und die naechste probiert.

Alle Quellen geben dasselbe normalisierte Dict-Format zurueck, damit sie
direkt in _ntr_collect_prop() / den Builder-Pool wandern koennen:

    {
        "player":   "Lamine Yamal",
        "team":     "",
        "match":    "Spain vs Argentina",
        "league":   "",
        "market":   "Player Shots on Target",
        "category": "sot",
        "line":     1.5,
        "odds":     2.1,
        "source":   "kambi_unibet",
    }

Kein Modul-Import darf den Bot brechen: btts_bot importiert dies in try/except.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

try:
    import requests
except Exception:  # pragma: no cover
    requests = None  # type: ignore


# ------------------------------------------------------------------
# HTTP-Helfer: nutzt cloudscraper falls vorhanden, sonst requests.
# ------------------------------------------------------------------
_HTTP_SESSION = None

def _session():
    global _HTTP_SESSION
    if _HTTP_SESSION is not None:
        return _HTTP_SESSION
    try:
        import cloudscraper as _cs
        _HTTP_SESSION = _cs.create_scraper()
    except Exception:
        if requests is None:
            return None
        _HTTP_SESSION = requests.Session()
    return _HTTP_SESSION


_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


# Measurement before removing the block-evading fallbacks: which fetch path
# actually delivered each JSON response (per host). Written to
# netrattler_card_diag at the end of collect_extra_player_props.
FETCH_PATHS: Dict[str, Dict[str, int]] = {}
import threading as _fetch_threads
_FETCH_PATH_LOCK = _fetch_threads.Lock()


def _count_path(url: str, path: str) -> None:
    try:
        from urllib.parse import urlparse as _up
        host = (_up(url).hostname or "?")[:60]
    except Exception:
        host = "?"
    with _FETCH_PATH_LOCK:
        bucket = FETCH_PATHS.setdefault(host, {})
        bucket[path] = bucket.get(path, 0) + 1


# Circuit breaker: a host that answered N times in a row with a hard
# "no" (400/403/404/418) is skipped for the rest of the run instead of being
# hammered once per fixture (footymetrics alone burned 48 failed requests).
_HOST_FAIL_STREAK: Dict[str, int] = {}
_HOST_SKIP_AFTER = 4
_HARD_NO = {400, 403, 404, 418}


def _host_of(url: str) -> str:
    try:
        from urllib.parse import urlparse as _up
        return (_up(url).hostname or "?")[:60]
    except Exception:
        return "?"


def _get_json(url: str, params: Optional[dict] = None, timeout: int = 6):
    """Fast JSON fetch via requests/cloudscraper (no impersonation fallback)."""
    host = _host_of(url)
    if _HOST_FAIL_STREAK.get(host, 0) >= _HOST_SKIP_AFTER:
        _count_path(url, "skipped_after_blocks")
        return None
    sess = _session()
    status = None
    if sess is not None:
        try:
            r = sess.get(url, params=params or {}, headers=_HEADERS, timeout=timeout)
            status = getattr(r, "status_code", None)
            if getattr(r, "ok", False):
                data = r.json()
                _count_path(url, "cloudscraper_ok" if type(sess).__name__ != "Session" else "plain_ok")
                _HOST_FAIL_STREAK[host] = 0
                return data
        except Exception:
            pass
    if status in _HARD_NO or status is None:
        _HOST_FAIL_STREAK[host] = _HOST_FAIL_STREAK.get(host, 0) + 1
    # curl_cffi Chrome impersonation removed 2026-10-17: a 403/429 block is
    # respected, not evaded.
    _count_path(url, f"failed_{status}")
    return None


# ------------------------------------------------------------------
# Gemeinsamer Kategorie-Mapper (quellen-unabhaengig).
# Haelt die Kategorien synchron mit _SHARP_PLAYER_CATS_V31 im Builder.
# ------------------------------------------------------------------
def flip_comma_name(value: str) -> str:
    """'Gregoritsch, Michael' -> 'Michael Gregoritsch' (Kambi lists surname first)."""
    v = str(value or "").strip()
    # Kambi appends a market word to the participant ("Tim Skarke Player's")
    v = re.sub(r"\s+Player(?:'s|s)?\s*$", "", v, flags=re.I).strip()
    if "," in v:
        last, _, first = v.partition(",")
        last, first = last.strip(), first.strip()
        if last and first and "," not in first:
            return f"{first} {last}"
    return v


def _norm_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _valid_player_candidate(player: str, home: str, away: str) -> bool:
    """Reject team/generic selections that a sportsbook exposed as player-shaped props."""
    p = _norm_name(player)
    h = _norm_name(home)
    a = _norm_name(away)
    if not p or p in {"over", "under", "yes", "no", "home", "away", "draw", "team", "player"}:
        return False
    if p == h or p == a:
        return False
    if len(p) >= 5 and ((h and p in h) or (a and p in a)):
        return False
    if (len(h) >= 4 and h in p) or (len(a) >= 4 and a in p):
        return False
    try:
        from difflib import SequenceMatcher
        if any(SequenceMatcher(None, p, t).ratio() >= 0.78 for t in (h, a) if t):
            return False
    except Exception:
        pass
    return True


def map_category(text: str) -> str:
    low = str(text or "").lower()
    # Team-/Matchmaerkte zuerst aussortieren.
    if "both teams" in low or "either team" in low or "team to score" in low:
        return "other"
    if ("outside box" in low or "outside the box" in low or "from outside" in low) and (
        "shot on target" in low or "shots on target" in low
    ):
        return "sot_outside_box"
    if "shots on target" in low or "shot on target" in low or "on target" in low:
        return "sot"
    if "headed" in low and "shot" in low:
        return "sot"
    if "shot" in low:
        return "shots"
    if "tackles received" in low or "to be tackled" in low:
        return "tackles_received"
    if "tackle" in low:
        return "tackles_committed"
    if "fouls won" in low or "to be fouled" in low or "fouled" in low:
        return "fouls_won"
    if "foul" in low:
        return "fouls"
    if "booking" in low or "booked" in low or "carded" in low or "card" in low:
        if any(term in low for term in ("red", "points", "first", "last", "highest", "fastest", "including substitutions")):
            return "other"
        return "yellow_cards"
    if "first goalscorer" in low or "first scorer" in low:
        return "first_scorer"
    if "last goalscorer" in low or "last scorer" in low:
        return "last_scorer"
    if "goalscorer" in low or "to score" in low or "anytime scorer" in low:
        return "score"
    if "assist" in low:
        return "assist"
    if "save" in low:
        return "saves"
    if "offside" in low:
        return "offsides"
    if "pass" in low:
        return "passes"
    return "other"


def _line_from(text: str, default: float = 0.5) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)", str(text or ""))
    return float(m.group(1)) if m else float(default)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _team_pair_match(candidate_home, candidate_away, home, away):
    from netrattler_identity_hub import normalize_team_name
    ch,ca,h,a = [normalize_team_name(x) for x in (candidate_home,candidate_away,home,away)]
    if not (ch and ca and h and a):
        return False
    if ch == h and ca == a:
        return True
    return _loose_side(ch, h) and _loose_side(ca, a)


_LOOSE_BLOCK = re.compile(r"^(u|u\d+|w|women|womens|ii|iii|b|reserves?|youth|academy|juniors?|primavera)$")


def _loose_side(x: str, y: str) -> bool:
    """Same club under different bookmaker spellings ('Dortmund' vs 'Borussia Dortmund').
    Token-subset only; extras must not mark a different squad (U21, women, II, B ...).
    Both sides of the fixture must pass, and Man City/Man United never match."""
    if x == y:
        return True
    fix = lambda t: {"rasenballsport": "rb", "munchen": "munich", "munich": "munich"}.get(t, t)
    tx, ty = [fix(t) for t in x.split()], [fix(t) for t in y.split()]
    if not tx or not ty:
        return False
    short, long_ = (tx, ty) if len(tx) <= len(ty) else (ty, tx)
    if not set(short) <= set(long_):
        return False
    extra = [t for t in long_ if t not in short]
    if any(_LOOSE_BLOCK.match(t) for t in extra):
        return False
    return len(" ".join(short)) >= 4



def _teams_match(candidate, home, away):
    """Compatibility for legacy callers: exact normalized ordered names only."""
    from netrattler_identity_hub import normalize_team_name
    return bool(candidate and home and away and normalize_team_name(candidate)==normalize_team_name(f"{home} {away}"))


def _event_pair_match(event, home, away):
    ch,ca=event.get("homeName"),event.get("awayName")
    if not (ch and ca):
        parts=re.split(r"\s+(?:-|vs\.?)\s+",str(event.get("name") or event.get("englishName") or ""),maxsplit=1,flags=re.I)
        if len(parts)!=2:return False
        ch,ca=parts
    return _team_pair_match(ch,ca,home,away)


# ==================================================================
# QUELLE: Kambi (powers Unibet, Betsson, NordicBet, ComeOn, Rizk ...)
#   Oeffentliche offering-API, sauberes JSON, kein Login.
# ==================================================================
_KAMBI_BRANDS = ["ub", "ubuk", "paf", "ubse", "pafes", "ubbe", "atg", "svenskaspel"]  # probe 2026-10-17: these answer 200; bs/nb/888 give 429/400
_KAMBI_HOSTS = [
    "https://eu-offering-api.kambicdn.com",
    "https://e0-api.kambi.com",
]
_KAMBI_LIST_CACHE: Dict[tuple, Any] = {}
_KAMBI_OFFER_CACHE: Dict[tuple, Any] = {}
_KAMBI_OFFER_OBSERVATIONS: Dict[tuple, tuple] = {}
_KAMBI_STALE_REFRESHES = set()
_KAMBI_STALE_REFRESH_LIMIT = 8
import threading as _kambi_threads
_KAMBI_REFRESH_LOCK = _kambi_threads.Lock()


def _kambi_prop_offer(key, *, refresh_stale=False):
    """Timestamp an actual response, never a later read of the cached offer."""
    from datetime import datetime, timedelta, timezone
    host, brand, event_id = key
    refresh = False
    if refresh_stale and key in _KAMBI_OFFER_CACHE:
        original = _KAMBI_OFFER_OBSERVATIONS.get(key)
        with _KAMBI_REFRESH_LOCK:
            if (original and original[0] is _KAMBI_OFFER_CACHE.get(key)
                    and datetime.now(timezone.utc) - original[1] >= timedelta(minutes=10)
                    and key not in _KAMBI_STALE_REFRESHES
                    and len(_KAMBI_STALE_REFRESHES) < _KAMBI_STALE_REFRESH_LIMIT):
                _KAMBI_STALE_REFRESHES.add(key)
                refresh = True
    if refresh or key not in _KAMBI_OFFER_CACHE:
        payload = _get_json(
            f"{host}/offering/v2018/{brand}/betoffer/event/{event_id}.json",
            params={"lang": "en_GB", "market": "GB"},
        )
        if isinstance(payload, dict):
            _KAMBI_OFFER_OBSERVATIONS[key] = (payload, datetime.now(timezone.utc))
            _KAMBI_OFFER_CACHE[key] = payload
        elif not refresh:
            _KAMBI_OFFER_CACHE[key] = payload
        else:
            # A failed refresh cannot turn the old cached price into a fresh one.
            return None, None
    offer = _KAMBI_OFFER_CACHE.get(key)
    observed = _KAMBI_OFFER_OBSERVATIONS.get(key)
    return offer, observed[1] if observed and observed[0] is offer else None



_CRIT_STAT_SPLIT = re.compile(
    r"\s+(?:shots?|fouls?|tackles?|cards?|assists?|passes|offsides|saves|to be|to score|to get|"
    r"to give|to have|to make|to win|to commit|to provide|to receive|goalkeeper|was fouled|player's|"
    r"total|goals?|headers?|crosses|interceptions|clearances)\b", re.I)


def kambi_player_from_criterion(crit: str) -> str:
    """'Florian Lejeune fouls committed (Settled using Opta data)' -> 'Florian Lejeune'.
    Generic criteria ("Player's shots ...", "Total Goals") return ''."""
    text = re.sub(r"\(.*?\)", "", str(crit or "")).strip()
    head = _CRIT_STAT_SPLIT.split(text, maxsplit=1)[0].strip(" -|:")
    if not head or head.lower().startswith(("player", "total", "match", "both", "team", "home", "away")):
        return ""
    if len(head.split()) > 5 or any(ch.isdigit() for ch in head):
        return ""
    return flip_comma_name(head)


# Only exact constructor-marked synthetic kickoffs. Strong object references
# avoid Python id reuse; the stored value prevents a later changed time inheriting
# the placeholder verdict. No fixture row fields, storage, or provider calls.
_KAMBI_PLACEHOLDER_ROWS = {}
_KAMBI_PLACEHOLDER_MAX = 4096


def remember_kambi_placeholder(fixture, *, malformed=False):
    if isinstance(fixture, dict) and fixture.get("time_utc") not in (None, ""):
        _KAMBI_PLACEHOLDER_ROWS[id(fixture)] = (fixture, fixture["time_utc"], bool(malformed))
        while len(_KAMBI_PLACEHOLDER_ROWS) > _KAMBI_PLACEHOLDER_MAX:
            _KAMBI_PLACEHOLDER_ROWS.pop(next(iter(_KAMBI_PLACEHOLDER_ROWS)))


def kambi_target_context(fixture):
    """An exact source kickoff or explicit non-sendable unknown; None means conflict."""
    from netrattler_kambi_builder_receipt import _stamp, _id
    fields = ("kickoff", "time_utc", "starts", "commence_time")
    source = str(fixture.get("source") or "").lower()
    marked = _KAMBI_PLACEHOLDER_ROWS.get(id(fixture))
    explicit_placeholder = bool(marked and marked[0] is fixture and marked[1] == fixture.get("time_utc"))
    if explicit_placeholder and marked[2]:
        return None
    # These two constructors publish date-only placeholders with this exact
    # provenance shape. A PW row with real native club IDs is not a placeholder.
    date_only_shape = (
        source == "sofascore_pw" and fixture.get("time_local") == "TBD"
        and not any(fixture.get(key) for key in ("home_id", "away_id", "match_id", "fixture_id"))
        or source == "martj42" and fixture.get("time_local") == "TBD"
        and str(fixture.get("match_id") or "").startswith("m42_"))
    stamps = []
    for field in fields:
        value = fixture.get(field)
        if value is None or isinstance(value, str) and value.strip().upper() in ("", "TBD", "?", "N/A", "-"):
            continue
        if field == "time_utc" and (explicit_placeholder or date_only_shape):
            if _stamp(value) is None:
                return None
            continue
        stamp = _stamp(value)
        if stamp is None:
            return None
        stamps.append(stamp)
    if len(set(stamps)) > 1:
        return None
    target = {"kickoff": stamps[0].isoformat()} if stamps else {"unknown": True}
    if source in {"api-football", "apifootball", "api_football"}:
        fixture_ids = [_id(fixture[field]) for field in ("match_id", "fixture_id")
                       if fixture.get(field) not in (None, "")]
        supplied = [fixture_ids[0] if fixture_ids else "", _id(fixture.get("home_id")), _id(fixture.get("away_id"))]
        native_claimed = any(fixture.get(field) not in (None, "")
                             for field in ("match_id", "fixture_id", "home_id", "away_id"))
        if stamps or native_claimed:
            if not all(supplied) or supplied[1] == supplied[2] or any(value != supplied[0] for value in fixture_ids):
                return None
            target["native"] = dict(zip(("fixture_id", "home_id", "away_id"), supplied))
            for field in ("league_id", "season"):
                if fixture.get(field) not in (None, ""):
                    value = _id(fixture[field])
                    if not value:
                        return None
                    target["native"][field] = value
    return target


def merge_kambi_target_context(first, second):
    """Unknown never supplies a kickoff or native identity; conflicts stay closed."""
    if not first or not second:
        return None
    a, b = first.get("native", {}), second.get("native", {})
    if any(a[key] != b[key] for key in a.keys() & b.keys()):
        return None
    if first.get("unknown") or second.get("unknown"):
        if first.get("unknown") and second.get("unknown"):
            return {"unknown": True, **({"native": {**a, **b}} if a or b else {})}
        unknown, exact = (first, second) if first.get("unknown") else (second, first)
        unknown_ids, exact_ids = unknown.get("native", {}), exact.get("native", {})
        # Never copy unknown-time native IDs onto a names-only exact row.
        if any(exact_ids.get(key) != value for key, value in unknown_ids.items()):
            return None
        return exact
    if first.get("kickoff") != second.get("kickoff"):
        return None
    return {**first, **({"native": {**a, **b}} if a or b else {})}


def _select_kambi_prop_event(data, home, away, *, count=None, expected_kickoff=None):
    """Prefer one exact ordered match over any loose candidates; ambiguity fails closed."""
    from netrattler_identity_hub import normalize_team_name
    from netrattler_kambi_builder_receipt import _stamp
    expected = _stamp(expected_kickoff) if expected_kickoff is not None else None
    if expected_kickoff is not None and expected is None:
        return None
    h, a = map(normalize_team_name, (home, away))
    exact, loose = [], []
    for raw in data.get("events") or []:
        if not isinstance(raw, dict):
            continue
        e = raw.get("event") or raw
        if not isinstance(e, dict) or not e.get("id") or _kambi_event_live(e):
            continue
        if expected is not None and _stamp(e.get("start")) != expected:
            continue
        if not _event_pair_match(e, home, away):
            continue
        ch, ca = map(normalize_team_name, (e.get("homeName"), e.get("awayName")))
        (exact if (ch, ca) == (h, a) else loose).append(e)
    candidates = exact or loose
    if count:
        count("event_exact" if len(exact) == 1 else "event_loose" if not exact and len(loose) == 1 else "event_ambiguous" if candidates else "event_missing")
    return candidates[0] if len(candidates) == 1 else None


def fetch_kambi_player_props(home: str, away: str, brand: str = "ub", *, expected_kickoff=None) -> List[Dict[str, Any]]:
    """Holt Player-Props fuer ein Spiel ueber die Kambi offering-API."""
    props: List[Dict[str, Any]] = []
    from netrattler_kambi_builder_receipt import native_quote, _stamp
    if expected_kickoff is not None and _stamp(expected_kickoff) is None:
        return []
    event_id = None
    selected_event = None
    host_used = None
    for host in _KAMBI_HOSTS:
        _lk = (host, brand)
        if _lk not in _KAMBI_LIST_CACHE:
            _KAMBI_LIST_CACHE[_lk] = _get_json(
                f"{host}/offering/v2018/{brand}/listView/football/all/all/all/matches.json",
                params={"lang": "en_GB", "market": "GB"},
            )
        data = _KAMBI_LIST_CACHE.get(_lk)
        count = lambda stage: _count_path(host, "kambi_prop_" + stage)
        if not data:
            count("list_unavailable")
            continue
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            count("list_shape_invalid")
            continue
        if not data["events"]:
            count("list_empty")
            continue
        selected_event = _select_kambi_prop_event(data, home, away, count=count, expected_kickoff=expected_kickoff)
        if expected_kickoff is not None and not selected_event and _select_kambi_prop_event(data, home, away):
            # The old path stopped on this host and would have fetched the
            # wrong fixture detail. Do not try another host to repair it.
            count("requested_kickoff_mismatch")
            return []
        if selected_event:
            event_id = selected_event["id"]
            host_used = host
        if event_id:
            break
    if not event_id or not host_used:
        return []

    _ok = (host_used, brand, str(event_id))
    offer, observed_at = _kambi_prop_offer(_ok, refresh_stale=True)
    count = lambda stage: _count_path(host_used, "kambi_prop_" + stage)
    if isinstance(offer, dict) and _kambi_event_live(offer):
        count("detail_live")
        return []
    if not offer:
        count("detail_unavailable")
        return []
    if not isinstance(offer, dict) or not isinstance(offer.get("betOffers"), list):
        count("detail_shape_invalid")
        return []
    if not offer["betOffers"]:
        count("detail_empty")
        return []
    count("detail_with_offers")

    match_name = f"{home} vs {away}"
    for bo in offer.get("betOffers") or []:
        count("offer_seen")
        crit = (bo.get("criterion") or {}).get("label", "")
        offer_type = str((bo.get("betOfferType") or {}).get("name") or "")
        cat = map_category(crit)
        if cat == "score":
            # A generic "Goalscorer" criterion can include *first/last* scorer
            # offers. These carry much larger prices and must never be used
            # as "anytime" scorer quotes; inspect the actual offer subtype.
            descriptor = f"{crit} {offer_type}".lower()
            if re.search(r"\b(first|last|next|opening|2nd|second|third|3rd|half|period|assist)\b|"
                         r"(two or more|three or more|2\+|3\+|hat.trick|own goal)", descriptor):
                count("offer_scorer_scope_rejected")
                continue
            if not re.search(r"any\s*time|to score(?: a goal)?\b", descriptor):
                # Only explicitly identified anytime scorer offers go to live
                # player props. Ambiguous "Goalscorer" stays unavailable.
                count("offer_scorer_scope_rejected")
                continue
        if cat == "other":
            count("offer_unsupported")
            continue
        count("offer_category_mapped")
        for oc in bo.get("outcomes") or []:
            count("outcome_seen")
            _label = str(oc.get("label") or "")
            _llow = _label.lower().strip()
            if _llow in {"under", "no"} or _llow.startswith("under "):
                count("outcome_wrong_side")
                continue
            if oc.get("participant"):
                player = flip_comma_name(oc.get("participant"))
            elif _llow.startswith("over") or _llow in {"yes"}:
                # Per-player line offers ("<Player> fouls committed (Settled using Opta data)",
                # outcomes "Over 0.5"/"Under 0.5") carry the player only in the criterion.
                player = kambi_player_from_criterion(crit)
            else:
                player = flip_comma_name(_label)
            if not player:
                count("outcome_missing_player")
                continue
            try:
                odds = float(oc.get("odds", 0)) / 1000.0  # Kambi: millidds
            except (TypeError, ValueError):
                count("outcome_price_invalid")
                continue
            if odds <= 1.20:
                count("outcome_price_below_minimum")
                continue
            line = oc.get("line")
            line = float(line) / 1000.0 if line else _line_from(oc.get("label", ""), 0.5)
            if not _valid_player_candidate(player, home, away):
                count("outcome_invalid_player")
                continue
            market = f"{crit} | {offer_type}" if cat == "score" and offer_type else crit
            evidence = native_quote(selected_event, bo, oc, detail=offer, brand=brand, observed_at=observed_at,
                                    category=cat, market=market, player=player, line=line, odds=odds)
            count("row_parsed")
            count("row_native_evidence" if evidence.get("_kambi_observation") else "row_no_native_evidence")
            props.append({
                "player": player, "team": "", "match": match_name, "league": "",
                "market": market, "category": cat, "line": line, "odds": odds,
                "source": f"kambi_{brand}", **evidence,
            })
    return props


# ==================================================================
# QUELLE: 1xbet-Familie (Melbet, Megapari, 888starz, Betwinner ...)
#   LineFeed-JSON. Groesste Prop-Tiefe, aber Bot-Schutz auf Single-IP.
# ==================================================================
_1X_HOSTS = ["https://22bet.com", "https://melbet.com", "https://betwinner.com", "https://megapari.com", "https://betandyou.com"]  # 1xbet.com itself blocks runners
_1X_LIST_CACHE: Dict[str, Any] = {}
_1X_GAME_CACHE: Dict[tuple, Any] = {}
# 1xbet bet-group IDs fuer Player-Props (aus dem LineFeed-Schema):
# Old numeric mappings were never verified by an operator dictionary.
# Decoded correlations in netrattler_1x_group_map remain shadow evidence.
_1X_PLAYER_GROUPS = {}


# Evidence collection for the unknown 1xBet group ids (fouls / tackles ...):
# store (G, T, line, odds, player) of the "Players' stats" sub-games. Once the
# matches are over, G/T can be matched against player_game_log to PROVE which
# group is which - no guessing. Bounded: few matches per run, capped rows.
X1_SNAPSHOT: List[Dict[str, Any]] = []
_X1_SNAPSHOT_MATCHES = 60
# Speicher: frueher 14000 Zeilen pro Tipp-Lauf (8-10 Laeufe/Tag), ~70 % davon Duplikate desselben
# Sub-Games. Jetzt pro Lauf dedupliziert und enger begrenzt.
_X1_SNAPSHOT_MAX_ROWS = int(__import__("os").getenv("X1_SNAPSHOT_MAX_ROWS", "5000"))
_X1_SNAPSHOT_SEEN: set = set()


def _snapshot_x1_player_markets(host: str, val: Dict[str, Any], match_name: str,
                                diagnostics: Optional[Dict[str, int]] = None) -> None:
    def count(key, n=1):
        if diagnostics is not None:
            diagnostics[key] = diagnostics.get(key, 0) + n

    try:
        if len({r["match_name"] for r in X1_SNAPSHOT}) >= _X1_SNAPSHOT_MATCHES and \
                match_name not in {r["match_name"] for r in X1_SNAPSHOT}:
            count("snapshot_match_cap")
            return
        if len(X1_SNAPSHOT) >= _X1_SNAPSHOT_MAX_ROWS:
            count("snapshot_row_cap")
            return
        for sg in (val.get("SG") or [])[:60]:
            title = str(sg.get("TG") or sg.get("PN") or "")
            if "players' stats" not in title.lower():
                continue
            count("subgame_attempted")
            sub = _get_json(f"{host}/service-api/LineFeed/GetGameZip",
                            params={"id": sg.get("CI"), "lng": "en", "cfview": 0, "grMode": 4,
                                    "country": 1, "marketType": 1})
            if sub is None:
                count("subgame_no_response")  # transport/blocked/no JSON; helper cannot distinguish
                continue
            sv = sub.get("Value") if isinstance(sub, dict) else None
            if not isinstance(sv, dict) or not sv:
                count("subgame_invalid_or_empty_payload")
                continue
            count("subgame_response_ok")
            # This collector stores the existing flat E snapshot, not verified
            # decoder output. Only run the existing decoder when its input
            # schema is explicitly present, for diagnostics alone.
            if diagnostics is not None:
                if not isinstance(sv.get("GE"), list) or sv.get("TG") != "Players\' stats":
                    count("subgame_decoder_schema_missing")
                elif (str(sv.get("PN") or "").strip() or not all((val.get("O1"), val.get("O2")))
                      or (sv.get("O1"), sv.get("O2")) != (val.get("O1"), val.get("O2"))):
                    count("subgame_decoder_identity_mismatch")
                else:
                    from netrattler_1x_verified_props import decode_player_props
                    count("subgame_decoder_payload")
                    try:
                        decoded = decode_player_props(val, sv)
                    except Exception:
                        count("subgame_decoder_error")
                    else:
                        count("subgame_decoded_rows", len(decoded))
                        if not decoded:
                            count("subgame_decoded_zero")
            # Even shadow rows must not be attributed to a different fixture.
            # Missing team fields remain unverified shadow evidence; an explicit
            # contradictory ordered team is never safe to attach to this match.
            if any(str(val.get(k) or "").strip() and str(sv.get(k) or "").strip()
                   and str(val[k]).strip() != str(sv[k]).strip() for k in ("O1", "O2")):
                count("subgame_snapshot_identity_conflict")
                count("subgame_snapshot_zero")
                continue
            before_rows = len(X1_SNAPSHOT)
            flat_events = sv.get("E") or []
            if not isinstance(flat_events, list) or not flat_events:
                count("subgame_no_flat_rows")
                count("subgame_snapshot_zero")
                continue
            count("subgame_flat_rows_seen", len(flat_events))
            for e in flat_events:
                if not isinstance(e, dict):
                    count("snapshot_rows_rejected")
                    continue
                pl = e.get("PL") or {}
                name = pl.get("N") if isinstance(pl, dict) else None
                if not name or e.get("G") is None or e.get("T") is None:
                    count("snapshot_rows_rejected")
                    continue
                try:
                    odds = float(e.get("C") or 0)
                except (TypeError, ValueError):
                    count("snapshot_rows_rejected")
                    continue
                row = {
                    "match_name": match_name, "subgame_title": title[:60],
                    "g": int(e["G"]), "t": int(e["T"]),
                    "line": e.get("P") if isinstance(e.get("P"), (int, float)) else None,
                    "odds": odds, "player": str(name)[:80],
                    "side": pl.get("T") if isinstance(pl.get("T"), int) else None,
                }
                key = (row["match_name"], row["g"], row["t"], row["line"], row["player"], row["side"], row["odds"])
                if key in _X1_SNAPSHOT_SEEN:
                    count("snapshot_rows_duplicate")
                    continue
                _X1_SNAPSHOT_SEEN.add(key)
                X1_SNAPSHOT.append(row)
                count("snapshot_rows_emitted")
                if len(X1_SNAPSHOT) >= _X1_SNAPSHOT_MAX_ROWS:
                    count("snapshot_row_cap")
                    return
            if len(X1_SNAPSHOT) == before_rows:
                count("subgame_snapshot_zero")
    except Exception:
        count("snapshot_exception")
        return


_X1_FULL_CACHE: Dict[str, list] = {}
import threading as _x1_threading
_X1_LOCK = _x1_threading.Lock()  # one index build per run; parallel fixture workers must not each rebuild it


def _x1_all_events(host: str, base: dict) -> list:
    """Get1x2_VZip returns only ~50 events. Add per-championship lists once per run
    (GetChampsZip -> champs=LI) so lower leagues and most fixtures are findable."""
    with _X1_LOCK:
        return _x1_all_events_locked(host, base)


def _x1_all_events_locked(host: str, base: dict) -> list:
    if host in _X1_FULL_CACHE:
        return _X1_FULL_CACHE[host]
    events = list(base.get("Value") or [])
    seen = {str(g.get("I") or g.get("CI")) for g in events}
    try:
        import os as _o, time as _t
        from concurrent.futures import ThreadPoolExecutor
        budget = float(_o.environ.get("NETRATTLER_1X_INDEX_SEC", "75") or 75)
        t0 = _t.time()
        ch = _get_json(f"{host}/service-api/LineFeed/GetChampsZip",
                       params={"sport": 1, "lng": "en", "country": 1, "virtualSports": "true", "groupChamps": "true"})
        ids = [c.get("LI") or c.get("I") for c in ((ch or {}).get("Value") or [])]
        ids = [i for i in ids if i][:220]

        def one(cid):
            if _t.time() - t0 > budget:
                return []
            d = _get_json(f"{host}/service-api/LineFeed/Get1x2_VZip",
                          params={"sports": 1, "champs": cid, "count": 200, "lng": "en", "mode": 4, "country": 1})
            return (d or {}).get("Value") or []
        with ThreadPoolExecutor(max_workers=6) as ex:
            for rows in ex.map(one, ids):
                for g in rows:
                    k = str(g.get("I") or g.get("CI"))
                    if k not in seen:
                        seen.add(k)
                        events.append(g)
    except Exception:
        pass
    _X1_FULL_CACHE[host] = events
    return events


def x1_known_match(home: str, away: str) -> bool:
    """True if the 22bet/1xBet event index contains this fixture (so a player-prop fetch can succeed)."""
    try:
        for host in _1X_HOSTS:
            if host not in _1X_LIST_CACHE:
                _1X_LIST_CACHE[host] = _get_json(
                    f"{host}/service-api/LineFeed/Get1x2_VZip",
                    params={"sports": 1, "count": 500, "lng": "en", "mode": 4, "country": 1})
            data = _1X_LIST_CACHE.get(host)
            if not data:
                continue
            for g in _x1_all_events(host, data):
                if _team_pair_match(g.get("O1") or "", g.get("O2") or "", home, away):
                    return True
            return False
    except Exception:
        pass
    return False


def fetch_1xbet_player_props(home: str, away: str, diagnostics=None) -> List[Dict[str, Any]]:
    """Best-effort Player-Props aus dem 1xbet LineFeed (JSON)."""
    props: List[Dict[str, Any]] = []
    event_id = None
    host_used = None
    listed = None
    for host in _1X_HOSTS:
        if host not in _1X_LIST_CACHE:
            _1X_LIST_CACHE[host] = _get_json(
                f"{host}/service-api/LineFeed/Get1x2_VZip",
                params={"sports": 1, "count": 500, "lng": "en", "mode": 4, "country": 1},
            )
        data = _1X_LIST_CACHE.get(host)
        if not data:
            continue
        for g in _x1_all_events(host, data):
            o1 = g.get("O1") or g.get("HomeTeam") or ""
            o2 = g.get("O2") or g.get("AwayTeam") or ""
            if _team_pair_match(o1, o2, home, away):
                event_id = g.get("I") or g.get("CI")
                host_used = host
                listed = g
                break
        if event_id:
            break
    if not event_id or not host_used:
        return []

    _gk = (host_used, str(event_id))
    if _gk not in _1X_GAME_CACHE:
        _1X_GAME_CACHE[_gk] = _get_json(
            f"{host_used}/service-api/LineFeed/GetGameZip",
            # isSubGames=true: without it the response has no SG list, so the
            # "Players' stats" sub-game (fouls/tackles/shots per player) was never seen.
            params={"id": event_id, "lng": "en", "cfview": 0, "grMode": 4, "country": 1, "isSubGames": "true", "GroupEvents": "true"},
        )
    game = _1X_GAME_CACHE.get(_gk)
    if not game:
        return []
    val = game.get("Value") or {}
    match_name = f"{home} vs {away}"
    # Fetch exactly one full-match player sub-game, using its event I (not CI).
    from netrattler_1x_verified_props import decode_player_props, is_substitution_contract
    import time
    try:
        prematch = float(val.get("S") or 0) > time.time()
    except (TypeError, ValueError):
        prematch = False
    if prematch:
        for subgame in val.get("SG") or []:
            if subgame.get("TG") != "Players' stats" or str(subgame.get("PN") or "").strip():
                continue
            sub_id = subgame.get("I")
            if not sub_id:
                continue
            cache_key = (host_used, str(sub_id))
            if cache_key not in _1X_GAME_CACHE:
                _1X_GAME_CACHE[cache_key] = _get_json(
                    f"{host_used}/service-api/LineFeed/GetGameZip",
                    params={"id": sub_id, "lng": "en", "GroupEvents": "true", "grMode": 2},
                )
            sub = (_1X_GAME_CACHE.get(cache_key) or {}).get("Value") or {}
            accepted_decoded = []
            for prop in decode_player_props(val, sub):
                if _valid_player_candidate(prop["player"], home, away):
                    prop["match"] = match_name
                    prop["bookmaker_host"] = host_used
                    props.append(prop)
                    accepted_decoded.append(prop)
            if diagnostics is not None:
                try:
                    from netrattler_1x_verified_props import player_prop_observation_counts
                    diagnostics.update(player_prop_observation_counts(listed, val, subgame, sub, accepted_decoded))
                except Exception:
                    # Diagnostic-only: never change decoded rows or transport.
                    diagnostics["unavailable"] = diagnostics.get("unavailable", 0) + 1
            break
    _snapshot_x1_player_markets(host_used, val, match_name)
    # Player-Props liegen in GE (GroupEvents) / E (Events) mit Spielernamen im PN-Feld.
    for grp in (val.get("GE") or []):
        gid = grp.get("G")
        cat = map_category(grp.get("GS", ""))
        # Native verified yellow contracts are decoded above. Parent text-only
        # groups cannot safely distinguish booked-Yes from yellow-card count.
        if cat in {"other", "yellow_cards"}:
            continue
        # Explicit fouls-on player contracts must not fall through to fouls-by.
        if "fouls committed on" in str(grp.get("GS") or "").casefold():
            continue
        for row in (grp.get("E") or []):
            for e in (row if isinstance(row, list) else [row]):
                if is_substitution_contract(grp, e):
                    continue
                # A numeric T code cannot prove Over rather than Under.
                outcome = str(e.get("label") or e.get("Name") or e.get("N") or "").strip().lower()
                if not (outcome == "over" or outcome.startswith("over ") or outcome == "yes"):
                    continue
                player = e.get("PN") or ""
                try:
                    odds = float(e.get("C", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if not player or odds <= 1.20:
                    continue
                line = e.get("P")
                if not isinstance(line, (int, float)) or isinstance(line, bool) or line < 0:
                    continue
                if cat in {"first_scorer", "last_scorer"}:
                    continue
                if not _valid_player_candidate(player, home, away):
                    continue
                props.append({
                    "player": str(player), "team": "", "match": match_name, "league": "",
                    "market": grp.get("GS", cat), "category": cat,
                    "line": float(line or 0.5), "odds": odds, "source": "1xbet",
                    "bookmaker_host": host_used,
                })
    return props



def is_full_match_corner_criterion(label: str) -> bool:
    """Positive whitelist: a team total or combined corner bet is not a match total."""
    text = re.sub(r"\s+", " ", str(label or "").lower()).strip()
    text = text.replace("over / under", "over/under")
    allowed = {
        "total corners", "total corner kicks", "number of corners", "number of corner kicks",
        "corners", "corner kicks", "match corners", "match total corners", "full match total corners",
    }
    for suffix in (" - over/under", " over/under", " (over/under)"):
        if text.endswith(suffix):
            text = text[:-len(suffix)].strip()
            break
    return text in allowed


def fetch_kambi_match_corners(home: str, away: str, brand: str = "ub") -> List[Dict[str, Any]]:
    """Observed Kambi match-total corner prices for Corner Sniper.

    Reuses the same cached Kambi event/offer payload as player props, so calling
    this after player-prop collection is normally cache-only. No synthetic odds.
    """
    event_id = None
    host_used = None
    for host in _KAMBI_HOSTS:
        _lk = (host, brand)
        if _lk not in _KAMBI_LIST_CACHE:
            _KAMBI_LIST_CACHE[_lk] = _get_json(
                f"{host}/offering/v2018/{brand}/listView/football/all/all/all/matches.json",
                params={"lang": "en_GB", "market": "GB"},
            )
        data = _KAMBI_LIST_CACHE.get(_lk)
        if not data:
            continue
        for ev in data.get("events") or []:
            e = ev.get("event") or ev
            name = e.get("name") or e.get("englishName") or ""
            home_n = e.get("homeName") or ""
            away_n = e.get("awayName") or ""
            combo = f"{home_n} {away_n}".strip() or name.replace(" - ", " ")
            if _event_pair_match(e, home, away):
                event_id = e.get("id")
                host_used = host
                break
        if event_id:
            break
    if not event_id or not host_used:
        return []
    _ok = (host_used, brand, str(event_id))
    offer, _ = _kambi_prop_offer(_ok)
    if not offer:
        return []
    out=[]
    for bo in offer.get("betOffers") or []:
        crit = str((bo.get("criterion") or {}).get("label", ""))
        low = crit.lower()
        # Match-total corners only. Exclude team/player/handicap/1H markets because
        # Corner Sniper's probability model is for full-match total corners.
        if not is_full_match_corner_criterion(crit):
            continue
        for oc in bo.get("outcomes") or []:
            lab = str(oc.get("label") or oc.get("type") or "")
            if not lab.lower().startswith("over"):
                continue
            try:
                odds = float(oc.get("odds", 0) or 0) / 1000.0
                raw_line = oc.get("line")
                line = float(raw_line) / 1000.0 if raw_line not in (None, "", 0) else _line_from(lab, 0.0)
            except (TypeError, ValueError):
                continue
            if odds <= 1.05 or not (6.5 <= line <= 14.5):
                continue
            out.append({"home":home,"away":away,"match":f"{home} vs {away}","line":line,"odds":odds,"source":f"kambi_{brand}"})
    return out



_KAMBI_BAD_WORDS = (
    "both halves", "each half", "either half", "2nd half", "second half", " by ", "handicap", "asian",
    "double chance", "draw no bet", "corner", "card", "booking", "odd/even", "exact", "winning margin",
    "to win", "clean sheet", "minute", "interval", "/full time", "half time/", "first 10", "first 15",
    "to nil", "player", "scorer", "no bet", "range", "rest of", "next goal", "last goal",
)


def _kambi_kind(text: str) -> Optional[str]:
    """Strict Kambi criterion classifier: 'btts', 'btts_ht', 'result', 'total', 'total_ht' or None.
    Team totals ("Total Goals by X"), BTTS in both halves, 2nd-half and handicap markets have very
    different prices and must never be read as the main market."""
    low = " " + str(text or "").lower().replace("½", "1/2") + " "
    combo = ("&" in low) or (" and " in low)
    first_half = any(t in low for t in ("1st half", "first half", " 1h "))
    bad = any(w in low for w in _KAMBI_BAD_WORDS)
    if bad:
        return None
    if ("both teams to score" in low or "both teams score" in low or " btts " in low) and not combo:
        return "btts_ht" if first_half else "btts"
    if combo:
        return None
    if "total goals" in low or "goals over/under" in low or "over/under goals" in low:
        return "total_ht" if first_half else "total"
    if any(t in low for t in ("full time", "match result", "1x2", "match odds", "3-way")) and not first_half and "half time" not in low:
        return "result"
    return None


def _kambi_event_live(offer_or_event: Dict[str, Any]) -> bool:
    """True when the Kambi event is already running/finished (live prices are not pre-match quotes)."""
    evs = []
    if isinstance(offer_or_event, dict):
        evs = list(offer_or_event.get("events") or [])
        if offer_or_event.get("state") or offer_or_event.get("id"):
            evs.append(offer_or_event)
    for e in evs:
        if str((e or {}).get("state") or "").upper() in {"STARTED", "FINISHED", "LIVE"}:
            return True
    return False


def _extract_kambi_team_specials(offer: Dict[str, Any]) -> Dict[str, float]:
    """Parse observed Kambi special markets from one event offer payload.

    Kambi labels are not identical across brands.  Keep the parser permissive
    on wording but strict on the actual selection: only observed outcome odds
    are returned; no synthetic/multiplied prices are ever created.
    """
    out: Dict[str, float] = {}
    for bo in (offer or {}).get("betOffers") or []:
        crit = str((bo.get("criterion") or {}).get("label", "") or "")
        low = crit.lower().replace("½", "1/2")
        outcomes = bo.get("outcomes") or []
        period = str(bo.get("period") or bo.get("betOfferType", {}).get("name") or "").lower()
        combined_market_text = f"{low} {period}"
        is_first_half = any(t in combined_market_text for t in (
            "1st half", "first half", "1st-half", "first-half", "1h",
            "half time", "halftime", "1. half", "1 half",
        ))
        is_btts = any(t in low for t in (
            "both teams to score", "both teams score", "both to score", "btts",
        ))
        is_combo_criterion = is_btts and any(t in low for t in (
            "total goals", "over/under", "over 2.5", "and total", "& total",
        ))

        for oc in outcomes:
            label = str(oc.get("label") or oc.get("type") or "")
            olow = label.lower().strip()
            try:
                raw_odds = float(oc.get("odds", 0) or 0)
            except (TypeError, ValueError):
                continue
            # Kambi API normally returns milli-decimal (e.g. 1850 -> 1.85),
            # but a few white-label mirrors expose decimal already.
            odds = raw_odds / 1000.0 if raw_odds > 100 else raw_odds
            if odds <= 1.05 or odds > 100.0:
                continue

            raw_line = oc.get("line")
            try:
                line = float(raw_line) / 1000.0 if raw_line not in (None, "", 0) else _line_from(label, 0.0)
            except (TypeError, ValueError):
                line = _line_from(label, 0.0)

            outcome_text = f"{low} {olow}"
            positive_yes = (
                olow in {"yes", "ja"}
                or olow.startswith("yes ")
                or " yes " in f" {olow} "
            )

            # Exact BTTS full-time / first-half Yes (strict criterion only).
            _kk = _kambi_kind(crit)
            if _kk in ("btts", "btts_ht") and positive_yes:
                is_first_half = _kk == "btts_ht"
                key = "btts_yes_ht" if is_first_half else "btts_yes"
                if odds > out.get(key, 0):
                    out[key] = round(odds, 3)

            # Observed BTTS + Over 2.5 combined market only.  Some brands put
            # the 2.5 line in oc.line and label the outcome merely "Yes & Over".
            _has_btts = any(t in outcome_text for t in (
                "both teams to score", "both teams score", "both to score", "btts"
            ))
            _has_over_word = any(t in outcome_text for t in ("over", "2.5 or more", "3 or more"))
            _has_25_text = bool(re.search(r"(?:over|o)\s*2[\.,]5", outcome_text)) or "2.5 or more" in outcome_text
            _has_25_line = abs(line - 2.5) <= 0.11
            _positive_combo = positive_yes or "yes & over" in outcome_text or "yes and over" in outcome_text
            if _has_btts and (_has_25_text or (_has_over_word and _has_25_line)) and _positive_combo:
                if odds > out.get("btts_over25_combo", 0):
                    out["btts_over25_combo"] = round(odds, 3)

            # First-half Over 1.5 goals.  Period can be encoded either in the
            # criterion or in the offer metadata, line either in label or oc.line.
            goal_market = any(t in low for t in (
                "total goals", "goals over/under", "over/under goals", "goals", "total"
            ))
            is_over = olow.startswith("over") or str(oc.get("type") or "").upper() in {"O", "OVER"}
            if _kambi_kind(crit) == "total_ht" and is_over and abs(line - 1.5) <= 0.11:
                if odds > out.get("over_15_ht", 0):
                    out["over_15_ht"] = round(odds, 3)
    return out


def fetch_kambi_team_specials(home: str, away: str, brand: str = "ub") -> Dict[str, float]:
    """Observed Kambi team/special prices used when Pinnacle specials are blocked.

    Returns only bookmaker-observed prices; it never synthesizes a combo from
    separate markets. Supported keys: btts_yes, btts_yes_ht,
    btts_over25_combo, over_15_ht.
    """
    event_id = None
    host_used = None
    for host in _KAMBI_HOSTS:
        _lk = (host, brand)
        if _lk not in _KAMBI_LIST_CACHE:
            _KAMBI_LIST_CACHE[_lk] = _get_json(
                f"{host}/offering/v2018/{brand}/listView/football/all/all/all/matches.json",
                params={"lang": "en_GB", "market": "GB"},
            )
        data = _KAMBI_LIST_CACHE.get(_lk)
        if not data:
            continue
        for ev in data.get("events") or []:
            e = ev.get("event") or ev
            name = e.get("name") or e.get("englishName") or ""
            home_n = e.get("homeName") or ""
            away_n = e.get("awayName") or ""
            combo = f"{home_n} {away_n}".strip() or name.replace(" - ", " ")
            if _event_pair_match(e, home, away):
                event_id = e.get("id")
                host_used = host
                break
        if event_id:
            break
    if not event_id or not host_used:
        return {}

    _ok = (host_used, brand, str(event_id))
    offer, _ = _kambi_prop_offer(_ok)
    if not offer:
        return {}
    return _extract_kambi_team_specials(offer)

def collect_extra_corner_odds(fixtures: List[Dict[str, str]], log: Optional[Callable[[str], Any]] = None, max_matches: int = 24) -> List[Dict[str, Any]]:
    """Collect observed match-total corner odds from Kambi brands, bounded for runtime."""
    def _log(m):
        if log:
            try: log(m)
            except Exception: pass
    best={}
    checked=0
    matched=set()
    for fx in (fixtures or [])[:max_matches]:
        home=str(fx.get("home","")).strip(); away=str(fx.get("away","")).strip()
        if not home or not away: continue
        checked += 1
        for brand in _KAMBI_BRANDS:
            try: rows=fetch_kambi_match_corners(home,away,brand=brand) or []
            except Exception: rows=[]
            for row in rows:
                key=(_norm_name(home),_norm_name(away),round(float(row.get("line") or 0),2))
                prev=best.get(key)
                if prev is None or float(row.get("odds") or 0) > float(prev.get("odds") or 0):
                    best[key]=row
                matched.add(f"{home} vs {away}")
            if rows:
                break
    out=list(best.values())
    _log(f"   🔵 Extra Corner Odds: {len(out)} Linien · {len(matched)} Matches · {checked} Fixtures geprüft")
    return out

# ==================================================================
# Einheitliche Sammel-Funktion: probiert alle Quellen der Reihe nach.
# ==================================================================
# ==================================================================
# QUELLE: Oddspedia (Aggregator, Player-Props / Spezialmärkte)
#   Oeffentliche JSON-API; aggregiert viele Buchmacher inkl. Player-Props.
# ==================================================================
_ODDSPEDIA_HOSTS = ["https://oddspedia.com", "https://www.oddspedia.com"]
_ODDSPEDIA_LIST_CACHE: Dict[str, Any] = {}
_ODDSPEDIA_ODDS_CACHE: Dict[tuple, Any] = {}


def fetch_oddspedia_player_props(home: str, away: str) -> List[Dict[str, Any]]:
    """Best-effort Player-Props von Oddspedia (Aggregator-JSON)."""
    props: List[Dict[str, Any]] = []
    match_id = None
    host_used = None
    for host in _ODDSPEDIA_HOSTS:
        if host not in _ODDSPEDIA_LIST_CACHE:
            _ODDSPEDIA_LIST_CACHE[host] = _get_json(
                f"{host}/api/v1/getMatchList",
                params={"sport": "football", "type": "upcoming", "language": "en"},
            )
        data = _ODDSPEDIA_LIST_CACHE.get(host)
        if not data:
            continue
        rows = (data.get("data") or {}).get("matchList") or data.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("matches", [])
        for mt in rows or []:
            name = f"{mt.get('ht','')} {mt.get('at','')}" or mt.get("name", "")
            if _team_pair_match(mt.get("ht"), mt.get("at"), home, away):
                match_id = mt.get("id") or mt.get("matchId")
                host_used = host
                break
        if match_id:
            break
    if not match_id or not host_used:
        return []

    _mk = (host_used, str(match_id))
    if _mk not in _ODDSPEDIA_ODDS_CACHE:
        _ODDSPEDIA_ODDS_CACHE[_mk] = _get_json(
            f"{host_used}/api/v1/getMatchOdds",
            params={"matchId": match_id, "oddType": "player", "language": "en"},
        )
    offers = _ODDSPEDIA_ODDS_CACHE.get(_mk)
    if not offers:
        return []
    match_name = f"{home} vs {away}"
    market_rows = (offers.get("data") or {}).get("markets") or offers.get("data") or []
    for mk in market_rows if isinstance(market_rows, list) else []:
        label = str(mk.get("name") or mk.get("marketName") or "")
        cat = map_category(label)
        if cat == "other":
            continue
        for oc in mk.get("outcomes") or mk.get("selections") or []:
            player = oc.get("player") or oc.get("participant") or oc.get("name") or ""
            from netrattler_prop_routing import labelled_over_line
            side = oc.get("side") or oc.get("selection") or oc.get("label") or oc.get("type") or ""
            raw_line = oc.get("line") if oc.get("line") is not None else oc.get("handicap")
            line = labelled_over_line(side, raw_line, cat, label)
            if line is None:
                continue
            try:
                odds = float(oc.get("odds") or oc.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if not player or odds <= 1.20:
                continue
            if not _valid_player_candidate(player, home, away):
                continue
            props.append({
                "player": str(player), "team": "", "match": match_name, "league": "",
                "market": label, "category": cat, "line": line, "side": "over",
                "odds": odds, "source": "oddspedia",
            })
    return props


# ==================================================================
# QUELLE: FootyMetrics (Fussball-Player-Props)
# ==================================================================
def fetch_footymetrics_player_props(home: str, away: str) -> List[Dict[str, Any]]:
    """Disabled pending a separately verified data license and documented API.

    Keep the callable for compatibility; never probe guessed endpoints.
    """
    return []


def _prioritized_kambi_receipt_rows(eligible):
    """Order bounded lookups by distinct candidate legs per exact requested fixture.

    This is scheduling only: raw observations (including conflicts and brand
    duplicates) still enter the resolver together. No source IDs are inferred.
    """
    from netrattler_kambi_builder_receipt import _id, _stamp

    groups = {}
    ungrouped = []
    for key in sorted(eligible):
        rows = eligible[key]
        target = rows[0].get("_kambi_target")
        match = rows[0].get("match")
        kickoff = _stamp(target.get("kickoff")) if isinstance(target, dict) else None
        native = target.get("native", {}) if isinstance(target, dict) else {}
        if (not kickoff or not isinstance(match, str) or " vs " not in match
                or not isinstance(native, dict)
                or ("native" in target and (not all(_id(native.get(field))
                    for field in ("fixture_id", "home_id", "away_id"))
                    or _id(native["home_id"]) == _id(native["away_id"])))
                or any(not _id(value) for value in native.values())):
            # Keep malformed candidates for the existing fail-closed resolver.
            ungrouped.extend(rows)
            continue
        group = (kickoff.isoformat(), match, tuple(sorted((field, _id(value)) for field, value in native.items())))
        groups.setdefault(group, []).append(rows)

    ordered = []
    for group in sorted(groups, key=lambda group: (-len(groups[group]), group)):
        for rows in groups[group]:
            ordered.extend(rows)
    return ordered + ungrouped


def collect_extra_player_props(
    fixtures: List[Dict[str, str]],
    log: Optional[Callable[[str], Any]] = None,
    max_matches: int = 60,
    prepare_receipts=None,
) -> List[Dict[str, Any]]:
    """Collect real player props with category-depth first, not raw row count.

    Kambi brands do not expose identical player markets. We therefore merge a few
    brands per selected match and then add 1xbet/Oddspedia only when
    they contribute additional categories. Everything is deduped by player+market+line.
    """
    from collections import Counter
    from netrattler_prop_routing import SourceOrder, validate_prop
    source_order = SourceOrder()

    def _log(m):
        if log:
            try:
                log(m)
            except Exception:
                pass

    out_best: Dict[tuple, Dict[str, Any]] = {}
    native_candidates: Dict[tuple, List[Dict[str, Any]]] = {}
    per_source: Dict[str, int] = {}
    per_cat: Counter = Counter()
    matched_matches = set()
    x1_observations = Counter()

    import threading as _th
    _lock = _th.Lock()

    def _add(rows, home, away, league, source_name):
        with _lock:
            return _add_locked(rows, home, away, league, source_name)

    def _add_locked(rows, home, away, league, source_name):
        added = 0
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            row = dict(row)
            row["league"] = row.get("league") or league or ""
            row["match"] = row.get("match") or f"{home} vs {away}"
            cat = row.get("category") or map_category(row.get("market", ""))
            row["category"] = cat
            row, reason = validate_prop(row, home, away)
            if row is None or not _valid_player_candidate(row.get("player", ""), home, away):
                continue
            odds, line = row["odds"], row["line"]
            row["source"] = source_name
            key = (_norm_name(row.get("player", "")), _norm_name(row.get("match", "")), cat, round(line, 2))
            if prepare_receipts is not None and row.get("_kambi_observation"):
                native_candidates.setdefault(key, []).append(row)
            prev = out_best.get(key)
            if prev is None or float(prev.get("odds") or 0) < odds:
                out_best[key] = row
            added += 1
            per_cat[cat] += 1
        if added:
            per_source[source_name] = per_source.get(source_name, 0) + added
            matched_matches.add(f"{home} vs {away}")
        return added

    desired_depth = {"sot", "shots", "fouls", "fouls_won", "tackles_committed", "tackles_received", "yellow_cards", "score", "assist"}

    def _fetch(source, fn, home, away):
        import time
        started=time.monotonic();error=""
        try: raw=fn() or []
        except Exception as exc:
            error=type(exc).__name__;raw=[]
        accepted=[];rejected=Counter()
        for item in raw if isinstance(raw,list) else []:
            if not isinstance(item,dict):
                rejected["invalid_shape"]+=1;continue
            item=dict(item);item["category"]=item.get("category") or map_category(item.get("market",""))
            row,reason=validate_prop(item,home,away)
            if row is not None and _valid_player_candidate(row.get("player",""),home,away):accepted.append(row)
            else:rejected[reason or "invalid_player"]+=1
        source_order.record(source,accepted,len(raw),int((time.monotonic()-started)*1000),error,rejected)
        return accepted

    # Wall-clock budget: a busy Saturday (29+ fixtures) must never push the
    # whole tip run past the workflow timeout and lose every tip.
    import os as _os_b, time as _time_b
    _budget = float(_os_b.environ.get("NETRATTLER_PROP_BUDGET_SEC", "540") or 540)
    _t0 = _time_b.time()

    def _do_fixture(fx):
        if _time_b.time() - _t0 > _budget:
            return
        home = str(fx.get("home", "")).strip()
        away = str(fx.get("away", "")).strip()
        league = str(fx.get("league", "")).strip()
        if not home or not away:
            return

        local_cats = set()
        target = fx.get("_kambi_target") if "_kambi_target" in fx else kambi_target_context(fx)
        if prepare_receipts is not None:
            from netrattler_kambi_builder_receipt import _stamp
            if not isinstance(target, dict) or _stamp(target.get("kickoff")) is None:
                target = None
        # Receipt preparation is the production path. Missing/ambiguous target
        # kickoff must not fall back to a names-only Kambi event.
        brands = source_order.ordered(_KAMBI_BRANDS, prefix="kambi_") if prepare_receipts is None or target else []
        # Kambi market depth differs by brand. Merge brands but stop early once
        # a match already has broad coverage, keeping runtime bounded.
        for brand in brands:
            if _time_b.time() - _t0 > _budget: break
            if prepare_receipts is None:
                rows = _fetch(f"kambi_{brand}", lambda: fetch_kambi_player_props(home, away, brand=brand), home, away)
            else:
                rows = _fetch(f"kambi_{brand}", lambda: fetch_kambi_player_props(
                    home, away, brand=brand, expected_kickoff=target["kickoff"]), home, away)
                # Defensive check after detail decoding; a scalar quote alone
                # cannot represent the requested fixture in the receipt path.
                rows = [dict(r, _kambi_target=target) for r in rows
                        if isinstance(r.get("_kambi_observation"), dict)
                        and _stamp(r["_kambi_observation"].get("kickoff")) == _stamp(target["kickoff"])]
            _add(rows, home, away, league, f"kambi_{brand}")
            local_cats.update((r.get("category") or map_category(r.get("market", ""))) for r in rows if isinstance(r, dict))
            local_cats.discard("other")
            _has_tackle = bool(local_cats & {"tackles_committed", "tackles_received"})
            _has_foul = bool(local_cats & {"fouls", "fouls_won"})
            # Do not stop at the first brand just because it has five categories.
            # The screenshots/user target specifically needs contact markets, and
            # Kambi brands can expose different fouls/tackles menus for the same event.
            if len(local_cats & desired_depth) >= 6 and _has_tackle and _has_foul and len(rows) >= 10:
                break

        # 1xbet is the best chance for tackles/fouls/shots depth, so try it next.
        local_x1_observations = Counter()
        rows = _fetch("1xbet", lambda: fetch_1xbet_player_props(home, away, local_x1_observations), home, away) if _time_b.time()-_t0 <= _budget else []
        with _lock:
            x1_observations.update(local_x1_observations)
        _add(rows, home, away, league, "1xbet")
        local_cats.update((r.get("category") or map_category(r.get("market", ""))) for r in rows if isinstance(r, dict))

        # Aggregator fallbacks only if the match still lacks breadth.
        if desired_depth - local_cats:
            fallbacks={"oddspedia":fetch_oddspedia_player_props}
            for name in source_order.ordered(list(fallbacks)):
                if _time_b.time()-_t0 > _budget: break
                rows = _fetch(name, lambda: fallbacks[name](home, away), home, away)
                _add(rows, home, away, league, name)
                local_cats.update((r.get("category") or map_category(r.get("market", ""))) for r in rows if isinstance(r, dict))
    _workers = max(1, int(_os_b.environ.get("NETRATTLER_PROP_WORKERS", "4") or 4))
    _fx_list = list((fixtures or [])[:max_matches])
    if _workers == 1:
        for _fx in _fx_list:
            _do_fixture(_fx)
    else:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=_workers) as _pool:
            list(_pool.map(lambda _f: _do_fixture(_f), _fx_list))
    if _time_b.time() - _t0 > _budget:
        _log(f"   ⏱ Prop-Budget {int(_budget)}s erreicht - Rest uebersprungen")

    # --- Transfermarkt Nationalteam-Kandidaten (kein odds, nur Struktur) ---
    try:
        from netrattler_transfermarkt_props import fetch_transfermarkt_nt_props, is_international_match
        _tm_added = 0
        for fx in (fixtures or [])[:max_matches]:
            home = str(fx.get("home", "")).strip()
            away = str(fx.get("away", "")).strip()
            league = str(fx.get("league", "")).strip()
            if not home or not away:
                continue
            if not is_international_match(league):
                continue
            _tm_rows = fetch_transfermarkt_nt_props(home, away, league=league, log=log)
            for row in _tm_rows:
                cat = row.get("category") or map_category(row.get("market", ""))
                if cat == "other":
                    continue
                row["category"] = cat
                # Nur einfügen wenn noch kein echter Prop für diesen Spieler+Markt existiert
                key = (_norm_name(row.get("player", "")), _norm_name(row.get("match", "")), cat, round(float(row.get("line") or 0.5), 2))
                if key not in out_best:
                    out_best[key] = row
                    _tm_added += 1
                    per_cat[cat] += 1
        if _tm_added:
            _log(f"   🌍 TM-NT: {_tm_added} Nationalteam-Kandidaten hinzugefügt")
    except Exception as _tm_exc:
        _log(f"   🌍 TM-NT: Fehler {str(_tm_exc)[:80]}")

    if prepare_receipts is not None and native_candidates:
        # Keep the best complete quote, not an anonymous higher price. If none
        # can be verified, leave the original ranking and gate behavior intact.
        eligible = {}
        for key, candidates in native_candidates.items():
            first = candidates[0]
            target = first.get("_kambi_target")
            if (not isinstance(target, dict) or any(
                    r.get("_kambi_target") != target or r.get("match") != first.get("match")
                    for r in candidates)):
                # The legacy display key can collide across distinct requested
                # fixtures. Do not choose a price from either target.
                out_best.pop(key, None)
                continue
            eligible[key] = candidates
        if len(eligible) != len(native_candidates):
            _log(f"   Kambi requested-target conflicts blocked={len(native_candidates)-len(eligible)}")
        if eligible:
            prepare_receipts(_prioritized_kambi_receipt_rows(eligible))
        for key, candidates in eligible.items():
            verified = [r for r in candidates if r.get("quote_id") and r.get("quote_observed") is True]
            if verified:
                out_best[key] = max(verified, key=lambda r: (r["odds"], r["quote_id"]))
    out = [{k: v for k, v in row.items() if k not in ("_kambi_observation", "_kambi_target")} for row in out_best.values()]
    per_source = Counter(str(r.get("source") or "unknown") for r in out if not r.get("_no_real_odds"))
    mirror_counts = Counter(str(r["bookmaker_host"]) for r in out if r.get("source") == "1xbet" and r.get("bookmaker_host"))
    if mirror_counts:
        _log("   🔎 1xBet-Mirror-Herkunft (finale Props): " + ", ".join(f"{host}={count}" for host, count in sorted(mirror_counts.items())))
    if x1_observations:
        _log("   1x source-observation audit (diagnostic only): " + ", ".join(f"{key}={value}" for key, value in sorted(x1_observations.items())))
    per_cat = Counter(r.get("category") for r in out if not r.get("_no_real_odds"))
    collect_extra_player_props.last_source_report = source_order.report()
    _log("   🔎 Prop-Quellenbewertung: " + str(collect_extra_player_props.last_source_report))
    try:
        import os as _os
        import requests as _rq
        _u = (_os.getenv("SUPABASE_URL") or "").rstrip("/")
        _k = _os.getenv("SUPABASE_SERVICE_ROLE_KEY") or _os.getenv("SUPABASE_KEY") or ""
        if _u and _k:
            _rq.post(f"{_u}/rest/v1/netrattler_card_diag", timeout=8,
                     headers={"apikey": _k, "Authorization": f"Bearer {_k}", "Content-Type": "application/json"},
                     json={"info": {"probe": "prop_fetch_paths", "paths": FETCH_PATHS,
                                    "per_source": dict(per_source), "per_cat": dict(per_cat), "unique": len(out),
                                    "source_ranking": collect_extra_player_props.last_source_report}})
    except Exception:
        pass
    try:
        if X1_SNAPSHOT:
            import os as _os2
            import requests as _rq2
            _u2 = (_os2.getenv("SUPABASE_URL") or "").rstrip("/")
            _k2 = _os2.getenv("SUPABASE_SERVICE_ROLE_KEY") or _os2.getenv("SUPABASE_KEY") or ""
            if _u2 and _k2:
                _rq2.post(f"{_u2}/rest/v1/x1_player_snapshots", timeout=20,
                          headers={"apikey": _k2, "Authorization": f"Bearer {_k2}",
                                   "Content-Type": "application/json", "Prefer": "return=minimal"},
                          json=list(X1_SNAPSHOT))
    except Exception:
        pass
    if per_source:
        summary = ", ".join(f"{k}={v}" for k, v in sorted(per_source.items()))
        cats = ", ".join(f"{k}={v}" for k, v in per_cat.most_common())
        _log(f"   🔌 Extra-Prop-Quellen: {summary} · unique={len(out)} · matches={len(matched_matches)}")
        _log(f"   🔌 Extra-Prop-Kategorien: {cats}")
    else:
        _log(f"   🔌 Extra-Prop-Quellen: 0 Props aus {min(len(fixtures or []), max_matches)} geprüften Fixtures")
    return out


__all__ = [
    "fetch_kambi_player_props",
    "fetch_kambi_match_corners",
    "fetch_kambi_team_specials",
    "collect_extra_corner_odds",
    "fetch_1xbet_player_props",
    "fetch_oddspedia_player_props",
    "fetch_footymetrics_player_props",
    "collect_extra_player_props",
    "map_category",
    "fetch_transfermarkt_nt_props",
]
