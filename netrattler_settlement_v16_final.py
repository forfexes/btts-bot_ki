#!/usr/bin/env python3
"""
NETRATTLER Settlement FINAL V25 MULTISOURCE
===============================

Dateiname bleibt absichtlich stabil: netrattler_settlement_v16_final.py

Wesentliche Fixes:
- stabile Settlement-ID pro Tipp (kein neues Duplikat bei jedem Run)
- wertet eine Combo/Builder als EINEN Tipp aus, Legs nur intern
- lädt echte Builder aus netrattler_builder_picks
- flexible Player-Stats-Auswertung: Shots, SOT, Fouls, Fouls Won,
  Tackles, Karten, Tore, Assists und Corners
- korrekter Profit/ROI auf Basis des Einsatzes
- Reports nur für neu abgeschlossene Tipps, nicht bei jedem Run erneut
- Gruppe für Gruppe: Heute, 7 Tage, Monat, Jahr, All Time
- dedupliziert historische Alt-Settlements nach tip_id
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import time
import re
import unicodedata
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests
from urllib.parse import quote as _url_quote

try:
    from netrattler_identity_hub import teams_match as _identity_teams_match
except Exception:
    _identity_teams_match = None

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
TG_TOKEN = os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or ""
TG_DEFAULT = os.getenv("TELEGRAM_CHAT_ID") or ""
ALLSPORTS_API_KEY = os.getenv("ALLSPORTS_API_KEY") or ""
FOOTBALL_DATA_API_KEYS = [k.strip() for k in (os.getenv("FOOTBALL_DATA_API_KEYS") or os.getenv("FOOTBALL_DATA_API_KEY") or "").split(",") if k.strip()]
FOOTBALLDATA_IO_API_KEY = os.getenv("FOOTBALLDATA_IO_API_KEY") or ""
RESULT_HTTP_TIMEOUT = int(os.getenv("RESULT_HTTP_TIMEOUT", "8"))
RESULT_USE_SOFASCORE = os.getenv("RESULT_USE_SOFASCORE", "false").lower() in {"1", "true", "yes", "on"}
RESULT_USE_ESPN = os.getenv("RESULT_USE_ESPN", "true").lower() not in {"0", "false", "no"}
RESULT_USE_OPENLIGADB = os.getenv("RESULT_USE_OPENLIGADB", "true").lower() not in {"0", "false", "no"}
DAYS = int(os.getenv("SETTLEMENT_DAYS", "14"))
LIMIT = int(os.getenv("SETTLEMENT_LIMIT", "1200"))
UPDATE_SOURCE_TIPS = os.getenv("UPDATE_SOURCE_TIPS", "true").lower() not in {"0", "false", "no"}
SEND_PENDING_SUMMARY = os.getenv("SEND_PENDING_SUMMARY", "false").lower() in {"1", "true", "yes"}
ESPN_DISABLE_AFTER_FORBIDDEN = os.getenv("ESPN_DISABLE_AFTER_FORBIDDEN", "true").lower() not in {"0", "false", "no"}
_ESPN_DISABLED_FOR_RUN = False
NOW = datetime.now(timezone.utc)
TODAY = NOW.date()
TODAY_S = TODAY.isoformat()

GROUPS = {
    "btts": os.getenv("TELEGRAM_GROUP_BTTS") or TG_DEFAULT,
    "over25": os.getenv("TELEGRAM_GROUP_OVER25") or TG_DEFAULT,
    "combo": os.getenv("TELEGRAM_GROUP_COMBO") or TG_DEFAULT,
    "combo_multi": os.getenv("TELEGRAM_GROUP_COMBOS") or os.getenv("TELEGRAM_GROUP_COMBO") or TG_DEFAULT,
    "btts_ht": os.getenv("TELEGRAM_GROUP_BTTS_HT") or TG_DEFAULT,
    "over15_ht": os.getenv("TELEGRAM_GROUP_OVER15_HT") or os.getenv("TELEGRAM_GROUP_BTTS_HT") or os.getenv("TELEGRAM_GROUP_STATS") or TG_DEFAULT,
    "builder": os.getenv("TELEGRAM_GROUP_BUILDER") or os.getenv("TELEGRAM_GROUP_PLAYER_PROPS") or os.getenv("TELEGRAM_GROUP_PROPS") or os.getenv("TELEGRAM_GROUP_STATS") or TG_DEFAULT,
    "props": os.getenv("TELEGRAM_GROUP_PLAYER_PROPS") or os.getenv("TELEGRAM_GROUP_PROPS") or os.getenv("TELEGRAM_GROUP_STATS") or TG_DEFAULT,
    "corners": os.getenv("TELEGRAM_GROUP_CORNERS") or os.getenv("TELEGRAM_GROUP_HZ_LIVE") or os.getenv("TELEGRAM_GROUP_STATS") or TG_DEFAULT,
    "1x2": os.getenv("TELEGRAM_GROUP_LATE_GOALS") or TG_DEFAULT,
    "scorer": os.getenv("TELEGRAM_GROUP_LATE_GOALS") or TG_DEFAULT,
    "stats": os.getenv("TELEGRAM_GROUP_STATS") or TG_DEFAULT,
    "default": TG_DEFAULT,
}

GROUP_ORDER = ["btts", "over25", "combo", "combo_multi", "btts_ht", "over15_ht", "1x2", "scorer", "builder", "props", "corners"]

# Nur tatsächlich gesendete Tipps. player_prop_db ist ein Kandidaten-/Datenpool und
# wird absichtlich NICHT komplett als Tipp ausgewertet.
TIP_TABLES = ["tips", "netrattler_builder_picks"]
RESULT_TABLES = {
    "match_results": ["match_date"],  # 🆕 Primär: SofaScore post-match (alle Ligen!)
    "international_results": ["date", "match_date", "Date", "game_date", "event_date"],
    "football_historical_matches": ["match_date", "Date", "game_date", "utc_date", "event_date"],
    # Gemessene Ecken + Tore (API-Football /fixtures/statistics und ESPN wonCorners); Seiten per Team-ID gemappt.
    "netrattler_api_corner_history": ["match_date"],
}
PLAYER_STATS_TABLES = {
    "player_match_stats": ["match_date", "date", "event_date", "created_at"],
    "sofascore_player_match_stats": ["match_date", "date", "event_date", "created_at"],
    # Live daily player logs are fresher than the older player_match_stats dataset.
    # These contain real fixture identities and measured values, not model forecasts.
    "player_game_log": ["match_date"],
    # API-Football Spieler-pro-Spiel (Tackles, Fouls, Fouls drawn, Shots, Cards) - echte Messwerte.
    "apif_player_match": ["match_date"],
    # Offener Datensatz olbauday/FPL-Core-Insights (Premier League + Europacup engl. Teams), gleiche Spaltennamen wie apif.
    "fplci_player_match": ["match_date"],
}


def _normalize_apif_row(row: Dict[str, Any]) -> Dict[str, Any]:
    row.setdefault("sot", row.get("shots_on"))
    row.setdefault("yellow_cards", row.get("yellow"))
    row.setdefault("fouls_won", row.get("fouls_drawn"))
    return row


MAX_SINGLE_ODDS = 100.0
MAX_COMBO_ODDS = 2000.0
MAX_OVER15_HT_ODDS = 4.5


def plausible_ticket_odds(group: str, odds: Any) -> bool:
    """Echte Dezimalquote? Altbestand enthaelt z.B. 189 statt 1.89 (US/Cent-Quote) -> nie in ROI/Profit."""
    try:
        value = float(str(odds).replace(",", "."))
    except (TypeError, ValueError):
        return False
    if value <= 1.0 or value > MAX_COMBO_ODDS:
        return False
    if group not in {"combo", "combo_multi", "builder"} and value >= MAX_SINGLE_ODDS:
        return False
    if group == "over15_ht" and value > MAX_OVER15_HT_ODDS:
        return False
    return True


def log(message: str, level: str = "INFO") -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [{level}] {message}", flush=True)


def hsh(*parts: Any) -> str:
    return hashlib.sha1("||".join(str(x or "") for x in parts).encode("utf-8")).hexdigest()


_NO_DECOMPOSE = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ı": "i"})


@lru_cache(maxsize=200000)
def _norm_cached(value: str) -> str:
    return _norm_uncached(value)


def norm(value: Any) -> str:
    return _norm_cached(str(value or ""))


def _norm_uncached(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").lower().strip())
    text = "".join(c for c in text if not unicodedata.combining(c))
    # NFKD does not decompose these; without the mapping "Vanløse" became "vanl se".
    text = text.translate(_NO_DECOMPOSE)
    text = text.replace("&", " and ")
    aliases = {"munchen": "munich", "koln": "cologne", "praha": "prague", "wien": "vienna", "moskva": "moscow", "nurnberg": "nuremberg"}
    for source, target in aliases.items():
        text = re.sub(rf"\b{source}\b", target, text)
    text = re.sub(r"\b(fc|sc|cf|afc|fk|ac|club|de|the|team|women|wfc)\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def similarity(a: Any, b: Any) -> float:
    x, y = norm(a), norm(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    if x in y or y in x:
        return 0.88
    sx, sy = set(x.split()), set(y.split())
    return len(sx & sy) / max(1, len(sx | sy))


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def anyv(row: Dict[str, Any], keys: Sequence[str], default: Any = "") -> Any:
    if not isinstance(row, dict):
        return default
    for key in keys:
        if row.get(key) not in (None, ""):
            return row[key]
    return default


def unpack(row: Dict[str, Any]) -> Dict[str, Any]:
    output: Dict[str, Any] = {}
    if not isinstance(row, dict):
        return output
    for key in ("tip_payload", "payload", "raw", "data"):
        value = row.get(key)
        if isinstance(value, dict):
            output.update(value)
    output.update(row)
    from netrattler_scorer_identity import recover
    return recover(output)


def parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def row_date(row: Dict[str, Any]) -> str:
    data = unpack(row)
    for key in (
        "match_date", "date", "Date", "game_date", "event_date", "sent_date",
        "ko", "kickoff", "kickoff_at", "event_time", "commence_time", "created_at",
    ):
        parsed = parse_dt(data.get(key))
        if parsed:
            return parsed.date().isoformat()
    return TODAY_S


def headers(prefer: str = "return=representation") -> Dict[str, str]:
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": prefer,
    }


def sb_get(table: str, params: Dict[str, str], quiet: bool = True, *, observation_read=None) -> List[Dict[str, Any]]:
    if not SUPABASE_URL or not SUPABASE_KEY:
        if observation_read is not None: observation_read["complete"] = False
        return []
    try:
        response = requests.get(
            f"{SUPABASE_URL}/rest/v1/{table}", headers=headers(), params=params, timeout=30
        )
        if response.status_code >= 400:
            if observation_read is not None: observation_read["complete"] = False
            if not quiet:
                log(f"GET {table} {response.status_code}: {response.text[:180]}", "WARN")
            return []
        rows = response.json() if response.text else []
        if observation_read is not None:
            _verify_observation_page(response, params, rows, observation_read)
            if not isinstance(rows, list) or any(not isinstance(x, dict) for x in rows):
                return []
        return rows
    except Exception as exc:
        if observation_read is not None: observation_read["complete"] = False
        if not quiet:
            log(f"GET {table}: {exc}", "WARN")
        return []



# Unique tie-breaker per paged table. Offset paging over a non-unique sort key (settled_at,
# date) returns pages in unstable order: rows get skipped/duplicated between pages, the settlement
# then treats ~900 existing rows as new and rewrites them every run (and misreads their status).
_PAGE_TIEBREAK = {
    "tips": "id",
    "netrattler_builder_picks": "builder_id",
    "netrattler_card_diag": "id",
}


def _stable_page_order(table: str, params: Dict[str, str]) -> Dict[str, str]:
    key = _PAGE_TIEBREAK.get(table)
    if not key:
        return params
    order = str(params.get("order") or "").strip()
    cols = [part.split(".")[0] for part in order.split(",") if part.strip()]
    if key not in cols:
        params["order"] = f"{order},{key}.asc" if order else f"{key}.asc"
    return params


def sb_get_keyset(table: str, key: str, params: Dict[str, str], max_rows: int = 20000,
                  page_size: int = 500, retries: int = 3) -> Optional[List[Dict[str, Any]]]:
    """Keyset paging over a unique, indexed key (PK). Stable and fast on wide rows, unlike
    OFFSET + ORDER BY on a non-unique column. Returns None if a page fails after retries
    (callers must not treat a truncated history as complete)."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        return []
    output: List[Dict[str, Any]] = []
    last: Optional[str] = None
    while len(output) < max_rows:
        page_params = {k: v for k, v in (params or {}).items() if k not in {"order", "limit", "offset"}}
        page_params["order"] = f"{key}.asc"
        page_params["limit"] = str(min(page_size, max_rows - len(output)))
        if last is not None:
            page_params[key] = f"gt.{last}"
        page = None
        for attempt in range(retries):
            try:
                response = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=headers(),
                                        params=page_params, timeout=60)
                if response.status_code < 400:
                    page = response.json() if response.text else []
                    break
                log(f"GET {table} keyset {response.status_code}: {response.text[:120]}", "WARN")
                # Permanent client/quota failures cannot succeed by retrying the same read.
                # Return None even after earlier successful pages: callers must abort.
                if 400 <= response.status_code < 500 and response.status_code not in (408, 429):
                    return None
            except Exception as exc:
                log(f"GET {table} keyset: {str(exc)[:120]}", "WARN")
            time.sleep(2 * (attempt + 1))
        if page is None:
            return None
        if not page:
            break
        output.extend(page)
        last = str(page[-1].get(key))
        if len(page) < int(page_params["limit"]):
            break
    return output


def _verify_observation_page(response, params, rows, state):
    """Without extra requests, only accept logically complete range evidence."""
    try:
        offset, ask = int(params["offset"]), int(params["limit"])
        if response.status_code not in (200, 206) or not isinstance(rows, list) or any(not isinstance(x, dict) for x in rows) or len(rows) > ask:
            raise ValueError()
        value = response.headers.get("Content-Range", "")
        full = re.fullmatch(r"(\d+)-(\d+)/(\d+|\*)", value)
        empty = re.fullmatch(r"\*/(\d+)", value)
        if not rows:
            if not empty or int(empty[1]) != offset:
                raise ValueError()
        else:
            if not full or int(full[1]) != offset or int(full[2]) != offset + len(rows)-1:
                raise ValueError()
            total = int(full[3]) if full[3] != "*" else None
            if total is not None and total < offset+len(rows):
                raise ValueError()
            if len(rows) < ask and total != offset+len(rows):
                raise ValueError()
    except (TypeError, ValueError, KeyError, AttributeError):
        state["complete"] = False


def sb_get_paged(table: str, params: Dict[str, str], max_rows: int = 10000, page_size: int = 1000, quiet: bool = True, *, observation_read=None) -> List[Dict[str, Any]]:
    """PostgREST paging: Supabase projects often cap one response at 1000 rows."""
    output: List[Dict[str, Any]] = []
    offset = 0
    base = _stable_page_order(table, dict(params or {}))
    base.pop("limit", None)
    base.pop("offset", None)
    while len(output) < max_rows:
        ask = min(page_size, max_rows - len(output))
        page_params = dict(base)
        page_params["limit"] = str(ask)
        page_params["offset"] = str(offset)
        page = (sb_get(table, page_params, quiet=quiet, observation_read=observation_read)
                if observation_read is not None else sb_get(table, page_params, quiet=quiet))
        if not page:
            break
        output.extend(page)
        if len(page) < ask:
            break
        offset += len(page)
        if observation_read is not None and table not in _PAGE_TIEBREAK:
            # Existing history reads have no proven unique stable paging order.
            observation_read["complete"] = False
    if observation_read is not None and len(output) >= max_rows:
        observation_read["complete"] = False
    return output
def sb_upsert(table: str, rows: Sequence[Dict[str, Any]], conflict: str) -> int:
    if not rows:
        return 0
    saved = 0
    for start in range(0, len(rows), 150):
        part = list(rows[start : start + 150])
        try:
            response = requests.post(
                f"{SUPABASE_URL}/rest/v1/{table}",
                headers=headers("resolution=merge-duplicates,return=minimal"),
                params={"on_conflict": conflict},
                data=json.dumps(part, ensure_ascii=False, default=str),
                timeout=35,
            )
            if response.status_code in (200, 201, 204):
                saved += len(part)
            elif (
                table in {"netrattler_group_stats", "netrattler_performance_stats"}
                and response.status_code == 400
                and '"code":"PGRST204"' in response.text.replace(" ", "")
                and "'priced' column" in response.text
            ):
                # Legacy stats tables lack the optional priced column.
                # Retry only this known schema mismatch, preserving all other metrics.
                legacy_part = [{k: v for k, v in row.items() if k != "priced"} for row in part]
                retry = requests.post(
                    f"{SUPABASE_URL}/rest/v1/{table}",
                    headers=headers("resolution=merge-duplicates,return=minimal"),
                    params={"on_conflict": conflict},
                    data=json.dumps(legacy_part, ensure_ascii=False, default=str),
                    timeout=35,
                )
                if retry.status_code in (200, 201, 204):
                    saved += len(part)
                    log(f"UPSERT {table}: legacy schema fallback without priced ({len(part)} rows)")
                else:
                    log(f"UPSERT {table} fallback {retry.status_code}: {retry.text[:220]}", "WARN")
            else:
                log(f"UPSERT {table} {response.status_code}: {response.text[:220]}", "WARN")
        except Exception as exc:
            log(f"UPSERT {table}: {exc}", "WARN")
    return saved


def sb_patch(table: str, column: str, value: Any, payload: Dict[str, Any]) -> bool:
    if not value:
        return False
    try:
        response = requests.patch(
            f"{SUPABASE_URL}/rest/v1/{table}",
            headers=headers("return=minimal"),
            params={column: f"eq.{value}"},
            data=json.dumps(payload, ensure_ascii=False, default=str),
            timeout=20,
        )
        return response.status_code in (200, 204)
    except Exception:
        return False


def sb_patch_in(table: str, column: str, values: Sequence[Any], payload: Dict[str, Any]) -> int:
    """Batch PATCH using PostgREST in.(...) filter; returns number of requested rows on success."""
    vals = [str(v) for v in values if v not in (None, "")]
    if not vals:
        return 0
    changed = 0
    for start in range(0, len(vals), 100):
        part = vals[start:start + 100]
        # ids used here are numeric tip ids or SHA-like settlement ids; quote text safely.
        encoded = []
        for value in part:
            if value.isdigit():
                encoded.append(value)
            else:
                encoded.append('"' + value.replace('"', '\"') + '"')
        try:
            response = requests.patch(
                f"{SUPABASE_URL}/rest/v1/{table}",
                headers=headers("return=minimal"),
                params={column: "in.(" + ",".join(encoded) + ")"},
                data=json.dumps(payload, ensure_ascii=False, default=str),
                timeout=25,
            )
            if response.status_code in (200, 204):
                changed += len(part)
            else:
                log(f"PATCH-IN {table} {response.status_code}: {response.text[:180]}", "WARN")
        except Exception as exc:
            log(f"PATCH-IN {table}: {exc}", "WARN")
    return changed


STALE_VOID_DAYS = int(os.getenv("NETRATTLER_STALE_VOID_DAYS", "3"))


def stale_no_result(status: str, result: Any, tip_date: str, today: Any = None) -> bool:
    """Pending tip whose match ended >STALE_VOID_DAYS ago and for which no score was ever found
    (leagues without any result source). Counted as VOID, not as win/loss."""
    if status != "pending" or (isinstance(result, dict) and result.get("home_score") is not None):
        return False
    try:
        d = date.fromisoformat(str(tip_date)[:10])
    except ValueError:
        return False
    return ((today or NOW.date()) - d).days > STALE_VOID_DAYS


STALE_HARD_DAYS = int(os.getenv("NETRATTLER_STALE_HARD_DAYS", "6"))


def stale_unresolvable(status: str, tip_date: str, today: Any = None) -> bool:
    """Pending tip, das trotz vorhandenem Spielergebnis nach STALE_HARD_DAYS Tagen nicht bewertbar ist
    (fehlende Ecken-/Spielerstatistik, offene Combo-Legs). Wird VOID, nie win/loss geraten."""
    if status != "pending":
        return False
    try:
        d = date.fromisoformat(str(tip_date)[:10])
    except ValueError:
        return False
    return ((today or NOW.date()) - d).days > STALE_HARD_DAYS


def _genuine_void_reason(reason: Any) -> bool:
    text = norm(str(reason or ""))
    # An old "void: data missing" label is NOT genuine bookmaker evidence.
    # Previously the generic substring "void" made those mistakes permanent.
    if any(token in text for token in (
        "kein ergebnis nach", "nicht bewertbar nach", "daten fehlen",
        "ohne datenquelle", "score fehlt", "stats fehlen",
    )):
        return False
    genuine = (
        "cancel", "cancell", "abandon", "postpon", "annull", "abgesagt",
        "push", "walkover", "walk over", "w.o", "nicht angetreten",
        "spieler ohne einsatz", "unplausible odds",
    )
    return any(token in text for token in genuine)


def reconcile_pending_with_void_sources(existing: List[Dict[str, Any]], void_tip_ids: Any = None) -> int:
    """Do not promote a source VOID to settlements on a bare tip ID.

    Historical bulk stale closures used the exact same status as genuine
    bookmaker cancellations. Without match-specific cancellation or DNP proof,
    even a source-row status=void is insufficient to close a published tip.
    Evidence-based VOID is handled by settle_tip, not this legacy mass updater.
    """
    return 0


def reconcile_unpublished_builders(existing: List[Dict[str, Any]], unpublished_ids: Any = None) -> int:
    """Never VOID a Builder merely because its Telegram message ID is missing.

    Historical writer failures lost real published Telegram IDs. An absent
    receipt is not evidence that the pick was never published. Keep PENDING
    until reliable sporting result or confirmed non-appearance is available.
    """
    return 0


def repair_legacy_false_voids(existing: List[Dict[str, Any]]) -> int:
    """
    Reopens historical VOID rows that were actually unresolved/missing-data settlements.
    True cancellations/pushes remain VOID. This is deliberately conservative on evidence,
    but broad on the old bug: old settler used VOID for missing score/stats/open legs.
    """
    candidates = []
    tip_row_ids = []
    settlement_ids = []
    seen_tips = set()
    for row in existing:
        if normalized_status(row.get("status")) != "void":
            continue
        reason = row.get("reason")
        # Builder/Combo: der DNP-Beleg steht je Bein, nicht in der Sammelbegruendung
        # ("0/2 Legs gewonnen ... 2 void"). Solche Voids sind echt und bleiben.
        if _genuine_void_reason(reason) or _confirmed_all_void(row):
            continue
        tid = str(row.get("tip_id") or "")
        if not tid or tid in seen_tips:
            continue
        seen_tips.add(tid)
        candidates.append(row)
        settlement_ids.append(row.get("settlement_id"))
        payload = row.get("tip_payload") if isinstance(row.get("tip_payload"), dict) else {}
        if str(row.get("source_table") or payload.get("_table") or "") == "tips":
            rid = payload.get("id")
            if rid not in (None, ""):
                tip_row_ids.append(rid)

    if not candidates:
        return 0

    tip_payload = {
        "status": "pending", "result": None, "settled_at": None,
        "profit_units": None, "result_home": None, "result_away": None,
        "result_ht_home": None, "result_ht_away": None, "checked_at": None,
    }
    settlement_payload = {
        "status": "pending", "result_label": "⏳ PENDING",
        "profit": None, "profit_units": None, "settled_at": None,
    }
    changed_tips = sb_patch_in("tips", "id", tip_row_ids, tip_payload)
    changed_settlements = sb_patch_in("netrattler_settlements", "settlement_id", settlement_ids, settlement_payload)
    for row in candidates:
        row["status"] = "pending"
        row["result_label"] = "⏳ PENDING"
        row["profit"] = None
        row["profit_units"] = None
        row["settled_at"] = None
    log(f"Legacy-False-VOID Self-Heal: candidates={len(candidates)} tips={changed_tips} settlements={changed_settlements}")
    return len(candidates)


def restore_confirmed_voids(existing: List[Dict[str, Any]]) -> int:
    """Re-close builder/combo rows that the former self-heal wrongly reopened.

    Only rows whose stored legs ALL carry the evidenced non-appearance VOID are
    touched. Status only: no deletion, no Telegram message or edit."""
    priced: List[Dict[str, Any]] = []
    unpriced: List[Dict[str, Any]] = []
    for row in existing:
        if normalized_status(row.get("status")) != "pending" or not row.get("settlement_id"):
            continue
        legs = row.get("legs_payload")
        if not isinstance(legs, list) or len(legs) < as_int(row.get("leg_count"), 0):
            continue
        if not _confirmed_all_void(dict(row, status="void")):
            continue
        (priced if as_float(row.get("stake"), 0.0) > 0 else unpriced).append(row)
    restored = 0
    for rows, profit in ((priced, 0.0), (unpriced, None)):
        if not rows:
            continue
        payload = {"status": "void", "result_label": "↩️ VOID", "profit": profit,
                   "profit_units": profit, "settled_at": NOW.isoformat()}
        changed = sb_patch_in("netrattler_settlements", "settlement_id",
                              [r["settlement_id"] for r in rows], payload)
        if changed < len(rows):
            log(f"Void-Wiederherstellung unvollstaendig: {changed}/{len(rows)}", "WARN")
            continue
        for row in rows:
            row.update(payload)
        restored += len(rows)
    if restored:
        log(f"Belegte Alle-Beine-VOIDs wiederhergestellt: {restored}")
    return restored


def telegram(chat_id: str, text: str) -> bool:
    if not TG_TOKEN or not chat_id:
        return False
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text[:3900],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=20,
        )
        if not response.ok:
            log(f"TG {response.status_code}: {response.text[:180]}", "WARN")
        return response.ok
    except Exception as exc:
        log(f"TG: {exc}", "WARN")
        return False



_EDIT_LAST_BY_CHAT: Dict[str, float] = {}


def _photo_caption_from_settled_text(text: str) -> str:
    """Preserve EVERY character of the original photo caption.

    Telegram photo captions have a 1024-character limit. Never shorten,
    overwrite, or silently drop the user's originally published premium
    betting selection to squeeze in a settlement. An oversized edit is
    rejected; no second Telegram message is sent.
    """
    raw_original, marker, summary = str(text).partition("\n\n⸻⸻")
    plain = lambda value: html.unescape(re.sub(r"<[^>]*>", "", value)).strip()
    original = plain(raw_original)
    if not marker:
        caption = original
    else:
        summary = "⸻⸻" + plain(summary)
        caption = original + "\n\n" + summary
    if len(caption) > 1024:
        raise ValueError("original_photo_caption_cannot_fit_settlement_without_truncation")
    return caption

_LAST_EDIT_ERROR: Dict[str, str] = {}
# Audit the actual Telegram surface. A successful caption/text edit is NOT
# a proof that pixels in the original premium image have changed.
_LAST_EDIT_SURFACE: Dict[str, str] = {}


def _confirmed_telegram_edit(response, message_id: Any) -> bool:
    """Require a Telegram result referring to the exact original message."""
    if not response.ok:
        return False
    try:
        body = response.json()
    except (ValueError, AttributeError, TypeError):
        return False
    result = body.get("result") if isinstance(body, dict) and body.get("ok") is True else None
    return isinstance(result, dict) and str(result.get("message_id")) == str(message_id)


def telegram_edit(chat_id: str, message_id: Any, text: str) -> bool:
    """Edit the same Telegram tip, respecting rate limits and retry_after."""
    _LAST_EDIT_ERROR.pop("last", None)
    _LAST_EDIT_SURFACE.pop("last", None)
    if not TG_TOKEN or not chat_id or not message_id:
        _LAST_EDIT_ERROR["last"] = "missing Telegram token/chat/message id"
        return False
    # Telegram text edits are limited to 4096 characters. Cutting the
    # original selection/price/receipt to 3900 characters silently destroys
    # evidence. Reject the edit instead of changing a user's tip.
    if len(text) > 4096:
        _LAST_EDIT_ERROR["last"] = "original_telegram_text_exceeds_4096_no_truncation"
        return False
    chat_key = str(chat_id)
    for attempt in range(3):
        gap = max(0.0, float(os.getenv("SETTLEMENT_TG_EDIT_GAP_SEC", "1.2")))
        delay = _EDIT_LAST_BY_CHAT.get(chat_key, 0.0) + gap - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        try:
            _EDIT_LAST_BY_CHAT[chat_key] = time.monotonic()
            response = requests.post(
                f"https://api.telegram.org/bot{TG_TOKEN}/editMessageText",
                json={
                    "chat_id": chat_id,
                    "message_id": int(message_id),
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=20,
            )
            if response.ok:
                if _confirmed_telegram_edit(response, message_id):
                    _LAST_EDIT_SURFACE["last"] = "text"
                    return True
                _LAST_EDIT_ERROR["last"] = "telegram_edit_ack_unverified_original_message_id"
                return False
            detail = str(response.text or "")
            if response.status_code == 400 and "there is no text in the message to edit" in detail.lower():
                # sendPhoto cards have captions, not text messages. The
                # original text MUST fit completely: never truncate betting
                # selections or attach a second result post.
                try:
                    caption = _photo_caption_from_settled_text(text)
                except ValueError as exc:
                    _LAST_EDIT_ERROR["last"] = str(exc)
                    log("TG Foto-Caption zu lang: Original-Tipp nicht beschädigt", "WARN")
                    return False
                response = requests.post(
                    f"https://api.telegram.org/bot{TG_TOKEN}/editMessageCaption",
                    json={
                        "chat_id": chat_id,
                        "message_id": int(message_id),
                        "caption": caption,
                    },
                    timeout=20,
                )
                if response.ok:
                    if _confirmed_telegram_edit(response, message_id):
                        _LAST_EDIT_SURFACE["last"] = "caption"
                        return True
                    _LAST_EDIT_ERROR["last"] = "telegram_caption_ack_unverified_original_message_id"
                    return False
                detail = str(response.text or "")
            # Idempotent replay: Telegram's 400 means the original already carries this result.
            if response.status_code == 400 and "message is not modified" in detail.lower():
                _LAST_EDIT_SURFACE["last"] = "already_unchanged"
                return True
            if response.status_code == 429 and attempt < 2:
                try:
                    wait = int(((response.json() or {}).get("parameters") or {}).get("retry_after") or 3)
                except Exception:
                    wait = 3
                wait = min(65, max(1, wait + 1))
                log(f"TG edit 429: warte {wait}s vor Retry {attempt + 2}/3", "WARN")
                time.sleep(wait)
                continue
            if response.status_code == 400 and "message to edit not found" in detail.lower():
                log("TG edit: original message not found in this chat; checking alternate chat if available", "WARN")
                _LAST_EDIT_ERROR["last"] = f"{chat_key} 400 message to edit not found"
                return False
            log(f"TG edit {response.status_code}: {detail[:180]}", "WARN")
            _LAST_EDIT_ERROR["last"] = f"{chat_key} {response.status_code} {detail[:160]}"
            return False
        except Exception as exc:
            log(f"TG edit: {exc}", "WARN")
            if attempt == 2:
                return False
            time.sleep(attempt + 1)
    return False


def _text_summary_enabled() -> bool:
    """Result lives IN the card image; no summary text under the tip (owner rule)."""
    return os.getenv("SETTLEMENT_TG_TEXT_SUMMARY", "0") == "1"


def _strip_old_direct_summary(original: str) -> str:
    if not original:
        return ""
    pattern = r"\n?⸻⸻\s*(?:<b>)?(?:Match|Combo|Corner|Builder|Prop) Summary(?:</b>)?\s*⸻⸻[\s\S]*$"
    return re.sub(pattern, "", str(original)).rstrip()


def _direct_summary_title(group: str) -> str:
    if group in {"combo", "combo_multi"}:
        return "Combo Summary"
    if group == "corners":
        return "Corner Summary"
    if group == "builder":
        return "Builder Summary"
    if group == "props":
        return "Prop Summary"
    return "Match Summary"


def format_direct_summary(settlement: Dict[str, Any]) -> str:
    """Kurzer Block direkt im Original-Tipp."""
    group = settlement.get("market_group", "default")
    title = _direct_summary_title(group)
    status = normalized_status(settlement.get("status"))
    if _data_gap_notice(settlement):
        return (f"⸻⸻ <b>{title}</b> ⸻⸻\n"
                "⏳ <b>Auswertung nicht möglich – Daten fehlen</b>\n"
                "Kein bestätigtes sportliches Ergebnis. Keine Aussage über eine Buchmacher-Rückerstattung.\n"
                "Nicht in Trefferquote oder ROI gewertet.")
    hit = "✅ Hit  <b>✅ V</b>" if status == "win" else "↩️ <b>VOID · nicht gewertet</b>" if status == "void" else "❌ Miss  <b>❌ X</b>"
    raw_profit = settlement.get("profit")
    profit = as_float(raw_profit, 0.0)
    profit_icon = "🟢" if profit >= 0 else "🔴"
    result = settlement.get("match_result") or {}
    # PostgREST stores match_result as TEXT. Recovery loads that JSON string,
    # unlike a newly calculated settlement which already has a dict.
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (TypeError, ValueError):
            result = {}
    raw = result.get("raw") if isinstance(result, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    home_score = result.get("home_score") if isinstance(result, dict) else None
    away_score = result.get("away_score") if isinstance(result, dict) else None
    if home_score in (None, ""):
        home_score = settlement.get("result_home")
    if away_score in (None, ""):
        away_score = settlement.get("result_away")
    ht_home = anyv(raw, ["home_score_ht", "ht_home", "home_ht", "HTHG", "intHomeScoreHT"], None)
    ht_away = anyv(raw, ["away_score_ht", "ht_away", "away_ht", "HTAG", "intAwayScoreHT"], None)
    if ht_home in (None, ""):
        ht_home = settlement.get("ht_home")
    if ht_away in (None, ""):
        ht_away = settlement.get("ht_away")

    lines = [f"⸻⸻ <b>{title}</b> ⸻⸻"]
    if ht_home not in (None, "") and ht_away not in (None, ""):
        lines.append(f"Half-Time Score: <b>{ht_home}-{ht_away}</b>")
    if home_score not in (None, "") and away_score not in (None, ""):
        lines.append(f"Full-Time Score: <b>{home_score}-{away_score}</b>")
    reason = str(settlement.get("reason") or "").strip()
    if reason:
        lines.append(f"Auswertung: <b>{reason[:180]}</b>")
    lines.append(hit)
    if raw_profit is None:
        lines.append("⚪ Profit: <b>nicht verfügbar (keine bestätigte Gesamtquote)</b>")
    else:
        lines.append(f"{profit_icon} Profit: <b>{profit:+.2f} Units</b>")

    legs = settlement.get("legs_payload") or []
    if isinstance(legs, list) and legs and group in {"combo", "combo_multi", "builder", "props"}:
        lines.append("")
        lines.append("<b>Leg-Auswertung:</b>")
        for item in legs[:11]:
            if not isinstance(item, dict):
                continue
            st = normalized_status(item.get("status"))
            icon = "✅" if st == "win" else "❌" if st == "loss" else "➖" if st == "void" else "⏳"
            leg = item.get("leg") if isinstance(item.get("leg"), dict) else {}
            label = market_text(leg) if leg else str(item.get("reason") or "Leg")
            reason_txt = str(item.get("reason") or "")
            lines.append(f"{icon} {label[:70]} — {reason_txt[:80]}")
    return "\n".join(lines)



def _row_group(row: Dict[str, Any]) -> str:
    """Stored market_group, except for old 1X2 rows that were saved as scorer."""
    payload = row.get("tip_payload") or {}
    if str(unpack(payload).get("market") or "").lower().strip() in {"1x2", "match_result"}:
        return "1x2"
    return str(row.get("market_group") or group_of(payload) or "default")


def _result_lives_in_card(chat_id: str, message_id: Any, tip_day: str) -> bool:
    """True for an original photo card that send_result_cards will mark in-image.

    Such a post was sent without text; editing its stored message_text into the
    caption would put a text block under the tip (owner rule forbids that).
    """
    days = max(2, min(7, int(os.getenv("SETTLEMENT_TG_REPLAY_DAYS", "7"))))
    if str(tip_day or "")[:10] < (TODAY - timedelta(days=days)).isoformat():
        return False  # outside the card updater's replay window
    rows = sb_get("netrattler_match_cards", {
        "select": "entries", "chat_id": f"eq.{chat_id}", "message_id": f"eq.{message_id}", "limit": "1"})
    try:
        from netrattler_stadium_portrait import can_edit_regular_layout, master_ready
        entries = rows[0].get("entries") or []
        return (len(entries) == 1 and master_ready() and can_edit_regular_layout(
            entries[0][0], entries[0][1].get("card_template_version")))
    except (IndexError, KeyError, TypeError, AttributeError, ImportError):
        return False


def _original_card_target(row, data):
    """Require an intact receipt. Never splice IDs from two partial references."""
    targets = set()
    for record in (row, data):
        chat = record.get("telegram_chat_id")
        msg = record.get("telegram_msg_id")
        if chat in (None, "") and msg in (None, ""):
            continue
        if not re.fullmatch(r"-?[1-9][0-9]*", str(chat)) or not re.fullmatch(r"[1-9][0-9]*", str(msg)):
            return None
        targets.add((str(chat), str(msg)))
    return next(iter(targets)) if len(targets) == 1 else None


def send_result_cards(newly_closed: Sequence[Dict[str, Any]]) -> int:
    """Ergebnis ins GLEICHE Bild: gespeicherte Match-Karte wird per editMessageMedia ersetzt."""
    try:
        from netrattler_stats_match_cards import update_cards_with_results
    except Exception:
        return 0
    results = []
    for row in newly_closed:
        group = _row_group(row)
        home, away, _match = match_parts(row.get("tip_payload") or row)
        res = row.get("match_result") or {}
        if isinstance(res, str):
            try:
                res = json.loads(res)
            except Exception:
                res = {}
        if not res and row.get("result_home") not in (None, ""):
            res = {"home_score": row.get("result_home"), "away_score": row.get("result_away")}
        st = normalized_status(row.get("status"))
        if not (home and away and isinstance(res, dict)) or (
                st not in {"win", "loss", "void"} and not (group == "scorer" and st == "pending")):
            continue
        hs, as_ = res.get("home_score"), res.get("away_score")
        # A scorer can have a verified player-level result without a supported
        # final match score; omit FT instead of hiding the settled player outcome.
        if (hs in (None, "") or as_ in (None, "")) and st not in {"void", "pending"} and group != "scorer":
            continue
        hs = "" if hs in (None, "") else hs
        as_ = "" if as_ in (None, "") else as_
        raw = res.get("raw") if isinstance(res.get("raw"), dict) else {}
        hth = anyv(raw, ["home_score_ht", "ht_home", "home_ht", "HTHG", "intHomeScoreHT"], None)
        hta = anyv(raw, ["away_score_ht", "ht_away", "away_ht", "HTAG", "intAwayScoreHT"], None)
        if hth in (None, "") and row.get("ht_home") not in (None, ""):
            hth, hta = row.get("ht_home"), row.get("ht_away")
        data = unpack(row.get("tip_payload") or {})
        image_status = st
        caption = None
        if group == "scorer":
            # Keep historical sporting claims unchanged until an exact reviewed
            # correction exists. Do not turn a reason-only old DNP into a new edit.
            if _legacy_scorer_absence_label(row):
                continue
            if st == "void" and not _confirmed_scorer_no_appearance(row):
                image_status = "pending"  # Data gap is not a proven sporting VOID.
            original = str(anyv(data, ["message_text", "text", "tip_text", "message", "caption"], "") or "")
            if original:
                prefix = _strip_old_direct_summary(original)
                if _text_summary_enabled() and _original_update_allowed(row):
                    original = prefix + "\n\n" + format_direct_summary(row)
                else:
                    original = prefix
                caption = _photo_caption_from_settled_text(original)
        results.append({
            "match": f"{home} vs {away}", "status": image_status, "group": group,
            "original_target": _original_card_target(row, data),
            "original_selection": str(data.get("tip") or "").strip().casefold(),
            "caption": caption if group == "scorer" else None,
            "odds": anyv(data, ["odds", "oddsYes"], 0),
            "player": anyv(data, ["player", "player_name", "scorer_name"], ""),
            "team": anyv(data, ["team", "player_team"], ""),
            "tip_date": str(row.get("tip_date") or ""),
            "ft": f"{hs}-{as_}" if hs != "" and as_ != "" else "",
            "ht": f"{hth}-{hta}" if hth not in (None, "") and hta not in (None, "") else "",
        })
    if not results:
        return 0
    n = update_cards_with_results(TG_TOKEN, results, log=log)
    if n:
        log(f"Karten mit Ergebnis im selben Bild aktualisiert: {n}")
    return n


def send_card_only_results(settlements: Sequence[Dict[str, Any]],
                           results: Sequence[Dict[str, Any]], loaded_days: Sequence[str]) -> int:
    """Auswertung fuer gepostete Karten, zu denen kein Tipp-Datensatz existiert."""
    from netrattler_card_only_results import open_card_tips, settle_card_tips
    cards = sb_get("netrattler_match_cards", {
        "select": "chat_id,message_id,match,card_date,entries,result",
        "result": "is.null", "message_id": "gt.0",
        "card_date": f"gte.{(TODAY - timedelta(days=7)).isoformat()}",
        "order": "card_date.desc", "limit": "300"}, quiet=False)
    covered = set()
    for row in settlements:
        data = unpack(row.get("tip_payload") or {})
        covered.add((str(data.get("telegram_chat_id") or row.get("telegram_chat_id")),
                     str(data.get("telegram_msg_id") or row.get("telegram_msg_id"))))
    open_tips = open_card_tips(cards, covered, TODAY)
    extra = sorted({t["date"] for t in open_tips} - set(loaded_days))
    pool = list(results) + (load_results(extra) if extra else [])
    rows = settle_card_tips(open_tips, pool, find_result, settle_score_market)
    log(f"Karten ohne Tipp-Datensatz: offen={len(open_tips)} · mit Ergebnis={len(rows)}")
    return send_result_cards(rows) if rows else 0


def recover_legacy_builder_text(payload: Dict[str, Any]) -> str:
    """Rebuild a missing original *only* from confirmed sent NETRATTLER builder data.

    Some older deliveries saved a Telegram message id but not its text or chat.
    Never guess a combined bookmaker price or try to edit unverified messages.
    This is an in-place edit fallback, NOT a new Telegram send.
    """
    data = unpack(payload)
    if str(data.get("source") or "") != "NETRATTLER_BUILDER_ENGINE":
        return ""
    if data.get("telegram_sent") is not True:
        return ""
    if not str(data.get("telegram_msg_id") or "").isdigit():
        return ""
    legs = data.get("legs")
    if not isinstance(legs, list) or not 2 <= len(legs) <= 11:
        return ""
    if as_int(data.get("leg_count"), -1) != len(legs):
        return ""
    if not all(isinstance(x, dict) and str(x.get("player") or "").strip()
               and str(x.get("match") or "").strip()
               and str(x.get("market") or "").strip()
               and str(x.get("source") or "").strip()
               and as_float(x.get("odds"), 0) > 1 for x in legs):
        return ""
    try:
        from netrattler_builder_engine import PropLeg, BuilderPick, format_builder_message
        from dataclasses import fields
        import html
        allowed = {f.name for f in fields(PropLeg)}
        rebuilt_legs = [PropLeg(**{k: v for k, v in item.items() if k in allowed}) for item in legs]
        quote = as_float(data.get("total_odds"), 0)
        estimated = bool(data.get("estimated_odds"))
        same_match = len({norm(leg["match"]) for leg in legs}) == 1
        if not estimated and not same_match and quote > 1 and as_float(data.get("stake"), 0) > 0:
            pick = BuilderPick(
                builder_id=str(data.get("builder_id") or ""),
                style=str(data.get("style") or "BUILDER"),
                variant=str(data.get("variant") or ""),
                legs=rebuilt_legs, total_odds=quote,
                stake=as_float(data.get("stake")), estimated_odds=False,
                match_date=str(data.get("match_date") or ""),
            )
            return format_builder_message(pick)
        # Same-game quotes cannot be multiplied as if they were independent.
        # Display the authentic individual selections, never a synthetic SGP price.
        # This must hold even if old data erroneously marks estimated_odds=False.
        if estimated or same_match:
            lines = [
                "🏗️ <b>NETRATTLER " + html.escape(str(data.get("style") or "BUILDER")) + "</b>",
                "<b>" + html.escape(str(data.get("variant") or "")) + "</b>",
                "━━━━━━━━━━━━━━━━━━",
            ]
            for i, leg in enumerate(legs, 1):
                player = html.escape(str(leg["player"]))
                market = html.escape(str(leg["market"]))
                match = html.escape(str(leg["match"]))
                lines.append(f"{i}. 🎯 <b>{player}</b> — {market} · {match}")
            lines.extend([
                "━━━━━━━━━━━━━━━━━━",
                "💰 Builder-Quote: <b>live beim Bookmaker prüfen</b>",
                "🔒 Keine synthetische Same-Game-Gesamtquote",
            ])
            return "\n".join(lines)
    except (TypeError, ValueError, KeyError, ImportError) as exc:
        log(f"Builder-Originaltext nicht rekonstruierbar: {type(exc).__name__}", "WARN")
    return ""


def edit_original_tip(settlement: Dict[str, Any], *, scorer_results=None):
    """Edit original Telegram post; retry the canonical group if stored chat_id is stale.

    Telegram cannot retrieve an arbitrary old message by id. If neither candidate chat owns
    the message, the default is to keep settlement silent rather than create a duplicate post.
    Separate result messages are disabled, including emergency fallbacks.
    """
    _LAST_EDIT_ERROR.pop("last", None)
    _LAST_EDIT_SURFACE.pop("last", None)
    if not _original_update_allowed(settlement):
        return False
    payload = settlement.get("tip_payload") or {}
    data = unpack(payload)
    message_id = anyv(data, ["telegram_msg_id", "telegram_message_id", "message_id", "tg_message_id"], "")
    original = str(anyv(data, ["message_text", "text", "tip_text", "message", "caption"], ""))
    group = _row_group(settlement)
    if not original and group == "builder":
        original = recover_legacy_builder_text(data)
    stored_chat = str(anyv(data, ["telegram_chat_id", "chat_id", "tg_chat_id", "channel_id"], "") or anyv(settlement, ["telegram_chat_id"], "") or "")
    canonical_chat = str(GROUPS.get(group) or GROUPS.get("default") or "")
    if group in {"builder","combo","combo_multi","scorer","corners","props","fouls_cards","late_goals","live_halftime","cross_mix"} and message_id and stored_chat:
        import netrattler_stats_match_cards as candidate_cards
        from netrattler_candidate_dispatch import try_edit_settlement, EVIDENCE_DEFERRED
        candidate = try_edit_settlement(candidate_cards,TG_TOKEN,stored_chat,message_id,settlement,log=log,
                                        distinguish_evidence_deferral=True,
                                        **({'scorer_results': scorer_results} if group == 'scorer' and scorer_results is not None else {}))
        if candidate is not None:
            if candidate is EVIDENCE_DEFERRED:
                return candidate
            if candidate:
                _LAST_EDIT_SURFACE["last"]="image"
            else:
                _LAST_EDIT_ERROR["last"]="candidate original image update deferred"
            return candidate
    if (message_id and stored_chat and not _text_summary_enabled() and _result_lives_in_card(
            stored_chat, message_id, settlement.get("tip_date") or anyv(data, ["date"], ""))):
        _LAST_EDIT_SURFACE["last"] = "card_history"  # send_result_cards marks the image
        return True
    if _text_summary_enabled():
        edited = (_strip_old_direct_summary(original) + "\n\n" + format_direct_summary(settlement)).strip()
    else:
        edited = _strip_old_direct_summary(original).strip()

    if message_id and original:
        tried = set()
        for chat_id in (stored_chat, canonical_chat):
            if not chat_id or chat_id in tried:
                continue
            tried.add(chat_id)
            if telegram_edit(chat_id, message_id, edited):
                return True

    if not message_id:
        _LAST_EDIT_ERROR["last"] = "missing original telegram message id"
    elif not original:
        _LAST_EDIT_ERROR["last"] = "missing preserved original text or caption"
    elif not (stored_chat or canonical_chat):
        _LAST_EDIT_ERROR["last"] = "missing original telegram chat routing"
    elif not _LAST_EDIT_ERROR.get("last"):
        _LAST_EDIT_ERROR["last"] = "original Telegram edit failed without provider detail"
    log(f"Original-Tipp konnte nicht editiert werden; KEIN separater Post: {settlement.get('tip_id')}", "WARN")
    return False


def _save_tip_edit_receipt(settlement: Dict[str, Any], edited: bool) -> None:
    """Persist a durable edit receipt so closed tips can be retried on later runs."""
    sid = settlement.get("settlement_id")
    if not sid:
        return
    raw = settlement.get("raw") if isinstance(settlement.get("raw"), dict) else {}
    raw = dict(raw)
    # Only the explicit candidate evidence-preflight outcome is known to
    # have made no transport attempt. Never reinterpret old stored attempts.
    evidence_deferred = False
    if type(edited) is not bool:
        from netrattler_candidate_dispatch import EVIDENCE_DEFERRED
        evidence_deferred = edited is EVIDENCE_DEFERRED
    if evidence_deferred:
        raw["telegram_evidence_deferrals"] = min(100, as_int(raw.get("telegram_evidence_deferrals"), 0) + 1)
        # Preserve any previous transport error, particularly terminal 400s
        # and the existing disabled-token recovery indication.
        raw.setdefault("telegram_edit_error", "candidate evidence deferred")
    else:
        raw["telegram_edit_attempts"] = as_int(raw.get("telegram_edit_attempts"), 0) + 1
    raw["telegram_edit_ok"] = bool(edited)
    if edited:
        surface = _LAST_EDIT_SURFACE.get("last") or "unknown"
        raw["telegram_edit_surface"] = surface
        # A text/caption response cannot certify that the ORIGINAL image
        # now visibly says GEWONNEN/VERLOREN. Only verified editMessageMedia
        # of that same message id could support that claim.
        raw["telegram_image_result_verified"] = surface == "image"
    if not edited and not evidence_deferred and _LAST_EDIT_ERROR.get("last"):
        raw["telegram_edit_error"] = _LAST_EDIT_ERROR["last"]
    if edited:
        raw.pop("telegram_edit_error", None)
        raw["telegram_edited_at"] = datetime.now(timezone.utc).isoformat()
    if sb_patch("netrattler_settlements", "settlement_id", sid, {"raw": raw}):
        settlement["raw"] = raw
    else:
        log(f"TG Edit-Receipt konnte nicht gespeichert werden: {sid}", "WARN")


def retry_unedited_originals(existing: Sequence[Dict[str, Any]], newly_closed: Sequence[Dict[str, Any]], *, scorer_results=None) -> Tuple[int, int]:
    """Replay only recent closed tips with a real original Telegram receipt.

    This heals settled posts missed during 429; no new Telegram message is created.
    The finite per-run budget, replay windows and persisted transport attempts
    bound recovery. An evidence-only recheck still consumes this run's slot,
    but cannot consume a Telegram transport attempt before evidence exists.
    """
    excluded = {str(row.get("settlement_id") or "") for row in newly_closed}
    days = max(1, int(os.getenv("SETTLEMENT_TG_REPLAY_DAYS", "3")))
    cutoff = (TODAY - timedelta(days=days)).isoformat()
    # Bounded historical recovery for verifiably graded tips ONLY.
    # Never invent a result, create another Telegram post or re-render
    # an unapproved legacy image. Default 0 preserves old rollout.
    backlog_days = max(0, min(365, int(os.getenv("SETTLEMENT_TG_BACKLOG_REPLAY_DAYS", "0"))))
    backlog_cutoff = (TODAY - timedelta(days=backlog_days)).isoformat()
    limit = max(0, min(100, int(os.getenv("SETTLEMENT_TG_REPLAY_MAX", "60"))))
    attempts = successes = 0
    # Always spend the bounded Telegram edit budget on the NEWEST actual
    # tips first. Historical database backfills often re-stamp a September
    # tip's settled_at with today's date, which previously placed 50 stale
    # and deleted messages ahead of current real Telegram receipts.
    # settled_at is only a tie-breaker within the same original tip date.
    candidates = sorted(
        existing,
        key=lambda row: (str(row.get("tip_date") or "")[:10],
                         str(row.get("settled_at") or "")),
        reverse=True,
    )
    for row in candidates:
        if attempts >= limit:
            break
        if not _original_update_allowed(row):
            continue
        row_date_text = str(row.get("tip_date") or "")[:10]
        recent_close = (_data_gap_notice(row) and
                        str(row.get("settled_at") or "")[:10] >= cutoff)
        backlog_proven = (backlog_days > 0 and
                          row_date_text >= backlog_cutoff and
                          normalized_status(row.get("status")) in {"win", "loss"})
        if row_date_text < cutoff and not (recent_close or backlog_proven):
            continue
        if str(row.get("settlement_id") or "") in excluded:
            continue
        if row.get("market_group") == "builder" and not BUILDER_RESULT_IN_TIP:
            continue
        if _reconciled(row):
            continue  # snapshot-completed legs are data only, never an image repair candidate
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        if raw.get("telegram_edit_ok"):
            continue
        previous_attempts = as_int(raw.get("telegram_edit_attempts"), 0)
        # Telegram 400 means the bot cannot edit this original message.
        # Retrying that exact old chat/message id only wastes quota.
        last_error = str(raw.get("telegram_edit_error") or "").lower()
        if ("message to edit not found" in last_error or
                "message can't be edited" in last_error or
                "message cannot be edited" in last_error):
            continue
        # Historical recovery is allowed only for verified, previously
        # unpublished edit receipts; older records get at most two tries.
        if backlog_proven and row_date_text < cutoff and previous_attempts >= 2:
            continue
        if previous_attempts >= 4:
            # The bot was intentionally disabled in an earlier workflow.
            # Those attempts were not real Telegram edits. Give only this
            # recorded, recoverable cause two additional guarded opportunities
            # after credentials are restored. Never reopen 400 not-found posts.
            blocked_by_disabled_token = (
                str(raw.get("telegram_edit_error") or "") ==
                "missing Telegram token/chat/message id"
            )
            if not (TG_TOKEN and blocked_by_disabled_token and previous_attempts < 6):
                continue
        payload = unpack(row.get("tip_payload") or {})
        if not anyv(payload, ["telegram_msg_id", "telegram_message_id", "message_id", "tg_message_id"], None):
            continue
        if not anyv(payload, ["message_text", "text", "tip_text", "message", "caption"], None):
            if str(row.get("market_group") or group_of(payload)) != "builder" or not recover_legacy_builder_text(payload):
                continue
        attempts += 1
        edited = edit_original_tip(row, **({'scorer_results': scorer_results}
            if row.get('market_group') == 'scorer' and scorer_results is not None else {}))
        successes += bool(edited)
        _save_tip_edit_receipt(row, edited)
    log(f"Original-Tipp-Recovery: {successes}/{attempts} nachbearbeitet")
    return successes, attempts


def market_text(row: Dict[str, Any]) -> str:
    data = unpack(row)
    values: List[str] = []
    for key in ("selection", "pick", "bet", "tip", "market", "type", "bet_type", "category"):
        value = data.get(key)
        if value not in (None, ""):
            text = str(value).strip()
            if text and text.lower() not in {"none", "null", "nan"}:
                values.append(text)
    return " / ".join(dict.fromkeys(values)).strip() or "Market nicht erkannt"



def group_of(row: Dict[str, Any]) -> str:
    data = unpack(row)
    # The 1X2 market is branded "Goal Hunter 1X2": the market key must win over
    # the "goal hunter"/scorer text heuristics, or the card never gets its result.
    if str(data.get("market") or "").lower().strip() in {"1x2", "match_result"}:
        return "1x2"
    explicit = str(data.get("market_group") or data.get("group_key") or "").lower().strip()
    explicit_aliases = {"goal_hunter":"scorer", "late_goals":"scorer", "1x2":"1x2", "match_result":"1x2", "combos":"combo_multi", "multi_combo":"combo_multi", "combo_multi":"combo_multi"}
    explicit = explicit_aliases.get(explicit, explicit)
    if explicit in GROUP_ORDER:
        return explicit
    low = " ".join(str(anyv(data, [key], "")) for key in (
        "market", "market_name", "pick_type", "tip", "selection", "category", "message_text", "message"
    )).lower()
    if any(x in low for x in ("goal hunter", "goalscorer", "anytime scorer", "to score", "scorer")):
        return "scorer"
    if (any(x in low for x in (
            "1x2", "match result", "home win", "away win",
            "double chance", "double_chance", "doppelte chance"))
            or str(data.get("category") or "").lower() == "double_chance"
            or re.fullmatch(r"(?:1|x|2|1x|x2|12)",
                            str(data.get("tip") or data.get("selection") or "").strip().lower())):
        return "1x2"
    if "builder" in low:
        return "builder"
    if any(x in low for x in ("combo_multi", "multi combo", "multi-combo", "combos")):
        return "combo_multi"
    if any(x in low for x in ("combo", "acca", "parlay")):
        return "combo"
    if "btts" in low and ("ht" in low or "half" in low):
        return "btts_ht"
    if ("over" in low and "1.5" in low and ("ht" in low or "half" in low)) or "over15_ht" in low:
        return "over15_ht"
    if any(x in low for x in ("corner", "corners", "ecken")):
        return "corners"
    if any(x in low for x in ("player", "booked", "carded", "shot", "sot", "foul", "tackle", "save", "assist")):
        return "props"
    if ("over" in low and "2.5" in low) or "over25" in low:
        return "over25"
    if "btts" in low or "both teams" in low:
        return "btts"
    return "default"

def match_parts(row: Dict[str, Any]) -> Tuple[str, str, str]:
    data = unpack(row)
    home = str(anyv(data, ["home_team", "home", "team_home", "HomeTeam", "strHomeTeam", "home_name", "homeTeamName"], ""))
    away = str(anyv(data, ["away_team", "away", "team_away", "AwayTeam", "strAwayTeam", "away_name", "awayTeamName"], ""))
    if isinstance(data.get("homeTeam"), dict):
        home = home or str(anyv(data["homeTeam"], ["name", "shortName", "displayName"], ""))
    if isinstance(data.get("awayTeam"), dict):
        away = away or str(anyv(data["awayTeam"], ["name", "shortName", "displayName"], ""))
    match = str(anyv(data, ["match", "fixture", "game", "event", "entity_name", "name", "title"], ""))
    if (not home or not away) and re.search(r"\s+v(s)?\.?\s+", match, re.I):
        parts = re.split(r"\s+vs\.?\s+|\s+v\.?\s+", match, flags=re.I)
        if len(parts) >= 2:
            home, away = parts[0].strip(), parts[1].strip()
    if not match and home and away:
        match = f"{home} vs {away}"
    return home, away, match


def tip_id(row: Dict[str, Any]) -> str:
    data = unpack(row)
    for key in ("builder_id", "tip_id", "pick_id", "uuid", "id", "dedup_key"):
        if data.get(key) not in (None, ""):
            return str(data[key])
    home, away, match = match_parts(row)
    legs = legs_of(row)
    leg_signature = json.dumps(legs, ensure_ascii=False, sort_keys=True, default=str) if legs else ""
    return hsh(row_date(row), match, home, away, market_text(row), leg_signature)


def stable_settlement_id(row: Dict[str, Any]) -> str:
    return hsh("netrattler-settlement-v24-self-healing", tip_id(row))


def source_key(row: Dict[str, Any]) -> Tuple[str, Any]:
    data = unpack(row)
    for key in ("builder_id", "tip_id", "pick_id", "uuid", "id", "dedup_key"):
        if data.get(key) not in (None, ""):
            return key, data[key]
    return "", ""


def normalized_status(value: Any) -> str:
    status = str(value or "").lower().strip()
    if status in {"win", "won", "green"}:
        return "win"
    if status in {"loss", "lost", "red"}:
        return "loss"
    if status in {"void", "push", "cancelled", "canceled"}:
        return "void"
    return "pending"


def include_tip(row: Dict[str, Any]) -> bool:
    data = unpack(row)
    if normalized_status(anyv(data, ["status", "result", "settlement_status"], "pending")) != "pending":
        return False
    return row_date(row) >= (TODAY - timedelta(days=DAYS)).isoformat()



def confirmed_builder_delivery(row: Dict[str, Any]) -> bool:
    """Only Telegram-confirmed builder messages count as actual published tips."""
    data = unpack(row)
    # Eine vorhandene Telegram-Message-ID belegt die Zustellung (Flag telegram_sent wurde nicht immer nachgezogen).
    return str(data.get("telegram_msg_id") or "").isdigit()


def load_tips() -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    start_day = (TODAY - timedelta(days=DAYS)).isoformat()
    table_cfg = {
        "tips": ("date", "date.desc"),
        "netrattler_builder_picks": ("match_date", "match_date.desc"),
    }
    for table in TIP_TABLES:
        date_col, order = table_cfg.get(table, ("date", "date.desc"))
        params = {"select": "*", date_col: f"gte.{start_day}", "order": order}
        rows = sb_get_paged(table, params, max_rows=LIMIT, quiet=True)
        if rows:
            log(f"Tip-Tabelle {table}: {len(rows)} Rows geladen (paged)")
        skipped_unsent = 0
        for row in rows:
            if table == "netrattler_builder_picks" and not confirmed_builder_delivery(row):
                skipped_unsent += 1
                continue
            if include_tip(row):
                item = dict(row); item["_table"] = table; output.append(item)
        if skipped_unsent:
            log(f"Nicht publizierte Builder ignoriert ({table}): {skipped_unsent}")
    seen = set(); clean = []
    for row in output:
        key = (row.get("_table"), tip_id(row))
        if key not in seen:
            seen.add(key); clean.append(row)
    clean.sort(key=lambda r: row_date(r), reverse=True)
    clean = clean[:LIMIT]
    log(f"Offene Tipps total: {len(clean)}")
    log(f"Offene Tipps nach Gruppen: {dict(Counter(group_of(x) for x in clean))}")
    return clean

def score_row(row: Dict[str, Any]) -> Tuple[str, str, Optional[int], Optional[int]]:
    data = unpack(row)
    home, away, _ = match_parts(data)
    home_score = anyv(data, ["home_score", "home_goals", "FTHG", "intHomeScore", "score_home", "homeScore", "home_goals_ft", "homeGoals"], None)
    away_score = anyv(data, ["away_score", "away_goals", "FTAG", "intAwayScore", "score_away", "awayScore", "away_goals_ft", "awayGoals"], None)
    for key in ("score", "result", "ft_score", "full_time_score"):
        if home_score in (None, "") and isinstance(data.get(key), str):
            nums = re.findall(r"\d+", data[key])
            if len(nums) >= 2:
                home_score, away_score = nums[0], nums[1]
                break
    try:
        home_score = int(float(home_score))
    except (TypeError, ValueError):
        home_score = None
    try:
        away_score = int(float(away_score))
    except (TypeError, ValueError):
        away_score = None
    return home, away, home_score, away_score


def _append_result(output: List[Dict[str, Any]], source: str, day: str, home: Any, away: Any,
                   home_score: Any, away_score: Any, raw: Optional[Dict[str, Any]] = None,
                   ht_home: Any = None, ht_away: Any = None) -> None:
    """Normalisiert ein fertiges Resultat. Ungültige/ungeklärte Scores werden verworfen."""
    if not home or not away or home_score in (None, "") or away_score in (None, ""):
        return
    try:
        hs, aw = int(float(home_score)), int(float(away_score))
    except (TypeError, ValueError):
        return
    row: Dict[str, Any] = {
        "home_team": str(home), "away_team": str(away),
        "home_score": hs, "away_score": aw, "match_date": day,
        "raw": raw or {}, "_result_table": source,
    }
    if ht_home not in (None, "") and ht_away not in (None, ""):
        row["home_score_ht"] = as_int(ht_home, -1)
        row["away_score_ht"] = as_int(ht_away, -1)
    output.append(row)


def _sofascore_results(day: str) -> List[Dict[str, Any]]:
    if not RESULT_USE_SOFASCORE:
        return []
    output: List[Dict[str, Any]] = []
    try:
        r = requests.get(
            f"https://www.sofascore.com/api/v1/sport/football/scheduled-events/{day}",
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=RESULT_HTTP_TIMEOUT,
        )
        if not r.ok:
            log(f"SofaScore {day}: HTTP {r.status_code}", "WARN")
            return []
        for event in r.json().get("events") or []:
            if str((event.get("status") or {}).get("type") or "").lower() != "finished":
                continue
            hs = (event.get("homeScore") or {}).get("current")
            aw = (event.get("awayScore") or {}).get("current")
            _append_result(output, "SofaScore", day,
                (event.get("homeTeam") or {}).get("name"),
                (event.get("awayTeam") or {}).get("name"), hs, aw, event,
                (event.get("homeScore") or {}).get("period1"),
                (event.get("awayScore") or {}).get("period1"))
    except Exception as exc:
        log(f"SofaScore {day}: {str(exc)[:100]}", "WARN")
    return output


def _espn_results(day: str) -> List[Dict[str, Any]]:
    global _ESPN_DISABLED_FOR_RUN
    if _ESPN_DISABLED_FOR_RUN:
        return []
    if not RESULT_USE_ESPN:
        return []
    output: List[Dict[str, Any]] = []
    try:
        dates = day.replace("-", "")
        r = requests.get(
            "https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard",
            params={"dates": dates, "limit": "1000"}, timeout=RESULT_HTTP_TIMEOUT,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        )
        if not r.ok:
            log(f"ESPN {day}: HTTP {r.status_code}", "WARN")
            if r.status_code in (401, 403) and ESPN_DISABLE_AFTER_FORBIDDEN:
                _ESPN_DISABLED_FOR_RUN = True
                log("ESPN für Rest des Runs deaktiviert (401/403 circuit breaker)", "WARN")
            return []
        for event in r.json().get("events") or []:
            comp = ((event.get("competitions") or [{}])[0])
            status = ((comp.get("status") or {}).get("type") or {})
            if not (status.get("completed") or str(status.get("state") or "").lower() == "post"):
                continue
            home = away = None; hs = aw = None
            for c in comp.get("competitors") or []:
                team = (c.get("team") or {}).get("displayName") or (c.get("team") or {}).get("name")
                if c.get("homeAway") == "home": home, hs = team, c.get("score")
                elif c.get("homeAway") == "away": away, aw = team, c.get("score")
            _append_result(output, "ESPN", day, home, away, hs, aw, event)
    except Exception as exc:
        log(f"ESPN {day}: {str(exc)[:100]}", "WARN")
    return output


def _openligadb_results(day: str) -> List[Dict[str, Any]]:
    if not RESULT_USE_OPENLIGADB:
        return []
    output: List[Dict[str, Any]] = []
    seen_ids = set()
    try:
        r = requests.get(f"https://api.openligadb.de/getmatchdata/{day}", timeout=RESULT_HTTP_TIMEOUT)
        if not r.ok:
            return []
        payload = r.json()
        if not isinstance(payload, list):
            return []
        for match in payload:
            if not isinstance(match, dict):
                continue
            match_id = match.get("matchID")
            if type(match_id) is not int or match_id <= 0:
                continue
            if match_id in seen_ids:
                # A repeated native fixture is ambiguous, even if one row is complete.
                output = [row for row in output if row["raw"]["matchID"] != match_id]
                continue
            seen_ids.add(match_id)
            if match.get("matchIsFinished") is not True:
                continue
            timestamp = match.get("matchDateTime")
            if not isinstance(timestamp, str) or "T" not in timestamp:
                continue
            try:
                if datetime.fromisoformat(timestamp).date().isoformat() != day:
                    continue
            except ValueError:
                continue
            teams = (match.get("team1"), match.get("team2"))
            if not all(isinstance(team, dict) for team in teams):
                continue
            ids = [team.get("teamId") for team in teams]
            names = [team.get("teamName") for team in teams]
            if (not all(type(team_id) is int and team_id > 0 for team_id in ids)
                    or ids[0] == ids[1]
                    or not all(isinstance(name, str) and name.strip() for name in names)
                    or names[0].strip().casefold() == names[1].strip().casefold()):
                continue
            results = match.get("matchResults")
            if not isinstance(results, list) or not all(isinstance(item, dict) for item in results):
                continue
            # Provider's new semantic kind is authoritative for regulation-time
            # settlement. Older payloads used type 2, never result order or name.
            if any("resultTypeKind" in item for item in results):
                finals = [item for item in results if item.get("resultTypeKind") == "After90Minutes"]
            else:
                # The legacy two-period contract is not sufficient to resolve
                # knockout data with additional or untyped result periods.
                if not all(type(item.get("resultTypeID")) is int and item["resultTypeID"] in (1, 2)
                           for item in results):
                    continue
                finals = [item for item in results if item["resultTypeID"] == 2]
                # A clearly non-regulation label is a veto in legacy data,
                # never positive evidence for a final score.
                if any(any(word in str(item.get("resultName") or "").casefold()
                           for word in ("halbzeit", "half time", "half-time", "halftime",
                                        "verlängerung", "verlaengerung", "extra time", "extra-time",
                                        "extratime", "elfmeter", "penalt", "shootout"))
                       for item in finals):
                    continue
            if len(finals) != 1:
                continue
            final = finals[0]
            hs, aw = final.get("pointsTeam1"), final.get("pointsTeam2")
            if not all(type(score) is int and score >= 0 for score in (hs, aw)):
                continue
            _append_result(output, "OpenLigaDB", day, names[0], names[1], hs, aw, match)
    except Exception as exc:
        log(f"OpenLigaDB {day}: {str(exc)[:100]}", "WARN")
    return output

def public_results(day: str) -> List[Dict[str, Any]]:
    """Key-freie + Key-basierte Resultat-Fallbacks. Keine einzelne Quelle darf den Run stoppen."""
    output: List[Dict[str, Any]] = []
    source_counts: Counter = Counter()

    for getter in (_sofascore_results, _espn_results, _openligadb_results):
        rows = getter(day)
        output.extend(rows)

    # TheSportsDB
    try:
        r = requests.get("https://www.thesportsdb.com/api/v1/json/3/eventsday.php",
                         params={"d": day, "s": "Soccer"}, timeout=RESULT_HTTP_TIMEOUT)
        if r.ok:
            for event in r.json().get("events") or []:
                _append_result(output, "TheSportsDB", day, event.get("strHomeTeam"), event.get("strAwayTeam"),
                               event.get("intHomeScore"), event.get("intAwayScore"), event,
                               event.get("intHomeScoreHT"), event.get("intAwayScoreHT"))
    except Exception as exc:
        log(f"TheSportsDB {day}: {str(exc)[:100]}", "WARN")

    # AllSports
    if ALLSPORTS_API_KEY:
        try:
            r = requests.get("https://apiv2.allsportsapi.com/football/",
                params={"met": "Fixtures", "APIkey": ALLSPORTS_API_KEY, "from": day, "to": day},
                timeout=RESULT_HTTP_TIMEOUT)
            if r.ok:
                for m in r.json().get("result") or []:
                    if str(m.get("event_status") or "").lower() not in {"finished", "ft", "after extra time", "after penalties"}:
                        continue
                    score = re.findall(r"\d+", str(m.get("event_final_result") or ""))
                    half = re.findall(r"\d+", str(m.get("event_halftime_result") or ""))
                    if len(score) >= 2:
                        _append_result(output, "AllSports", day, m.get("event_home_team"), m.get("event_away_team"),
                                       score[0], score[1], m, half[0] if len(half)>=2 else None, half[1] if len(half)>=2 else None)
            else:
                log(f"AllSports {day}: HTTP {r.status_code}", "WARN")
        except Exception as exc:
            log(f"AllSports {day}: {str(exc)[:100]}", "WARN")

    # Football-Data.org with key rotation
    for key in FOOTBALL_DATA_API_KEYS:
        try:
            r = requests.get("https://api.football-data.org/v4/matches",
                params={"dateFrom": day, "dateTo": day}, headers={"X-Auth-Token": key}, timeout=RESULT_HTTP_TIMEOUT)
            if r.status_code in (403, 429):
                continue
            if r.ok:
                for m in r.json().get("matches") or []:
                    if m.get("status") != "FINISHED":
                        continue
                    score = m.get("score") or {}; ft = score.get("fullTime") or {}; ht = score.get("halfTime") or {}
                    _append_result(output, "FootballDataOrg", day,
                        (m.get("homeTeam") or {}).get("name"), (m.get("awayTeam") or {}).get("name"),
                        ft.get("home"), ft.get("away"), m, ht.get("home"), ht.get("away"))
                break
        except Exception:
            continue

    # Source Hub V30: OpenFootball worldcup/south-america/europe/champions/internationals + guarded Livescore.
    try:
        from netrattler_source_hub import public_result_fallbacks, rows_to_settlement_results, persist_source_health
        hub_rows = rows_to_settlement_results(public_result_fallbacks(day))
        if hub_rows:
            output.extend(hub_rows)
            log(f"SourceHub V30 {day}: {len(hub_rows)}", "INFO")
        persist_source_health()
    except Exception as exc:
        log(f"SourceHub V30 {day}: {str(exc)[:100]}", "WARN")

    # Optional footballdata.io
    if FOOTBALLDATA_IO_API_KEY:
        try:
            r = requests.get(f"https://footballdata.io/api/v1/matches/date/{day}",
                headers={"Authorization": f"Bearer {FOOTBALLDATA_IO_API_KEY}"}, timeout=RESULT_HTTP_TIMEOUT)
            if r.ok:
                payload = r.json(); matches = payload.get("data") or payload.get("matches") or (payload if isinstance(payload, list) else [])
                for m in matches:
                    if str(m.get("status") or m.get("matchStatus") or "").upper() not in {"FINISHED", "FT", "COMPLETED"}:
                        continue
                    ho=m.get("homeTeam") or m.get("home_team") or {}; ao=m.get("awayTeam") or m.get("away_team") or {}; sc=m.get("score") or {}
                    home=ho.get("name") if isinstance(ho,dict) else ho; away=ao.get("name") if isinstance(ao,dict) else ao
                    _append_result(output, "FootballDataIO", day, home, away,
                        sc.get("home") or sc.get("homeScore"), sc.get("away") or sc.get("awayScore"), m)
        except Exception as exc:
            log(f"FootballDataIO {day}: {str(exc)[:100]}", "WARN")

    for row in output:
        source_counts[row.get("_result_table", "unknown")] += 1
    log(f"Externe Results {day}: {dict(source_counts)}")
    return output


def _merge_corners(keep: Dict[str, Any], other: Dict[str, Any]) -> None:
    """Duplikat-Ergebniszeile (z.B. ESPN) bekommt Ecken der Schwesterquelle (z.B. FotMob), statt sie zu verlieren."""
    if _has_corners(keep) or not _has_corners(other):
        return
    raw_other = {**unpack(other.get("raw") or {}), **{k: v for k, v in other.items() if k != "raw" and v is not None}}
    raw_keep = dict(unpack(keep.get("raw") or {}))
    for k in ("home_corners", "away_corners", "corners_source"):
        if raw_other.get(k) is not None:
            raw_keep[k] = raw_other[k]
    keep["raw"] = raw_keep


_HT_HOME_KEYS = ["home_score_ht", "ht_home", "halftime_home", "HTHG", "intHomeScoreHT"]
_HT_AWAY_KEYS = ["away_score_ht", "ht_away", "halftime_away", "HTAG", "intAwayScoreHT"]


def _merge_halftime(keep: Dict[str, Any], other: Dict[str, Any]) -> None:
    """Duplicate result row without HT receives the sister source's measured HT score."""
    k, o = unpack(keep), unpack(other)
    if anyv(k, _HT_HOME_KEYS, None) is not None and anyv(k, _HT_AWAY_KEYS, None) is not None:
        return
    h, a = anyv(o, _HT_HOME_KEYS, None), anyv(o, _HT_AWAY_KEYS, None)
    if h is not None and a is not None:
        keep["ht_home"], keep["ht_away"] = h, a


def _uncovered_pairs(pairs: Sequence[Tuple[str, str]], rows: Sequence[Dict[str, Any]]) -> int:
    """Number of wanted (home, away) fixtures without any DB result row."""
    have = []
    for row in rows:
        h, a, _, _ = score_row(row)
        if h and a:
            have.append((h, a))
    missing = 0
    for home, away in pairs:
        if not any(_strict_team_match(home, h) and _strict_team_match(away, a) for h, a in have):
            missing += 1
    return missing


def _adjacent_db_results(dates: Sequence[str], wanted: Dict[str, List[Tuple[str, str]]]) -> List[Dict[str, Any]]:
    """Stored results of the day before/after a day with open fixtures.

    find_result() accepts a +-1 day hit (kick-off after midnight UTC), but only
    days that themselves carried open tips were ever loaded, so e.g. a
    2026-10-01 tip with its stored result on 2026-10-02 stayed pending forever.
    DB reads only; no public/API calls."""
    loaded = {str(d)[:10] for d in dates}
    extra = set()
    for day in wanted:
        try:
            base = date.fromisoformat(str(day)[:10])
        except ValueError:
            continue
        for off in (-1, 1):
            other = (base + timedelta(days=off)).isoformat()
            if other not in loaded and other <= TODAY_S:
                extra.add(other)
    rows_out: List[Dict[str, Any]] = []
    for day in sorted(extra):
        for table, columns in RESULT_TABLES.items():
            for column in columns:
                rows = sb_get_paged(table, {"select": "*", column: f"eq.{day}"}, max_rows=4000, quiet=True)
                from netrattler_result_source_guard import malformed_worldcup_result
                rows = [row for row in rows or [] if not malformed_worldcup_result(row)]
                if rows:
                    for row in rows:
                        row["_result_table"] = table
                    rows_out.extend(rows)
                    break
    if extra:
        log(f"Nachbartag-Results (nur DB): {len(rows_out)} aus {len(extra)} Tagen")
    return rows_out


def _select_uncovered_public_days(days: Sequence[str], budget: int, now: datetime) -> List[str]:
    """Keep recent gaps responsive while rotating through the older gap cohort.

    The scheduled slots (13:20 and 23:20 UTC) advance the rotation once each.
    Manual reruns in the same slot intentionally choose the same cohort.
    With a fixed cohort all dates are reached; shrinking/changing cohorts
    may change the slice. Do not persist a cursor or alter any provider cap.
    """
    candidates = sorted(set(days))
    if budget <= 0:
        return []
    if len(candidates) <= budget:
        return candidates
    recent_count = min(2, budget - 1)
    recent = candidates[-recent_count:] if recent_count else []
    older = candidates[:-recent_count] if recent_count else candidates
    slots = budget - recent_count
    utc_now = now.astimezone(timezone.utc)
    ordinal = utc_now.date().toordinal() * 2 + int(utc_now.hour >= 18)
    start = (ordinal * slots) % len(older)
    return recent + [older[(start + i) % len(older)] for i in range(slots)]


PRE_DEDUP_RESULTS: List[Dict[str, Any]] = []


def load_results(dates: Sequence[str], tips: Optional[Sequence[Dict[str, Any]]] = None, *, corner_origins=None, corner_observations=None) -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    min_db_rows = int(os.getenv("RESULT_PUBLIC_FALLBACK_IF_DB_ROWS_LT", "5"))
    # A handful of DB rows used to suppress the public fallback for the whole
    # day although most pending fixtures of that day had no result at all
    # (e.g. 2026-09-02: 7 DB rows, dozens of pending tips). With tips given,
    # the fallback also runs while pending fixtures are uncovered - capped per
    # run for high-DB dates, preserving recent priority while rotating older gaps.
    wanted: Dict[str, List[Tuple[str, str]]] = {}
    for tip in tips or ():
        try:
            home, away, _ = match_parts(tip)
            day = row_date(tip)
        except Exception:
            continue
        if home and away and day:
            wanted.setdefault(day, []).append((home, away))
    budget = int(os.getenv("RESULT_PUBLIC_FALLBACK_UNCOVERED_MAX_DAYS", "10"))
    day_loads = []
    for day in dates:
        day_db_rows = 0
        day_rows: List[Dict[str, Any]] = []
        for table, columns in RESULT_TABLES.items():
            for column in columns:
                rows = sb_get_paged(table, {"select": "*", column: f"eq.{day}"}, max_rows=4000, quiet=True)
                from netrattler_result_source_guard import malformed_worldcup_result
                rows = [row for row in rows or [] if not malformed_worldcup_result(row)]
                if rows:
                    for row in rows:
                        row["_result_table"] = table
                    day_rows.extend(rows)
                    day_db_rows += len(rows)
                    log(f"Results {table} {day} via {column}: {len(rows)}")
                    break
        missing = (_uncovered_pairs(wanted.get(day, ()), day_rows)
                   if day_db_rows >= min_db_rows and wanted.get(day) else 0)
        day_loads.append((day, day_db_rows, day_rows, missing))
    eligible = [day for day, n, _, missing in day_loads
                if n >= min_db_rows and missing]
    selected = set(_select_uncovered_public_days(eligible, budget, NOW))
    log(f"Public Result-Fallback high-DB dates: {len(selected)}/{len(set(eligible))} uncovered, budget={budget}")
    attempted_high_db = set()
    for day, day_db_rows, day_rows, missing in day_loads:
        # Preserve the old accumulation order: DB rows, then public rows per date.
        output.extend(day_rows)
        if day_db_rows >= min_db_rows:
            if not missing or day not in selected or day in attempted_high_db:
                log(f"Public Result-Fallback {day} übersprungen ({day_db_rows} DB-Results vorhanden"
                    + (f", {missing} offen ausserhalb Tagesbudget)" if missing else ")"))
                continue
            attempted_high_db.add(day)
            log(f"Public Result-Fallback {day}: {missing} offene Spiele ohne DB-Result")
        public = public_results(day)
        if public:
            output.extend(public)
            log(f"Public Results {day}: {len(public)}")
    output.extend(_adjacent_db_results(dates, wanted))
    # Pure snapshot of this run's loaded rows before name/score dedup; no extra reads.
    PRE_DEDUP_RESULTS[:] = [dict(row) for row in output]
    if corner_observations is not None:
        # Explicit isolated same-run snapshot; retain only measured corner rows.
        corner_observations.extend(deepcopy(row) for row in output
                                   if _strict_corner_pair(row) is not None)
    seen: Dict[Any, Dict[str, Any]] = {}
    clean = []
    for row in output:
        home, away, hs, aw = score_row(row)
        if hs is None or aw is None:
            continue
        key = (norm(home), norm(away), hs, aw, row_date(row))
        if key not in seen:
            seen[key] = row
            clean.append(row)
        else:
            keeper = seen[key]
            # Only track the measurement actually copied by the existing merger.
            # This run-local identity is not a cross-provider fixture crosswalk.
            had_corners = _has_corners(keeper) if corner_origins is not None else True
            _merge_corners(keeper, row)
            if corner_origins is not None and not had_corners and _has_corners(keeper):
                observed = _strict_corner_pair(row)
                if observed is not None and _strict_corner_pair(keeper) == observed:
                    corner_origins[id(keeper)] = (keeper, deepcopy(row))
            _merge_halftime(keeper, row)
    log(f"Result candidates mit Score: {len(clean)}")
    return clean



def _player_stat_category_name(value: Any) -> str:
    s = norm(value).replace(" ", "_")
    aliases = {
        "shots_on_target":"sot", "shot_on_target":"sot", "sot":"sot",
        "shots":"shots", "total_shots":"shots", "shot_attempts":"shots",
        "fouls_committed":"fouls", "fouls":"fouls", "fouls_made":"fouls",
        "fouls_won":"fouls_won", "fouls_drawn":"fouls_won", "fouled":"fouls_won",
        "tackles":"tackles", "total_tackles":"tackles",
        "saves":"saves", "goalkeeper_saves":"saves",
        "yellow_cards":"yellow_cards", "yc":"yellow_cards",
        "goals":"goals", "goal":"goals", "assists":"assists", "assist":"assists",
        "corners":"corners", "corner_kicks":"corners",
    }
    return aliases.get(s, s)


def _player_requirements(tips: Sequence[Dict[str, Any]]) -> Dict[str, set]:
    req: Dict[str, set] = defaultdict(set)
    for tip in tips:
        candidates = legs_of(tip) if group_of(tip) in {"combo", "combo_multi", "builder"} else [tip]
        for leg in candidates or [tip]:
            merged = dict(tip); merged.update(leg if isinstance(leg, dict) else {})
            category = category_of(merged)
            if category in {"", "btts", "over_goals"} | _CORNER_RESULT_CATEGORIES | _PLAYER_CORNER_CATEGORIES:
                continue
            player = str(anyv(unpack(merged), ["player", "player_name", "selection"], "")).strip()
            if player:
                req[row_date(merged)].add(player)
    return req


def _aggregate_player_rows(rows: Sequence[Dict[str, Any]], wanted_norms: Optional[set] = None) -> List[Dict[str, Any]]:
    grouped: Dict[Tuple[str,str,str,str], Dict[str, Any]] = {}
    for row in rows:
        data = unpack(row)
        player = str(anyv(data, ["player_name", "player", "name", "athlete_name"], "")).strip()
        if not player:
            continue
        np = norm(player)
        if wanted_norms and not any(np == w or np in w or w in np for w in wanted_norms):
            continue
        event = str(anyv(data, ["event_id", "match_id", "fixture_id", "game_id"], ""))
        _, _, match = match_parts(row)
        key = (row_date(row), np, norm(event or match), str(data.get("team") or data.get("team_name") or ""))
        agg = grouped.setdefault(key, dict(row))
        # Merge non-empty wide values instead of overwriting rich rows with zeros.
        for k, v in row.items():
            if v not in (None, "") and (agg.get(k) in (None, "", 0, 0.0) or k in {"raw"}):
                agg[k] = v
        stat_name = anyv(data, ["stat_name", "stat", "metric", "stat_type"], "")
        stat_value = anyv(data, ["stat_value", "value", "statValue"], None)
        if stat_name and (val := _observed_count(stat_value)) is not None:
            cat = _player_stat_category_name(stat_name)
            map_col = {
                "sot":"shots_on_target", "shots":"shots", "fouls":"fouls_committed",
                "fouls_won":"fouls_won", "tackles":"tackles", "saves":"saves",
                "yellow_cards":"yellow_cards", "goals":"goals", "assists":"assists", "corners":"corners"
            }.get(cat, cat)
            if map_col:
                prior = _observed_count(agg.get(map_col))
                agg[map_col] = max(prior, val) if prior is not None else val
    return list(grouped.values())


def _scorer_conflict_keys(tips):
    from netrattler_learning_receipts import _id
    names, ids = set(), set()
    for tip in tips:
        if group_of(tip) != "scorer":
            continue
        data = unpack(tip)
        name = norm(data.get("player_name") or data.get("player"))
        pid = _id(data.get("player_id"))
        if name:
            names.add(name)
        if pid:
            ids.add(pid)
    return names, ids


def collect_scorer_observations(rows, keys, output):
    """Transient compact conflict evidence BEFORE legacy merges overwrite zeros."""
    from netrattler_learning_receipts import _id
    names, ids = keys
    if not names and not ids:
        return
    for row in rows:
        data = unpack(row)
        name = norm(player_name(row))
        source = str(data.get("source") or "").lower()
        apif = (source in {"apif", "api-football", "apifootball", "apifootball_settlement"}
                or data.get("_stats_table") == "apif_player_match")
        pid = _id(data.get("player_id")) if apif else ""
        if name not in names and pid not in ids:
            continue
        events = set()
        if apif:
            for key in ("event_id", "fixture_id", "match_id"):
                value = data.get(key)
                if isinstance(value, str) and value.startswith("apif:"):
                    value = value[5:]
                event = _id(value)
                if event:
                    events.add(event)
        home, away, _ = match_parts(row)
        goals = {_observed_count(data.get(k)) for k in _OBSERVED_STAT_COLUMNS["goals"]}
        goals.add(_observed_player_value(row, "score"))
        minutes = {_observed_count(data.get(k)) for k in ("minutes", "minutes_played")}
        output.append({"name": name, "day": row_date(row),
                       "home": home, "away": away, "team": str(data.get("team") or ""),
                       "opponent": str(data.get("opponent") or ""),
                       "apif": apif, "pid": pid, "events": frozenset(events),
                       "goals": frozenset(goals - {None}),
                       "minutes": frozenset(minutes - {None})})


def scorer_measurements_conflict(tip, observations):
    """Veto contradictory positive participation without needing a native receipt.

    Only exact player name, same calendar day and the explicit ordered match
    (or both player club and opponent) qualify. A name/day/team alone does not
    establish a fixture. Never broaden a successful identity or grade here.
    """
    from netrattler_learning_receipts import _id
    name, day = norm(tip.get("player_name") or tip.get("player")), row_date(tip)
    home, away, _ = match_parts(tip)
    team = str(tip.get("player_team") or "")
    if not name or not day or not home or not away or not team:
        return False
    on_home, on_away = _strict_team_match(team, home), _strict_team_match(team, away)
    if on_home == on_away:
        return False
    opponent = away if on_home else home
    pid, fixture = _id(tip.get("player_id")), _id(tip.get("fixture_id"))
    apif_tip = tip.get("fixture_provider") == "api-football"
    measured = []
    for row in observations:
        if row["name"] != name or row["day"] != day or not row["goals"]:
            continue
        if not row["minutes"] or min(row["minutes"]) <= 0:
            continue
        if row["team"] and not _strict_team_match(row["team"], team):
            continue
        if row["opponent"] and not _strict_team_match(row["opponent"], opponent):
            continue
        if row["home"] or row["away"]:
            if not (row["home"] and row["away"] and
                    _strict_team_match(row["home"], home) and _strict_team_match(row["away"], away)):
                continue
        elif not (row["team"] and row["opponent"]):
            continue
        if row["apif"]:
            if len(row["events"]) > 1:
                continue
            if apif_tip and ((pid and row["pid"] and pid != row["pid"]) or
                             (fixture and row["events"] and row["events"] != {fixture})):
                continue
        measured.append(row)
    for i, left in enumerate(measured):
        if len(left["goals"]) > 1:
            return True
        for right in measured[i+1:]:
            if left["apif"] and right["apif"] and (
                    (left["pid"] and right["pid"] and left["pid"] != right["pid"])
                    or (left["events"] and right["events"] and left["events"] != right["events"])):
                continue
            if left["goals"] != right["goals"]:
                return True
    return False


def scorer_observation_conflicts(tip, proof, observations):
    """Reject visible contradictory complete or native observations; never infer a name mapping."""
    from netrattler_learning_receipts import _id
    name, day = norm(tip["player_name"]), tip["date"]
    team = tip["player_team"]
    home, away, _ = match_parts(tip)
    opponent = away if team == home else home
    player_id, fixture_id = _id(proof["player_id"]), _id(proof["fixture"]["fixture_id"])
    for row in observations:
        same_name = row["name"] == name
        same_pair = bool(row["home"] and row["away"] and
                         _strict_team_match(row["home"], home) and _strict_team_match(row["away"], away))
        same_team = bool(row["team"] and _strict_team_match(row["team"], team))
        native = row["apif"] and fixture_id in row["events"] and (row["pid"] == player_id or same_name)
        if native:
            if (row["events"] != {fixture_id} or not same_name
                    or row["pid"] != player_id or row["day"] != day
                    or (row["team"] and not same_team)
                    or (row["home"] and row["away"] and not same_pair)
                    or (row["opponent"] and not _strict_team_match(row["opponent"], opponent))
                    or 0 in row["minutes"]
                    or any(v != proof["goals"] for v in row["goals"])):
                return True
        # Other source IDs have no crosswalk. Conservatively veto any same-day
        # same-name complete conflicting metric possibly tied to this fixture.
        if (same_name and row["day"] == day and any(v > 0 for v in row["minutes"])
                and any(v != proof["goals"] for v in row["goals"])
                and (same_pair or same_team or not (row["home"] and row["away"]) and not row["team"])):
            return True
    return False


def load_player_stats(tips: Sequence[Dict[str, Any]], *, scorer_observations=None, observation_read=None) -> List[Dict[str, Any]]:
    scorer_keys = _scorer_conflict_keys(tips) if scorer_observations is not None else None
    requirements = _player_requirements(tips)
    # Timezone differences can put a verified fixture on the adjacent calendar day.
    for day, players in list(requirements.items()):
        base = parse_dt(day)
        if base:
            for offset in (-1, 1):
                requirements[(base + timedelta(days=offset)).date().isoformat()].update(players)
    if not requirements:
        log("Player Stats: keine offenen Player-Props/Builder-Legs → Skip")
        return []
    output: List[Dict[str, Any]] = []
    for day, players in sorted(requirements.items()):
        wanted_norms = {norm(p) for p in players if p}
        # Fetch only dates that actually need player settlement. Paging prevents the 1000-row cap.
        for table, columns in PLAYER_STATS_TABLES.items():
            found_for_table = False
            for column in columns:
                rows = sb_get_paged(table, {"select": "*", column: f"eq.{day}"}, max_rows=12000, quiet=True,
                                    **({"observation_read": observation_read} if observation_read is not None else {}))
                if rows:
                    for row in rows:
                        row["_stats_table"] = table
                        if table in ("apif_player_match", "fplci_player_match"):
                            _normalize_apif_row(row)
                        _t = str(unpack(row).get("team") or "")
                        if _t:
                            _TEAM_ROW_COUNTS.setdefault(day, {}).setdefault(_t, set()).add(norm(player_name(row)))
                    if scorer_keys is not None:
                        collect_scorer_observations(rows, scorer_keys, scorer_observations)
                    filtered = _aggregate_player_rows(rows, wanted_norms)
                    if not filtered:
                        # A nonempty table may have no rows for the requested
                        # players. Try the next real stats source instead.
                        continue
                    output.extend(filtered)
                    log(f"Player Stats {table} {day}: raw={len(rows)} relevant={len(filtered)} players={len(players)}")
                    found_for_table = True
                    break
            # Different sources may cover different players or markets.
            # Continue through other measured data tables rather than stopping
            # because a single player exists in the first source.
    # Final dedup keeps one merged player/match/day row.
    best: Dict[Tuple[str,str,str], Dict[str, Any]] = {}
    for row in output:
        data = unpack(row)
        player = norm(anyv(data, ["player_name", "player", "name", "athlete_name"], ""))
        event = norm(anyv(data, ["event_id", "match_id", "fixture_id", "game_id"], ""))
        _, _, match = match_parts(row)
        key = (row_date(row), player, event or norm(match))
        if player:
            if key in best:
                merged = _aggregate_player_rows([best[key], row])
                best[key] = merged[0] if merged else row
            else:
                best[key] = row
    clean = list(best.values())
    log(f"Player Stats candidates relevant: {len(clean)}")
    return clean

def _malformed_result_row(row: Dict[str, Any]) -> bool:
    """Reject structurally broken result rows before any match comparison."""
    data = unpack(row)
    source = str(data.get("source") or data.get("_result_table") or "").lower()
    home, away, _, _ = score_row(row)
    from netrattler_result_source_guard import malformed_worldcup_result
    if malformed_worldcup_result({"source": source, "home_team": home, "away_team": away}):
        return True
    if source in {"github:openfootball/world", "github:openfootball/europe"}:
        return True
    if re.search(r"\s+v(?:s)?\.?\s+", str(home or ""), re.I):
        return True
    if re.match(r"^\s*(?:\d+[-:]\d+|\([^)]*\)|\d+[-:]\d+.*a\.e\.t\.)\s*$", str(away or ""), re.I):
        return True
    return False


def _strict_team_match(a: Any, b: Any) -> bool:
    """Conservative identity check: normalized equality first, identity hub second."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if _identity_teams_match:
        try:
            return bool(_identity_teams_match(str(a), str(b)))
        except Exception:
            return False
    return False


_DAY_INDEX: Dict[int, Tuple[Any, ...]] = {}


def _results_by_day(results: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Index result rows by day once per results list (row_date parsing dominated runtime)."""
    key = id(results)
    cached = _DAY_INDEX.get(key)
    # Identitaet pruefen: id() wird nach Garbage Collection wiederverwendet; ohne
    # diesen Check landen Ergebnisse einer alten Liste in einer neuen Abrechnung.
    if cached and cached[2] is results and cached[0] == len(results):
        return cached[1]
    idx: Dict[str, List[Dict[str, Any]]] = {}
    for row in results:
        idx.setdefault(row_date(row), []).append(row)
    _DAY_INDEX[key] = (len(results), idx, results)
    return idx


def _wrong_competition_for_confirmed_melbourne_men(tip, result, home, away, day):
    """Exclude only identified copies of the same-day women's derby.

    The stored ESPN row and the public scoreboard/detail adapters carry the
    provider identity in different fields. Keep untyped conflicts fail-closed.
    """
    data = unpack(tip)
    if (day != "2026-12-19" or str(result.get("match_date") or "") != day
            or str(home).strip().casefold() != "melbourne city"
            or str(away).strip().casefold() != "melbourne victory"
            or str(data.get("league") or "").strip().casefold() != "australia - a league"
            or norm(result.get("home_team")) != "melbourne city"
            or norm(result.get("away_team")) != "melbourne victory"):
        return False

    source = str(result.get("source") or "").strip().casefold()
    table = str(result.get("_result_table") or "").strip().casefold()
    if source == "espn" and str(result.get("event_id") or "") == "401913220":
        return True  # Stored match_results representation (#150).

    nested = result.get("raw")
    if not isinstance(nested, dict) or score_row(result)[2:] != (0, 1):
        return False

    if table == "espn" and not source:
        # ESPN public scoreboard stores the provider event in raw instead of
        # the result-table event_id column.
        return str(nested.get("id") or "") == "401913220"
    if source == table == "fotmob":
        # Exact A-League Women Round 8 event on the provider match page.
        return str(nested.get("id") or nested.get("matchId") or "") == "1000020346"
    if source == table == "sofascoredetail":
        # The detail adapter omits league at the top level. Use the native
        # tournament and finished status, not team names or the score alone.
        tournament = nested.get("tournament")
        status = nested.get("status")
        if not isinstance(tournament, dict) or not isinstance(status, dict):
            return False
        return (str(tournament.get("name") or "").strip().casefold() in
                {"a-league, women", "a-league women"}
                and str(status.get("type") or "").casefold() == "finished")
    return False


def _find_result_strict(tip: Dict[str, Any], results: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Find a result only when date + both team identities agree. No fuzzy fallback."""
    tip_home, tip_away, _ = match_parts(tip)
    tip_day = row_date(tip)
    if not tip_home or not tip_away or not tip_day:
        return None

    matches: List[Dict[str, Any]] = []
    by_day = _results_by_day(results)
    day_rows = list(by_day.get(tip_day, []))
    if not day_rows:
        # Kick-off after midnight UTC / date shifts: accept the adjacent day only if both team
        # identities agree strictly (and the scores of all hits agree, see below).
        try:
            _d = datetime.fromisoformat(str(tip_day)[:10]).date()
            for _off in (1, -1):
                day_rows += by_day.get((_d + timedelta(days=_off)).isoformat(), [])
        except Exception:
            pass
    for row in day_rows:
        if _malformed_result_row(row):
            continue
        home, away, hs, aw = score_row(row)
        if hs is None or aw is None:
            continue
        if not (_strict_team_match(tip_home, home) and _strict_team_match(tip_away, away)):
            continue
        raw = unpack(row)
        if _wrong_competition_for_confirmed_melbourne_men(tip, raw, tip_home, tip_away, tip_day):
            continue
        matches.append({
            "home": home,
            "away": away,
            "home_score": hs,
            "away_score": aw,
            "home_score_ht": anyv(raw, ["home_score_ht", "ht_home", "halftime_home", "HTHG", "intHomeScoreHT"], None),
            "away_score_ht": anyv(raw, ["away_score_ht", "ht_away", "halftime_away", "HTAG", "intAwayScoreHT"], None),
            "raw": row,
            "match_score": 1.0,
            "result_source": str(raw.get("_result_table") or raw.get("source") or ""),
        })

    if not matches:
        return None

    # If multiple trusted sources disagree on the score, do not settle automatically.
    score_pairs = {(m["home_score"], m["away_score"]) for m in matches}
    if len(score_pairs) > 1:
        log(f"Result conflict {tip_day}: {tip_home} vs {tip_away} -> {sorted(score_pairs)}", "WARN")
        return None

    # Prefer rows with HT score and named external source.
    matches.sort(key=lambda m: (m.get("home_score_ht") is not None and m.get("away_score_ht") is not None, bool(m.get("result_source"))), reverse=True)
    return matches[0]

_CATEGORY_RE = {
    "women": re.compile(r"\b(womens?|woman|femin\w*|ladies|girls)\b|\bw\b|\(w\)", re.I),
    "u17": re.compile(r"\bu[- ]?17\b", re.I), "u18": re.compile(r"\bu[- ]?18\b", re.I),
    "u19": re.compile(r"\bu[- ]?19\b", re.I), "u20": re.compile(r"\bu[- ]?20\b", re.I),
    "u21": re.compile(r"\bu[- ]?21\b", re.I), "u23": re.compile(r"\bu[- ]?23\b", re.I),
    "reserve": re.compile(r"\b(ii|iii|reserves?|youth|academy)\b", re.I),
}


_ROMAN_RESERVE_RE = re.compile(r"\b(ii|iii)\b", re.I)


def _reserve_suffix(team: Any) -> str:
    """'Mallorca B' / 'Minnesota United 2' are the same reserve side as '... II'."""
    return re.sub(r"(?<=\w\w)\s+(b|2)\s*$", " II", str(team or ""), flags=re.I)


def _category_flags(league: Any, *teams: Any) -> frozenset:
    """Men/women/youth/reserve flags of a fixture (league first, then team names).

    Roman numerals mark a reserve side only in a TEAM name ('Bayern II'). In a
    league name they are the division tier ('Hungary NB III', 'Liga II'), so a
    result feed naming 'NB III' must not look like a reserve fixture while the
    tip says 'NB 3' - that kept such tips pending forever."""
    team_blob = " ".join(_reserve_suffix(t) for t in teams)
    league_blob = _ROMAN_RESERVE_RE.sub(" ", str(league or ""))
    blob = league_blob + " " + team_blob
    return frozenset(k for k, rx in _CATEGORY_RE.items() if rx.search(blob))


_ABBR = (("los angeles", "la"), ("saint", "st"), ("sankt", "st"), ("utd", "united"), ("international", "intl"),
         ("heart of midlothian", "hearts"), ("inverness caledonian thistle", "inverness ct"),
         ("internazionale", "inter"), ("czech republic", "czechia"))


def _abbr(x: Any) -> str:
    t = " " + norm(_reserve_suffix(x)) + " "
    for long, short in _ABBR:
        t = t.replace(f" {norm(long)} ", f" {short} ")
    # Tip feeds transliterate Nordic letters ("Vanloese", "Brattvaag"), result feeds do not.
    return t.replace("oe", "o").replace("aa", "a").strip()


def _contained_team_match(a: Any, b: Any) -> bool:
    """One normalized name's tokens are a subset of the other's ('Casertana FC' ~ 'Casertana',
    'SS Monopoli' ~ 'Monopoli', 'Wydad AC' ~ 'Wydad Casablanca'). Needs >=5 shared characters."""
    ta, tb = set(_abbr(a).split()), set(_abbr(b).split())
    if not ta or not tb:
        return False
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return small <= big and sum(len(t) for t in small) >= 5


_CATEGORY_TOKEN_RE = re.compile(r"^(u1[6-9]|u2[0-3]|w)$")
# Words shared by unrelated clubs never identify an opponent on their own.
_GENERIC_TEAM_TOKENS = {"atletico", "athletic", "deportivo", "sporting", "united", "racing", "real", "olimpia",
                        "olympic", "olympique", "dynamo", "dinamo", "lokomotiv", "spartak", "national",
                        "central", "juniors", "rovers", "wanderers", "sportivo", "union"}


def _core_tokens(x: Any) -> set:
    """Name tokens without youth/women markers (those are compared via _category_flags)."""
    return {t for t in _abbr(x).split() if not _CATEGORY_TOKEN_RE.match(t)}


def _anchored_pair_match(tip_home: str, tip_away: str, home: str, away: str) -> bool:
    """One side is clearly the same club, the other shares its distinctive name part.

    'Boston City Brasil' ~ 'Boston City U20' next to 'Betim', 'Metalac Gornji Milanovac' ~
    'Metalac GM' next to 'Borac Cacak'. A club plays one match per day, so this cannot pick a
    second fixture; generic words alone ('Atletico') never count."""
    def same(a: str, b: str) -> bool:
        ta, tb = _core_tokens(a), _core_tokens(b)
        if not ta or not tb:
            return False
        small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        return _strict_team_match(a, b) or (small <= big and sum(len(t) for t in small) >= 5)

    def near(a: str, b: str) -> bool:
        return any(len(t) >= 5 and t not in _GENERIC_TEAM_TOKENS for t in _core_tokens(a) & _core_tokens(b))

    return (same(tip_home, home) and (same(tip_away, away) or near(tip_away, away))) or \
           (same(tip_away, away) and near(tip_home, home))


# Geprueft: derselbe Verein unter zwei Feed-Namen. Gilt nur, wenn der Gegner strikt passt.
_REVIEWED_ALIASES = (
    ("Atletico Mineiro", "Atletico-MG"), ("Bodrumspor", "Bodrum FK"), ("PSV", "PSV Eindhoven"),
    ("Arda", "Arda Kardzhali"), ("MK Dons", "Milton Keynes Dons"), ("Inter Toronto", "York United"),
    ("University College Dublin", "UCD"), ("Akademisk Boldklub", "AB"), ("BKMA Yerevan", "BKMA"),
    ("Amedspor", "Amed Sportif"), ("Amedspor", "Amed"), ("Amedspor", "Amed SFK"),
    ("Athletic Bilbao", "Athletic Club"), ("Sfax Railway Sport", "Sfax Railways"),
    ("Ullensaker/Kisa", "Ull/Kisa"), ("DAC 1904", "Dunajska Streda"),
    ("Asociacion Deportiva Tarma", "ADT"), ("Oulun Luistinseura", "OLS"),
    ("Malawi Armed Forces College FC", "MAFCO"), ("Mikkelin Palloilijat", "MP"),
    ("Sporting Club Jacksonville", "Sporting JAX"), ("Gimnasia La Plata", "Gimnasia LP"),
    ("CSD Rangers", "Rangers de Talca"), ("Civil Service United", "CIVO United"),
)


def _reviewed_alias_match(a: Any, b: Any) -> bool:
    pair = {_abbr(a), _abbr(b)}
    return any(pair == {_abbr(x), _abbr(y)} for x, y in _REVIEWED_ALIASES)


def _reviewed_alias_pair(tip_home: str, tip_away: str, home: str, away: str) -> bool:
    """Both sides identical or reviewed alias, with at least one side strict."""
    strict_h, strict_a = _strict_team_match(tip_home, home), _strict_team_match(tip_away, away)
    return (strict_h and _reviewed_alias_match(tip_away, away)) or \
           (strict_a and _reviewed_alias_match(tip_home, home))


def _lenient_find_result(tip: Dict[str, Any], results: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Fallback for naming/timezone differences between the tip and the result feed.

    Accepted only when ALL hold: both teams match by strict identity or token-containment,
    the result day is the tip day or +-1 day, men/women/youth/reserve flags agree (tip league +
    names vs result league + names), and exactly ONE distinct score candidate exists.
    Anything ambiguous stays unsettled."""
    tip_home, tip_away, _ = match_parts(tip)
    tip_day = row_date(tip)
    if not tip_home or not tip_away or not tip_day:
        return None
    try:
        base = date.fromisoformat(tip_day)
    except ValueError:
        return None
    days = {(base + timedelta(days=d)).isoformat() for d in (-1, 0, 1)}
    tip_flags = _category_flags(tip.get("league"), tip_home, tip_away)
    cands: List[Dict[str, Any]] = []
    _idx = _results_by_day(results)
    for row in [r for d in sorted(days) for r in _idx.get(d, [])]:
        if _malformed_result_row(row):
            continue
        home, away, hs, aw = score_row(row)
        if hs is None or aw is None:
            continue
        ok_h = _strict_team_match(tip_home, home) or _contained_team_match(tip_home, home)
        ok_a = _strict_team_match(tip_away, away) or _contained_team_match(tip_away, away)
        if not (ok_h and ok_a) and not _anchored_pair_match(tip_home, tip_away, home, away) \
                and not _reviewed_alias_pair(tip_home, tip_away, home, away):
            continue
        if _wrong_competition_for_confirmed_melbourne_men(tip, unpack(row), tip_home, tip_away, tip_day):
            continue
        if _category_flags(unpack(row).get("league"), home, away) != tip_flags:
            continue
        cands.append((row, home, away, hs, aw))
    if len({(c[3], c[4]) for c in cands}) != 1:
        return None
    row, home, away, hs, aw = cands[0]
    raw = unpack(row)
    return {
        "home": home, "away": away, "home_score": hs, "away_score": aw,
        "home_score_ht": anyv(raw, ["home_score_ht", "ht_home", "halftime_home", "HTHG", "intHomeScoreHT"], None),
        "away_score_ht": anyv(raw, ["away_score_ht", "ht_away", "halftime_away", "HTAG", "intAwayScoreHT"], None),
        "raw": row, "match_score": 0.9,
        "result_source": str(raw.get("_result_table") or raw.get("source") or ""),
    }


def _has_corners(res: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(res, dict):
        return False
    h, a = _result_team_pair(res, ["home_corners", "corners_home", "HC", "homeCorners"],
                             ["away_corners", "corners_away", "AC", "awayCorners"])
    return h is not None and a is not None


def _verified_guadalajara_mens_corners(tip, results):
    """Exact October derby crosswalk: men's local ESPN date, measured UTC corners."""
    data = unpack(tip)
    home, away, _ = match_parts(tip)
    if (row_date(tip) != "2026-10-20" or str(data.get("league") or "").strip().casefold() != "liga mx"
            or str(data.get("market") or "").strip().casefold() != "corners"
            or str(data.get("group_key") or "").strip().casefold() != "corners"
            or (str(home).strip().casefold(), str(away).strip().casefold()) != ("guadalajara", "necaxa")):
        return None
    scoped = []
    exact_mens_final = False
    for row in results:
        raw = unpack(row)
        if (row_date(row) == "2026-10-20" and str(raw.get("source") or "").strip().casefold() == "espn"
                and str(raw.get("event_id") or "") == "401876934"
                and str(raw.get("status") or "").strip().casefold() == "finished"):
            h, a, hs, aw = score_row(row)
            if (str(h).strip().casefold(), str(a).strip().casefold(), hs, aw) != ("guadalajara", "necaxa", 1, 0):
                return None
            exact_mens_final = True
        # The same-day women's ESPN row has no retained gender label.
        if (row_date(row) == "2026-10-20" and str(raw.get("source") or "").casefold() == "espn"
                and str(raw.get("event_id") or "") == "401924374"):
            continue
        scoped.append(row)
    if not exact_mens_final:
        return None
    resolved = _find_result_core(tip, scoped)
    if not resolved or (resolved["home_score"], resolved["away_score"]) != (1, 0):
        return None
    # Never suppress a remaining incompatible candidate, even if a strict
    # local-day score was found and the adjacent-day fallback was not used.
    if _lenient_find_result(tip, scoped) is None:
        return None
    measured = []
    for row in scoped:
        raw = unpack(row)
        fid = str(raw.get("fixture_id") or "")
        if (row_date(row) != "2026-10-21" or raw.get("_result_table") != "netrattler_api_corner_history"
                or str(raw.get("league_id") or "") != "262" or
                fid not in {"1551004", "9401876934"}):
            continue
        h, a, hs, aw = score_row(row)
        if (norm(h) not in {"guadalajara", "guadalajara chivas"} or norm(a) != "necaxa" or (hs, aw) != (1, 0)):
            return None
        corners = (raw.get("home_corners"), raw.get("away_corners"))
        if any(type(n) is not int or n < 0 for n in corners):
            return None
        measured.append((fid, corners, row))
    if not measured or len({e[1] for e in measured}) != 1:
        return None
    result = dict(resolved)
    result["home_corners"], result["away_corners"] = measured[0][1]
    result["raw"] = measured[0][2]
    result["result_source"] = "netrattler_api_corner_history"
    return result


def find_result(tip: Dict[str, Any], results: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Ergebnis finden; bei Ecken-Tipps bevorzugt eine Quelle (z.B. FotMob), die Ecken wirklich liefert."""
    verified = _verified_guadalajara_mens_corners(tip, results)
    if verified is not None:
        return verified
    res = _find_result_core(tip, results)
    if res is not None and not _has_corners(res) and (group_of(tip) == "corners" or category_of(tip) in {"corners", "team_corners", "match_corners"}):
        with_c = [r for r in results if _has_corners(r)]
        alt = _find_result_core(tip, with_c) if with_c else None
        if alt is not None:
            return alt
    return res


def _find_result_core(tip: Dict[str, Any], results: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    strict = _find_result_strict(tip, results)
    if strict is not None:
        # The identity hub equates 'Tokyo Verdy Beleza' (women) with 'Tokyo Verdy' (men):
        # never settle a women/youth/reserve tip with a differently-categorised result.
        raw = unpack(strict.get("raw") or {})
        tip_home, tip_away, _ = match_parts(tip)
        if _category_flags(tip.get("league"), tip_home, tip_away) == \
                _category_flags(raw.get("league"), strict.get("home"), strict.get("away")):
            return _borrow_halftime(tip, strict, results)
        # Wrong category (e.g. the senior game for a U19 tip): fall through to the
        # category-filtered search, which may hold the '... U19' / '(W)' row.
    return _borrow_halftime(tip, _lenient_find_result(tip, results), results)


def _borrow_halftime(tip: Dict[str, Any], res: Optional[Dict[str, Any]],
                     results: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Take a missing half-time score from a sister row of the SAME fixture.

    Feeds date late kick-offs differently (ESPN local day without HT, FotMob UTC
    next day with HT). The exact-day row won, so HT tips stayed pending although
    the half-time score was stored. Accepted only within +-1 day with both team
    identities, equal full-time score, equal category and one agreeing HT pair."""
    if res is None or (res.get("home_score_ht") is not None and res.get("away_score_ht") is not None):
        return res
    tip_home, tip_away, _ = match_parts(tip)
    try:
        base = date.fromisoformat(row_date(tip))
    except ValueError:
        return res
    tip_flags = _category_flags(tip.get("league"), tip_home, tip_away)
    by_day = _results_by_day(results)
    found = set()
    for off in (-1, 0, 1):
        for row in by_day.get((base + timedelta(days=off)).isoformat(), []):
            if _malformed_result_row(row):
                continue
            home, away, hs, aw = score_row(row)
            if (hs, aw) != (res.get("home_score"), res.get("away_score")):
                continue
            if not ((_strict_team_match(tip_home, home) or _contained_team_match(tip_home, home))
                    and (_strict_team_match(tip_away, away) or _contained_team_match(tip_away, away))):
                continue
            raw = unpack(row)
            if _category_flags(raw.get("league"), home, away) != tip_flags:
                continue
            h = as_int(anyv(raw, ["home_score_ht", "ht_home", "halftime_home", "HTHG", "intHomeScoreHT"], None), -1)
            a = as_int(anyv(raw, ["away_score_ht", "ht_away", "halftime_away", "HTAG", "intAwayScoreHT"], None), -1)
            if 0 <= h <= hs and 0 <= a <= aw:
                found.add((h, a))
    if len(found) != 1:
        return res
    h, a = next(iter(found))
    return {**res, "home_score_ht": h, "away_score_ht": a}


def player_name(row: Dict[str, Any]) -> str:
    return str(anyv(unpack(row), ["player_name", "player", "name", "athlete", "athlete_name", "selection"], ""))



def player_stats_values(row: Dict[str, Any]) -> Dict[str, Optional[float]]:
    return {key: _observed_player_value(row, key) for key in _OBSERVED_STAT_COLUMNS}


def find_player_stat(leg: Dict[str, Any], stats: Sequence[Dict[str, Any]], *, consistent_participation: bool = False) -> Optional[Dict[str, Any]]:
    data = unpack(leg)
    wanted_player = str(anyv(data, ["player", "player_name", "selection"], ""))
    wanted_home, wanted_away, wanted_match = match_parts(leg)
    wanted_day = row_date(leg)
    best, best_score = None, 0.0
    tied_participation = set()
    for row in stats:
        if row_date(row) != wanted_day:
            continue
        p_score = similarity(wanted_player, player_name(row))
        if p_score < 0.72:
            continue
        cand_home, cand_away, candidate_match = match_parts(row)
        if wanted_home and wanted_away and cand_home and cand_away:
            if not (_strict_team_match(wanted_home, cand_home) and _strict_team_match(wanted_away, cand_away)):
                continue
            m_score = 1.0
        elif wanted_match and candidate_match:
            m_score = similarity(wanted_match, candidate_match)
            if m_score < 0.78:
                continue
        elif (wanted_home and wanted_away) and str(unpack(row).get("team") or "").strip() and (
                _strict_team_match(wanted_home, str(unpack(row).get("team")))
                or _strict_team_match(wanted_away, str(unpack(row).get("team")))):
            # Quelle ohne Gegner-Spalte (apif_player_match): Team des Spielers muss eine Seite des Spiels sein.
            m_score = 0.9
        elif wanted_match or (wanted_home and wanted_away):
            # Name + date alone is insufficient: a player may have multiple
            # records, or the fixture identity might be missing.
            continue
        else:
            m_score = 0.0
        score = p_score * 0.78 + m_score * 0.22
        if score > best_score:
            best_score, best = score, row
            tied_participation.clear()
        if consistent_participation and score == best_score:
            minutes = _observed_count(anyv(unpack(row), ["minutes", "minutes_played"], None))
            tied_participation.add(minutes is not None and minutes > 0)
    if best and best_score >= 0.74:
        # A tie in legacy identity score must not decide whether a standalone
        # scorer has a measured appearance. Both permutations defer to the
        # existing exact native receipt path, never to guessed participation.
        if consistent_participation and len(tied_participation) > 1:
            return None
        return best
    # Adjacent-day fallback requires an exact player name and BOTH teams.
    # A team-only log is insufficient; ambiguous fixture identities stay pending.
    adjacent = {}
    wanted_dt = parse_dt(wanted_day)
    for row in stats:
        data = unpack(row)
        observed_dt = parse_dt(row_date(row))
        if not wanted_dt or not observed_dt or abs((observed_dt.date() - wanted_dt.date()).days) != 1:
            continue
        if norm(wanted_player) != norm(player_name(row)):
            continue
        home, away, _ = match_parts(row)
        team, opponent = str(data.get("team") or ""), str(data.get("opponent") or "")
        pair = (home, away) if home and away else (team, opponent)
        if not all(pair) or not wanted_home or not wanted_away:
            continue
        if not ((_strict_team_match(wanted_home, pair[0]) and _strict_team_match(wanted_away, pair[1]))
                or (_strict_team_match(wanted_home, pair[1]) and _strict_team_match(wanted_away, pair[0]))):
            continue
        event = str(anyv(data, ["event_id", "match_id", "fixture_id"], ""))
        if not event:
            continue
        adjacent.setdefault((row_date(row), event), row)
    return next(iter(adjacent.values())) if len(adjacent) == 1 else None

def market_line(text: str, default: float = 1.0) -> float:
    low_txt = str(text).lower()
    if any(x in low_txt for x in ["over25", "over_25", "over 2.5", "over2.5", "o2.5"]):
        return 2.5
    if any(x in low_txt for x in ["over15_ht", "over 1.5 ht", "over1.5 ht", "o1.5 ht"]):
        return 1.5
    plus = re.search(r"(\d+(?:\.\d+)?)\s*\+", str(text))
    if plus:
        return as_float(plus.group(1), default)
    over = re.search(r"over\s*(\d+(?:\.\d+)?)", str(text), re.I)
    if over:
        return math.floor(as_float(over.group(1), default)) + 1
    return default


def category_of(row: Dict[str, Any]) -> str:
    data = unpack(row)
    explicit = str(data.get("category") or "").lower().strip()
    aliases = {
        "shots_on_target": "sot", "shot_on_target": "sot", "cards": "ambiguous_booking",
        "booked": "ambiguous_booking", "fouls_committed": "fouls", "fouls_drawn": "fouls_won",
        "tackles": "tackles_committed", "tackles_made": "tackles_committed",
        "tackled": "tackles_received", "goalscorer": "score", "corners": "corners",
        "saves": "saves", "goalkeeper_saves": "saves", "keeper_saves": "saves",
        "cards_total": "match_cards", "total_cards": "match_cards",
        "shots_total": "team_shots", "total_shots": "team_shots",
        "shots_on_target_total": "match_sot", "sot_total": "match_sot",
    }
    explicit = aliases.get(explicit, explicit)
    # The normalized category alone is not the bookmaker's card contract.
    # A generic booking can include red cards; only explicit yellow wording
    # from the selection/market itself establishes a yellow-only count.
    native_market = " ".join(str(data.get(key) or "") for key in
                             ("selection", "pick", "bet", "tip", "market", "type", "bet_type")).lower()
    native_market = native_market.replace("_", " ").replace("-", " ")
    generic_booking = bool(re.search(r"\b(?:booked|carded)\b|\breceive[ _-]+(?:a[ _-]+)?card\b", native_market))
    yellow_wording = bool(re.search(r"\byellow[ _-]+cards?\b", native_market))
    if explicit == "yellow_cards" and generic_booking and not yellow_wording:
        return "ambiguous_booking"
    if explicit:
        return explicit
    low = market_text(row).lower()
    if "score or assist" in low:
        return "score_assist"
    if "assist" in low:
        return "assist"
    if "goalscorer" in low or "to score" in low:
        return "score"
    if "shot on target" in low or "shots on target" in low or "sot" in low:
        return "sot"
    if "shot" in low:
        return "shots"
    if "foul won" in low or "to be fouled" in low:
        return "fouls_won"
    if "foul" in low:
        return "fouls"
    if "tackles received" in low or "to be tackled" in low:
        return "tackles_received"
    if "tackle" in low:
        return "tackles_committed"
    if "save" in low:
        return "saves"
    if "yellow card" in low:
        return "yellow_cards"
    if generic_booking:
        return "ambiguous_booking"
    if "corner" in low or "ecken" in low:
        return "corners"
    return ""


def _ht_scores(result: Dict[str, Any]) -> Tuple[int, int]:
    """Half-time score from the matched result: explicit fields first, then the raw row
    (match_results stores ht_home / ht_away)."""
    raw = unpack(result.get("raw") or {})
    # FotMob HT was wrong until 2026-10-17 (pre-goal score / unrecognised HT
    # event). The parser is fixed and old values were cleared; still reject any
    # HT that is impossible against the full-time score.
    h = result.get("home_score_ht")
    a = result.get("away_score_ht")
    if h is None or a is None:
        h = anyv(raw, ["HTHG", "home_score_ht", "ht_home", "halftime_home", "intHomeScoreHT"], None)
        a = anyv(raw, ["HTAG", "away_score_ht", "ht_away", "halftime_away", "intAwayScoreHT"], None)
    hh = as_int(h, -1) if h is not None else -1
    aa = as_int(a, -1) if a is not None else -1
    ft_h, ft_a = result.get("home_score"), result.get("away_score")
    if hh >= 0 and aa >= 0 and ft_h is not None and ft_a is not None:
        if hh > as_int(ft_h, 99) or aa > as_int(ft_a, 99):
            return -1, -1
    return hh, aa


def settle_score_market(tip: Dict[str, Any], result: Dict[str, Any]) -> Tuple[str, str]:
    hs, aw = int(result["home_score"]), int(result["away_score"])
    total = hs + aw
    low = (market_text(tip) + " " + str(anyv(unpack(tip), ["message", "text", "tip_text"], ""))).lower()

    if "btts ht" in low or "btts_ht" in low:
        hth, hta = _ht_scores(result)
        if hth < 0 or hta < 0:
            return "pending", "Halbzeit-Resultat fehlt"
        return ("win" if hth > 0 and hta > 0 else "loss", f"HT {hth}:{hta}")

    if "over 1.5 ht" in low or "over15_ht" in low:
        hth, hta = _ht_scores(result)
        if hth < 0 or hta < 0:
            return "pending", "Halbzeit-Resultat fehlt"
        return ("win" if hth + hta > 1.5 else "loss", f"HT {hth}:{hta}")

    category = category_of(tip)
    selection = str(anyv(unpack(tip), ["tip", "selection", "pick", "bet", "player"], "")).strip().lower()

    if category == "half_goals_1st":
        hth, hta = _ht_scores(result)
        if hth < 0 or hta < 0:
            return "pending", "Halbzeit-Resultat fehlt"
        value = hth + hta
        line = as_float(anyv(unpack(tip), ["line"], 0), 0) or market_line(market_text(tip), 1.0)
        return ("win" if value >= line else "loss", f"1.HZ Tore {value} · Linie {line:g}")

    if category == "half_goals_2nd":
        hth, hta = _ht_scores(result)
        if hth < 0 or hta < 0:
            return "pending", "Halbzeit-Resultat für 2.HZ fehlt"
        value = total - hth - hta
        line = as_float(anyv(unpack(tip), ["line"], 0), 0) or market_line(market_text(tip), 1.0)
        return ("win" if value >= line else "loss", f"2.HZ Tore {value} · Linie {line:g}")

    # Double Chance is settled from the same trusted FT score as 1X2.
    if category == "double_chance" or "double chance" in low:
        token = re.sub(r"[^12x]", "", selection)
        if not token:
            token = re.sub(r"[^12x]", "", low)
        actual = "1" if hs > aw else "2" if aw > hs else "x"
        wanted = None
        for candidate in ("1x", "x2", "12"):
            if candidate in token:
                wanted = candidate
                break
        if not wanted:
            return "pending", f"{hs}:{aw} · Double-Chance-Auswahl nicht erkannt"
        return ("win" if actual in wanted else "loss", f"{hs}:{aw} · DC {wanted.upper()} → {actual.upper()}")

    # 1X2 / Match Result
    if category == "result" or group_of(tip) == "1x2" or "1x2" in low or "match result" in low:
        home_tokens = {"1", "home", "home win", "heim", "heim sieg", "heimsieg"}
        draw_tokens = {"x", "draw", "unentschieden"}
        away_tokens = {"2", "away", "away win", "auswarts", "auswärtssieg", "auswartssieg", "auswärts sieg", "away team"}
        actual = "1" if hs > aw else "2" if aw > hs else "x"
        wanted = "1" if selection in home_tokens else "x" if selection in draw_tokens else "2" if selection in away_tokens else ""
        if not wanted:
            # Common saved text variants like '1 @ 1.80' / 'Tip: 2'.
            mm = re.search(r"(?:^|\b)(1|x|2)(?:\b|$)", selection, re.I)
            wanted = mm.group(1).lower() if mm else ""
        if not wanted:
            return "pending", f"{hs}:{aw} · 1X2-Auswahl nicht erkannt"
        return ("win" if wanted == actual else "loss", f"{hs}:{aw} · 1X2 {wanted.upper()} → {actual.upper()}")

    # Combo BTTS + Over 2.5 muss BEIDES treffen.
    if (
        ("btts" in low or "both teams" in low)
        and ("over25" in low or "over 2.5" in low or "over2.5" in low or "total goals" in low)
    ):
        line = 2.5
        return ("win" if (hs > 0 and aw > 0 and total > line) else "loss", f"{hs}:{aw} · BTTS {'YES' if hs > 0 and aw > 0 else 'NO'} · Tore {total} · Over {line}")

    if "btts" in low or "both teams" in low:
        return ("win" if hs > 0 and aw > 0 else "loss", f"{hs}:{aw}")
    if "over25" in low or "over_25" in low or "over 2.5" in low or "over2.5" in low:
        line = 2.5
        return ("win" if total > line else "loss", f"{hs}:{aw} · Tore {total} · Over {line}")
    if "over" in low:
        match = re.search(r"over\s*([0-9]+(?:\.[0-9]+)?)", low)
        line = as_float(match.group(1), 2.5) if match else 2.5
        return ("win" if total > line else "loss", f"{hs}:{aw} · Tore {total} · Over {line}")
    if "under" in low:
        match = re.search(r"under\s*([0-9]+(?:\.[0-9]+)?)", low)
        line = as_float(match.group(1), 2.5) if match else 2.5
        return ("win" if total < line else "loss", f"{hs}:{aw} · Tore {total} · Under {line}")
    return "pending", f"{hs}:{aw} · Markt nicht erkannt"


def _result_team_pair(result: Dict[str, Any], home_keys: Sequence[str], away_keys: Sequence[str]) -> Tuple[Optional[float], Optional[float]]:
    # API-Football/FotMob-Zeilen tragen Statistiken auf oberster Ebene, DB-Zeilen in raw.
    top = {k: v for k, v in result.items() if k != "raw" and v not in (None, "")}
    raw = {**unpack(result.get("raw") or {}), **top}
    home_v = anyv(raw, home_keys, None)
    away_v = anyv(raw, away_keys, None)
    if home_v in (None, "") or away_v in (None, ""):
        return None, None
    return as_float(home_v), as_float(away_v)


def _leg_team_value(leg: Dict[str, Any], home_value: float, away_value: float, total_if_unknown: bool = True) -> Optional[float]:
    data = unpack(leg)
    team = str(anyv(data, ["team", "selection_team"], ""))
    # Builder team legs often store the team/selection in `player` for schema compatibility.
    if not team:
        candidate = str(anyv(data, ["player", "selection"], ""))
        if candidate and candidate.lower() not in {"yes", "no", "over", "under", "1", "x", "2"}:
            team = candidate
    home, away, _ = match_parts(leg)
    if team and similarity(team, home) >= 0.75:
        return home_value
    if team and similarity(team, away) >= 0.75:
        return away_value
    return home_value + away_value if total_if_unknown else None


_CORNER_RESULT_CATEGORIES = {"corners", "team_corners", "match_corners"}
_PLAYER_CORNER_CATEGORIES = {"player_corner", "player_corners", "player_corner_kick", "player_corner_kicks", "corner_player", "corners_player"}
_CORNER_COUNT_LABEL = r"(?:(?:full match total|full match|match total|match|total|number of|team) )?(?:corners?|corner kicks?|ecken|eckbälle)"
_CORNER_NUMBER = r"\d+(?:[.,]\d+)?\+?"
_CORNER_DIRECTION = r"(?:over|under|über|unter|o|u)"
_CORNER_GENERIC_SELECTION = re.compile(
    rf"(?:{_CORNER_COUNT_LABEL}(?: (?:{_CORNER_DIRECTION} )?{_CORNER_NUMBER})?"
    rf"|{_CORNER_DIRECTION}(?: {_CORNER_NUMBER})?(?: {_CORNER_COUNT_LABEL})?"
    rf"|{_CORNER_NUMBER} {_CORNER_COUNT_LABEL}|total|match)\Z"
)


def _corner_result_scope(leg: Dict[str, Any], category: str) -> Optional[str]:
    """Only existing, explicit team/match corner contracts can use team totals.

    Individual-player corner measurements are not supported by this path.
    Builder team legs historically overload the player field with a club or
    generic total selection; permit those, never an unmatched player name.
    """
    if category not in _CORNER_RESULT_CATEGORIES:
        return None
    data = unpack(leg)
    if any(data.get(key) not in (None, "") for key in (
            "player_id", "player_name", "player_team_id", "athlete_id", "athlete", "athlete_name")):
        return None
    if any(re.search(r"\b(?:player|spieler|athlete)\b", str(data.get(key) or "").casefold().replace("_", " "))
           for key in ("type", "bet_type", "market_scope", "scope", "participant_type")):
        return None
    home, away, _ = match_parts(leg)
    named = set()

    def label(value):
        return re.sub(r"\s+", " ", str(value).strip().casefold().replace("_", " ").replace(" - ", " "))

    def exact_side(value):
        sides = [side for side, club in (("home", home), ("away", away))
                 if club and _strict_team_match(value, club)]
        return sides[0] if len(sides) == 1 else None

    for key in ("team", "selection_team", "player", "selection"):
        value = data.get(key)
        if value in (None, ""):
            continue
        side = exact_side(value)
        if side:
            named.add(side)
        elif key in ("team", "selection_team") and label(value) not in {"total", "match"}:
            return None
        elif not _CORNER_GENERIC_SELECTION.fullmatch(label(value)):
            return None
    if len(named) > 1 or (category == "team_corners" and not named):
        return None
    if category == "match_corners" and named:
        return None

    # Do not introduce a new team grading route. If the historical resolver's
    # side disagrees with the proven exact identity, defer instead.
    if category != "match_corners":
        legacy_team = str(anyv(data, ["team", "selection_team"], ""))
        if not legacy_team:
            candidate = str(anyv(data, ["player", "selection"], ""))
            if candidate and candidate.lower() not in {"yes", "no", "over", "under", "1", "x", "2"}:
                legacy_team = candidate
        legacy_side = ("home" if legacy_team and similarity(legacy_team, home) >= .75
                       else "away" if legacy_team and similarity(legacy_team, away) >= .75
                       else None)
        if named != ({legacy_side} if legacy_side else set()):
            return None

    # A player name may appear only in a free-text selection/market field.
    # Do not interpret arbitrary text as a full-match market. If the exact
    # side is already proven, the club may also prefix the market label.
    club = home if named == {"home"} else away if named == {"away"} else ""
    for key in ("market", "market_name", "selection", "pick", "bet", "tip"):
        value = data.get(key)
        if value in (None, ""):
            continue
        text = label(value)
        if _CORNER_GENERIC_SELECTION.fullmatch(text):
            continue
        if club:
            if exact_side(value) in named:
                continue
            prefix = label(club) + " "
            if text.startswith(prefix) and _CORNER_GENERIC_SELECTION.fullmatch(text[len(prefix):]):
                continue
        return None
    # An explicit team/match label cannot contradict the proven scope.
    labels = [label(data.get(key) or "") for key in
              ("market", "market_name", "selection", "pick", "bet", "tip")]
    if category == "corners" and not any(labels):
        return None
    match_wording = any(re.search(r"\bmatch (?:total )?(?:corners?|corner kicks?|ecken)\b", t) for t in labels)
    team_wording = any(re.search(r"\bteam (?:corners?|corner kicks?|ecken)\b", t) for t in labels)
    if (named and match_wording) or (not named and team_wording):
        return None
    if category == "corners" and not named and not match_wording and group_of(leg) == "props":
        return None
    return next(iter(named)) if named else "match"


def team_corner_value(leg: Dict[str, Any], result: Dict[str, Any]) -> Optional[float]:
    home_v, away_v = _result_team_pair(
        result,
        ["home_corners", "corners_home", "HC", "homeCorners"],
        ["away_corners", "corners_away", "AC", "awayCorners"],
    )
    if home_v is None or away_v is None:
        return None
    scope = _corner_result_scope(leg, category_of(leg))
    return {"home": home_v, "away": away_v, "match": home_v + away_v}.get(scope)


def _settle_result_stat_market(leg: Dict[str, Any], result: Dict[str, Any], category: str, line: float, text: str) -> Tuple[str, str]:
    key_map = {
        "team_corners": (["home_corners", "corners_home", "HC", "homeCorners"], ["away_corners", "corners_away", "AC", "awayCorners"], "Corners", True),
        "match_corners": (["home_corners", "corners_home", "HC", "homeCorners"], ["away_corners", "corners_away", "AC", "awayCorners"], "Corners", True),
        "corners": (["home_corners", "corners_home", "HC", "homeCorners"], ["away_corners", "corners_away", "AC", "awayCorners"], "Corners", True),
        "team_cards": (["home_cards", "cards_home", "HY", "home_yellow", "home_yellow_cards"], ["away_cards", "cards_away", "AY", "away_yellow", "away_yellow_cards"], "Cards", True),
        "match_cards": (["home_cards", "cards_home", "HY", "home_yellow", "home_yellow_cards"], ["away_cards", "cards_away", "AY", "away_yellow", "away_yellow_cards"], "Cards", True),
        "team_shots": (["home_shots", "shots_home", "HS", "homeShots"], ["away_shots", "shots_away", "AS", "awayShots"], "Shots", True),
        "match_sot": (["home_sot", "sot_home", "HST", "homeShotsOnTarget"], ["away_sot", "sot_away", "AST", "awayShotsOnTarget"], "SOT", True),
    }
    spec = key_map.get(category)
    if not spec:
        return "pending", f"Match-Markt {category or text} nicht unterstützt"
    home_keys, away_keys, label, total_if_unknown = spec
    home_v, away_v = _result_team_pair(result, home_keys, away_keys)
    if home_v is None or away_v is None:
        return "pending", f"{label}-Stats fehlen"

    low = text.lower()
    if category == "team_cards" and ("both teams" in low or "beide teams" in low):
        threshold = max(1.0, line)
        status = "win" if home_v >= threshold and away_v >= threshold else "loss"
        return status, f"Cards Heim {home_v:g} · Auswärts {away_v:g} · beide ≥ {threshold:g}"

    if category in _CORNER_RESULT_CATEGORIES:
        scope = _corner_result_scope(leg, category)
        if scope is None:
            return "pending", "Ecken-Markt nicht als Team/Match belegt"
        value = {"home": home_v, "away": away_v, "match": home_v + away_v}[scope]
    else:
        value = home_v + away_v if category.startswith("match_") else _leg_team_value(leg, home_v, away_v, total_if_unknown=total_if_unknown)
    if value is None:
        return "pending", f"{label}-Team nicht erkannt"
    if "under" in low:
        status = "win" if value < line else "loss"
        op = "<"
    else:
        status = "win" if value >= line else "loss"
        op = "≥"
    return status, f"{label} {value:g} · {op} {line:g}"


_OBSERVED_STAT_COLUMNS = {
    "shots": ("shots", "total_shots", "shot_total", "shot_attempts"),
    "sot": ("sot", "shots_on_target", "shot_on_target", "on_target"),
    "fouls": ("fouls_committed", "fouls", "fouls_made", "fc"),
    "fouls_won": ("fouls_won", "fouls_drawn", "fouled", "fd"),
    "tackles": ("total_tackles", "tackles"),
    "tackles_committed": ("tackles_committed", "total_tackles", "tackles"),
    "tackles_received": ("tackles_received", "times_tackled", "tackled"),
    "yellow_cards": ("yellow_cards", "yc"),
    "goals": ("goals", "goal", "goals_scored"),
    "assists": ("assists", "assist"),
    "corners": ("corners", "corner_kicks"),
    "saves": ("saves", "goalkeeper_saves", "keeper_saves"),
}


def _observed_count(value: Any) -> Optional[float]:
    """A measured count must be finite, nonnegative and integral."""
    if isinstance(value, bool):
        return None
    try:
        count = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return count if math.isfinite(count) and count >= 0 and count.is_integer() else None


def _observed_player_value(row: Dict[str, Any], category: str) -> Optional[float]:
    key = {"score": "goals", "assist": "assists"}.get(category, category)
    data = unpack(row)
    for col in _OBSERVED_STAT_COLUMNS.get(key, ()):
        count = _observed_count(data.get(col))
        if count is not None:
            return count
    name = anyv(data, ["stat_name", "stat", "metric", "stat_type"], "")
    recognized = _player_stat_category_name(name)
    if recognized == key or (key == "tackles_committed" and recognized == "tackles"):
        return _observed_count(anyv(data, ["stat_value", "value", "statValue"], None))
    return None


def _has_observed_player_stat(row: Dict[str, Any], category: str) -> bool:
    return _observed_player_value(row, category) is not None


_TEAM_ROW_COUNTS: Dict[str, Dict[str, set]] = {}  # Tag -> Team -> Spielernamen aller geladenen Rohzeilen


def _match_covered_player_absent(leg: Dict[str, Any], stats: Sequence[Dict[str, Any]]) -> bool:
    """Only infer a non-appearance from a verified, two-team fixture roster.

    The day/team cache includes unrelated fixtures and incomplete single-team
    ESPN/FPLCI rosters. Fourteen players from *one* team do not prove that an
    opposing player was absent; missing coverage must remain pending.
    """
    data = unpack(leg)
    wanted_player = str(anyv(data, ["player", "player_name", "selection"], ""))
    home, away, _ = match_parts(leg)
    day = row_date(leg)
    if not (wanted_player and home and away and day):
        return False

    # Require an actual row tied to this exact home/away fixture. Date and
    # similar team name alone are insufficient evidence of a complete lineup.
    fixture_confirmed = False
    for row in stats:
        if row_date(row) != day:
            continue
        row_home, row_away, _ = match_parts(row)
        if (row_home and row_away and _strict_team_match(home, row_home)
                and _strict_team_match(away, row_away)):
            fixture_confirmed = True
            break
    if not fixture_confirmed:
        return False

    teams: Dict[str, set] = {}
    for team, names in _TEAM_ROW_COUNTS.get(day, {}).items():
        teams.setdefault(team, set()).update(names)
    for row in stats:
        if row_date(row) == day:
            team = str(unpack(row).get("team") or "")
            if team:
                teams.setdefault(team, set()).add(norm(player_name(row)))

    home_names: set = set()
    away_names: set = set()
    for team, names in teams.items():
        if _strict_team_match(home, team):
            home_names.update(names)
        elif _strict_team_match(away, team):
            away_names.update(names)

    # At least a plausible starting XI for EACH side is necessary before
    # declaring a player absent. Otherwise a partial feed causes false VOID.
    if len(home_names) < 11 or len(away_names) < 11:
        return False
    return not any(similarity(wanted_player, name) >= 0.6
                   for name in home_names | away_names)

def settle_player_market(leg: Dict[str, Any], stats: Sequence[Dict[str, Any]], result: Optional[Dict[str, Any]], *, standalone_scorer: bool = False) -> Tuple[str, str]:
    category = category_of(leg)
    text = market_text(leg)
    line = as_float(anyv(unpack(leg), ["line"], 0), 0) or market_line(text, 1.0)

    if category in _PLAYER_CORNER_CATEGORIES:
        return "pending", "Spieler-Ecken nicht belegt"
    if category in {"corners", "team_corners", "match_corners", "team_cards", "match_cards", "team_shots", "match_sot"}:
        if not result:
            return "pending", "Match-Resultat/Stats fehlen"
        return _settle_result_stat_market(leg, result, category, line, text)

    if category in {"btts", "btts_ht", "over_goals", "half_goals_1st", "half_goals_2nd", "match_goals", "result", "double_chance"}:
        if not result:
            return "pending", "Match-Resultat fehlt"
        return settle_score_market(leg, result)

    if category == "ambiguous_booking":
        return "pending", "Player-Kartenmarkt nicht eindeutig definiert"
    match_options = {"consistent_participation": True} if standalone_scorer and category == "score" else {}
    row = find_player_stat(leg, stats, **match_options)
    if row is not None and category not in {"score_assist"} and not _has_observed_player_stat(row, category):
        # Mehrere Quellen fuer dieselbe Person/dasselbe Spiel: Zeile mit beobachtetem Wert bevorzugen.
        alt = find_player_stat(leg, [r for r in stats if _has_observed_player_stat(r, category)], **match_options)
        if alt is not None:
            row = alt
    if not row:
        # Standalone Goal Hunter tickets require affirmative native DNP
        # evidence, not absence from a possibly incomplete name-based roster.
        # No exact non-appearance receipt contract is currently implemented.
        if standalone_scorer:
            return "pending", "Spielereinsatz nicht bestätigt"
        from netrattler_reviewed_players import confirmed_absent
        if (confirmed_absent(leg, match_parts, row_date, _strict_team_match)
                or _match_covered_player_absent(leg, stats)):
            return "void", "void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)"
        return "pending", "Player-Stats fehlen"
    played = anyv(unpack(row), ["minutes", "minutes_played"], None)
    if standalone_scorer:
        measured_minutes = _observed_count(played)
        if measured_minutes is None or measured_minutes <= 0:
            return "pending", "Spielereinsatz nicht bestätigt"
    if played not in (None, "") and as_float(played, 0) <= 0:
        return "pending", "Spielereinsatz nicht bestätigt"
    if category == "score_assist":
        # One observed goal/assist suffices for WIN; a LOSS needs both stats.
        has_goals = _has_observed_player_stat(row, "score")
        has_assists = _has_observed_player_stat(row, "assist")
        values = player_stats_values(row)
        if not (has_goals or has_assists):
            return "pending", "Player-Stats für Tor/Assist fehlen"
        if (values["goals"] or 0) + (values["assists"] or 0) < max(1.0, line) and not (has_goals and has_assists):
            return "pending", "Tor/Assist-Statistik unvollständig"
        value = (values["goals"] or 0) + (values["assists"] or 0)
        line = max(1.0, line)
    elif not _has_observed_player_stat(row, category):
        return "pending", f"Player-Stat {category or text} nicht verfügbar"
    else:
        values = player_stats_values(row)
    if category == "score_assist":
        pass  # already evaluated with partial-stat safeguards above
    elif category == "score":
        value = values["goals"]
        line = max(1.0, line)
    elif category == "assist":
        value = values["assists"]
        line = max(1.0, line)
    elif category in values:
        value = values[category]
        line = max(1.0, line)
    else:
        return "pending", f"Player-Markt {category or text} nicht unterstützt"
    status = "win" if value >= line else "loss"
    return status, f"{player_name(row)} · {category} {value:g} · Linie {line:g}"


def _dedup_legs(legs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Identische Beine (Spieler/Markt/Linie/Spiel/Seite) nur einmal fuehren - sonst doppelte Legs in Auswertung/Quote."""
    seen = set()
    out: List[Dict[str, Any]] = []
    for leg in legs:
        key = (str(leg.get("player") or "").strip().lower(),
               str(leg.get("market") or leg.get("category") or leg.get("selection") or "").strip().lower(),
               str(leg.get("line") or ""), str(leg.get("side") or "").strip().lower(),
               str(leg.get("match") or "").strip().lower())
        if any(key[:3]) and key in seen:
            continue
        seen.add(key)
        out.append(leg)
    return out


def legs_of(tip: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _dedup_legs(_legs_of_raw(tip))


def _legs_of_raw(tip: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = unpack(tip)
    for key in ("legs", "builder_legs", "combo_legs", "selections", "legs_payload"):
        value = data.get(key)
        if isinstance(value, list):
            return [x if isinstance(x, dict) else {"selection": str(x)} for x in value]
        if isinstance(value, str) and value.strip().startswith("["):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [x if isinstance(x, dict) else {"selection": str(x)} for x in parsed]
            except json.JSONDecodeError:
                pass
    return []


def odds_of(row: Dict[str, Any]) -> Optional[float]:
    value = anyv(unpack(row), ["total_odds", "odds", "quote", "price", "decimal_odds"], None)
    odds = as_float(value, 0)
    return odds if odds > 1 else None


def stake_of(row: Dict[str, Any]) -> float:
    return max(0.01, as_float(anyv(unpack(row), ["stake", "units", "unit", "stake_units"], 1.0), 1.0))


_CORNER_PAIR_KEYS = (("home_corners", "corners_home", "HC", "homeCorners"),
                     ("away_corners", "corners_away", "AC", "awayCorners"))
_CORNER_CONFLICT_REASON = "Ecken-Quellen widersprechen sich"
_CORNER_INVALID_REASON = "Ecken-Messwerte ungültig"


def _strict_corner_pair(row):
    """An explicit pair from one retained result mapping; never turn an invalid value into zero."""
    values = [set(), set()]
    complete = False
    layers = [row]
    for _ in range(3):
        children = []
        for current in layers:
            if not isinstance(current, dict):
                continue
            counts = []
            for keyset, seen in zip(_CORNER_PAIR_KEYS, values):
                counts.append(False)
                for key in keyset:
                    if current.get(key) in (None, ""):
                        continue
                    n = _observed_count(current[key])
                    if n is None:
                        return None
                    seen.add(n)
                    counts[-1] = True
            complete = complete or all(counts)
            children.extend(current[k] for k in ("raw", "payload", "data", "tip_payload")
                            if isinstance(current.get(k), dict))
        layers = children
    return tuple(next(iter(v)) for v in values) if complete and all(len(v) == 1 for v in values) else None


def _corner_observation_key(row):
    """Exact same-provider event, league, ordered teams, native date and integral FT."""
    raw = row if isinstance(row, dict) else {}
    table = raw.get("_result_table")
    source = str(raw.get("source") or "").strip().casefold()
    if table == "netrattler_api_corner_history":
        # This compact table also contains namespace-offset ESPN fixture ids.
        # Keep the full stored id; never cross-match it to a provider id.
        source, event = table, raw.get("fixture_id")
        if raw.get("status") not in (None, "", "FT", "ft", "finished"):
            return None
    elif table == "match_results" and source:
        event = raw.get("event_id")
        if str(raw.get("status") or "").strip().casefold() not in {"ft", "finished"}:
            return None
    else:
        return None
    event = str(event or "").strip()
    if not re.fullmatch(r"[1-9][0-9]*", event):
        return None
    if table == "netrattler_api_corner_history" and int(event) < 9_000_000_000:
        source = "native-apif"
    elif table == "match_results":
        if source == "apifootball" and int(event) < 9_000_000_000:
            source = "native-apif"
        else:
            source = "match_results:" + source
    league_id = str(raw.get("league_id") or "").strip()
    league = str(raw.get("league") or "").strip().casefold()
    if league_id and not re.fullmatch(r"[1-9][0-9]*", league_id):
        return None
    competition = (league_id, league)
    if not any(competition):
        return None
    day = str(raw.get("match_date") or "").strip()
    try:
        valid_day = date.fromisoformat(day).isoformat()
    except ValueError:
        return None
    if day != valid_day:
        return None
    pair = tuple(str(raw.get(k) or "").strip().casefold() for k in ("home_team", "away_team"))
    if not all(pair) or pair[0] == pair[1]:
        return None
    def ft_side(keys):
        values = {_observed_count(raw[k]) for k in keys if raw.get(k) not in (None, "")}
        return next(iter(values)) if len(values) == 1 and None not in values else None
    ft = tuple(ft_side(keys) for keys in (("home_score", "home_goals", "FTHG"),
                                          ("away_score", "away_goals", "FTAG")))
    if None in ft:
        return None
    if score_row(row)[2:] != ft:
        return None
    return source, event, competition, day, pair, ft


def _corner_keys_same_anchor(left, right):
    if left is None or right is None or left[:2] != right[:2] or left[3:] != right[3:]:
        return False
    common = [(a, b) for a, b in zip(left[2], right[2]) if a and b]
    return bool(common) and all(a == b for a, b in common)


def _pending_corner_guard(tip, result, observations, corner_origins=None):
    """Only prospective standalone team/match Corner Sniper, after result fallback."""
    if (group_of(tip) != "corners" or _corner_result_scope(tip, category_of(tip)) is None
            or not isinstance(result, dict)):
        return None
    selected_pair = _strict_corner_pair(result)
    if selected_pair is None:
        # Refuse an invalid complete pair, but preserve ordinary missing-stats handling.
        return _CORNER_INVALID_REASON if _has_corners(result) else None
    raw = result.get("raw")
    if corner_origins is not None and isinstance(raw, dict):
        origin = corner_origins.get(id(raw))
        if origin is not None and origin[0] is raw:
            # Exact measurement source row tracked at copy time, not a name join.
            if _strict_corner_pair(origin[1]) == selected_pair:
                raw = origin[1]
    key = _corner_observation_key(raw) if isinstance(raw, dict) else None
    if key is None:
        return None  # no crosswalk or guessed result identity
    _, _, _, day, _, ft = key
    home, away, _ = match_parts(tip)
    selected_home, selected_away, _, _ = score_row(raw)
    if (day != row_date(tip) or not _strict_team_match(home, selected_home)
            or not _strict_team_match(away, selected_away)
            or _category_flags(unpack(tip).get("league"), home, away) !=
               _category_flags(unpack(raw).get("league"), selected_home, selected_away)
            or (result.get("home_score"), result.get("away_score")) != ft):
        return None
    measured = {}
    for row in _results_by_day(observations).get(day, ()):
        obs_key = _corner_observation_key(row)
        if not _corner_keys_same_anchor(key, obs_key):
            continue
        if _category_flags(unpack(row).get("league"), selected_home, selected_away) != _category_flags(unpack(raw).get("league"), selected_home, selected_away):
            continue
        pair = _strict_corner_pair(row)
        if pair is not None:
            measured.setdefault(obs_key, set()).add(pair)
    # Pairwise comparison retains exact shared competition identity while
    # refusing two distinct explicit league IDs (even with the same name).
    for left, pairs in measured.items():
        if len(pairs) > 1:
            return _CORNER_CONFLICT_REASON
        for right, other_pairs in measured.items():
            if _corner_keys_same_anchor(left, right) and len(pairs | other_pairs) > 1:
                return _CORNER_CONFLICT_REASON
    return None


def settle_tip(tip: Dict[str, Any], results: Sequence[Dict[str, Any]], player_stats: Sequence[Dict[str, Any]], *, scorer_observations=None, scorer_conflicts=None, corner_observations=None, corner_origins=None, protect_pending_corner=True) -> Dict[str, Any]:
    group = group_of(tip)
    tid = tip_id(tip)
    result = find_result(tip, results)
    leg_payload: List[Dict[str, Any]] = []
    from netrattler_learning_receipts import learning_leg_from_result
    learning_single_kind = None
    exact_pending_scorer = None
    learning_leg_evidence = []
    team_result_categories = {"corners", "team_corners", "match_corners", "team_cards", "match_cards", "team_shots", "match_sot"}
    score_result_categories = {"btts", "btts_ht", "over_goals", "half_goals_1st", "half_goals_2nd", "match_goals", "result", "double_chance"}

    if group in {"combo", "combo_multi", "builder"}:
        legs = legs_of(tip)
        if not legs:
            legs = [tip]
        wins = losses = pending = voids = 0
        for leg in legs:
            merged = dict(tip)
            merged.update(leg)
            leg_result = find_result(merged, results)
            if leg_result is None and result is not None:
                # Never reuse the first match's result for a different
                # Cross-Match leg, or a corner/card leg can be marked wrongly.
                base_home, base_away, _ = match_parts(tip)
                leg_home, leg_away, _ = match_parts(merged)
                if (row_date(merged) == row_date(tip) and base_home and base_away
                        and _strict_team_match(base_home, leg_home)
                        and _strict_team_match(base_away, leg_away)):
                    leg_result = result
            category = category_of(merged)
            learning_kind = None
            if category or group == "builder":
                status, reason = settle_player_market(merged, player_stats, leg_result)
                if category in team_result_categories:
                    learning_kind = "team_stat"
                elif category in score_result_categories:
                    learning_kind = "score"
            elif leg_result:
                status, reason = settle_score_market(merged, leg_result)
                learning_kind = "score"
            else:
                status, reason = "pending", "kein exaktes Result gefunden"
            wins += status == "win"
            losses += status == "loss"
            pending += status == "pending"
            voids += status == "void"
            raw_leg_result = unpack((leg_result or {}).get("raw") or {})
            leg_payload.append({"leg": leg, "status": status, "reason": reason,
                                "result_source": str((leg_result or {}).get("result_source") or raw_leg_result.get("_result_table") or raw_leg_result.get("source") or ""),
                                "result_fixture_id": str(raw_leg_result.get("fixture_id") or raw_leg_result.get("event_id") or "")})
            proof = learning_leg_from_result(leg, leg_result, status, learning_kind)
            if proof:
                learning_leg_evidence.append({"index": len(leg_payload)-1, "receipt": proof})
        # void-Beine (Spieler ohne Einsatz) zaehlen nicht; nur voids -> void statt faelschlich "win"
        status = "loss" if losses else "pending" if pending else "void" if not wins else "win"
        reason = f"{wins}/{len(legs)} Legs gewonnen · {losses} verloren · {pending} offen" + (f" · {voids} void" if voids else "")
    else:
        category = category_of(tip)
        if category and group in {"props", "corners", "scorer"}:
            if group == "scorer":
                status, reason = settle_player_market(tip, player_stats, result, standalone_scorer=True)
                from netrattler_scorer_result_receipt import exact_scorer_candidate, exact_pending_grade
                data = unpack(tip)
                candidate = exact_scorer_candidate(data, result, results)
                available = list(scorer_conflicts or scorer_observations or ())
                collect_scorer_observations(player_stats, _scorer_conflict_keys([tip]), available)
                if (category == "score" and scorer_measurements_conflict(data, available)
                        or candidate and scorer_observation_conflicts(data, candidate[1], available)):
                    status, reason = "pending", "Scorer-Quellen widersprechen sich"
                elif status == "pending" and reason == "Spielereinsatz nicht bestätigt":
                    exact_pending_scorer = exact_pending_grade(data, result, results, scorer_observations)
                    if exact_pending_scorer:
                        status, proof = exact_pending_scorer
                        reason = f"{proof['player_name']} · score {proof['goals']} · Linie 1"
            else:
                corner_reason = (_pending_corner_guard(tip, result, results if corner_observations is None else corner_observations, corner_origins)
                                 if protect_pending_corner else None)
                if corner_reason:
                    status, reason, result = "pending", corner_reason, None
                else:
                    status, reason = settle_player_market(tip, player_stats, result)
            if category in team_result_categories:
                learning_single_kind = "team_stat"
            elif category in score_result_categories:
                learning_single_kind = "score"
        elif result:
            status, reason = settle_score_market(tip, result)
            learning_single_kind = "score"
        else:
            status, reason = "pending", "kein exaktes Result gefunden"

    data = unpack(tip)
    odds = odds_of(tip)
    # Same-game builders with only individual-leg prices are informational.
    # Zero provided stake MUST NOT be replaced with an invented 0.01-unit bet.
    unpriced_builder = group == "builder" and bool(data.get("estimated_odds")) and (not odds or str(data.get("source") or "")=="calculated_builder_leg_product")
    # A calculated Combo remains sportingly settleable, but without a real
    # bookmaker combined ticket its profit and ROI MUST remain unpriced.
    calculated_combo = (group in {"combo", "combo_multi"}
                        and str(data.get("source") or "").strip()
                            == "calculated_combo_leg_product")
    unpriced_ticket = unpriced_builder or calculated_combo
    stake = 0.0 if unpriced_ticket else stake_of(tip)
    if odds and odds > 1.0 and status in {"win", "loss"} and not plausible_ticket_odds(group, odds):
        # Impossible single odds (e.g. American odds read as decimal): never count in ROI.
        status, reason = "void", f"unplausible odds {odds}"
    # Missing result feeds/player statistics are DATA GAPS, not bookmaker
    # cancellations. Keep them PENDING indefinitely for later source backfill.
    # Only evidenced sporting/official voids may close a published ticket.
    # Removing a void leg can change a bookmaker's combined ticket price.
    # Keep the sporting result, but never report payout at the original odds
    # without a bookmaker-confirmed recalculation for the surviving legs.
    ticket_reprice_unverified = (
        group in {"builder", "combo", "combo_multi"} and status == "win" and any(
            item["status"] == "void" for item in leg_payload
        )
    )
    if ticket_reprice_unverified:
        reason += " · Buchmacher-Neuberechnung nicht belegt"
    if unpriced_ticket or ticket_reprice_unverified:
        profit = None
    elif status == "win":
        profit = (odds - 1.0) * stake if odds else 0.0
    elif status == "loss":
        profit = -stake
    elif status == "void":
        profit = 0.0
    else:
        profit = None

    result_home = result.get("home_score") if isinstance(result, dict) else None
    result_away = result.get("away_score") if isinstance(result, dict) else None
    ht_home = result.get("home_score_ht") if isinstance(result, dict) else None
    ht_away = result.get("away_score_ht") if isinstance(result, dict) else None
    raw_result = (result.get("raw") if isinstance(result, dict) else None) or {}
    result_source = str((result or {}).get("result_source") or unpack(raw_result).get("_result_table") or unpack(raw_result).get("source") or "")
    raw_evidence = {"result_source": result_source, "strict_match": True,
                    "result_fixture_id": str(unpack(raw_result).get("fixture_id") or unpack(raw_result).get("event_id") or "")}
    if group=="scorer":
        from netrattler_scorer_result_receipt import capture, capture_independent, RECEIPT
        native_scorer=(exact_pending_scorer[1] if exact_pending_scorer and status==exact_pending_scorer[0]
                       else capture(data,result,status) or capture_independent(data,result,results,status))
        if native_scorer:
            raw_evidence[RECEIPT]=native_scorer
    from netrattler_scorer_result_receipt import without_transient
    proof = learning_leg_from_result(data, result, status, learning_single_kind)
    if proof:
        raw_evidence["learning_result_leg"] = proof
    if learning_leg_evidence:
        raw_evidence["learning_result_legs"] = learning_leg_evidence

    return {
        "settlement_id": stable_settlement_id(tip),
        "tip_id": tid,
        "source_table": tip.get("_table", ""),
        "market_group": group,
        "builder_style": str(data.get("style") or data.get("builder_style") or "")[:80],
        "leg_count": len(legs_of(tip)) if group in {"combo", "combo_multi", "builder"} else 1,
        "status": status,
        "result_label": "✅ WIN" if status == "win" else "❌ LOST" if status == "loss" else "↩️ VOID" if status == "void" else "⏳ PENDING",
        "reason": reason,
        "odds": odds,
        "stake": round(stake, 4),
        "profit": round(profit, 4) if profit is not None else None,
        "profit_units": round(profit, 4) if profit is not None else None,
        "tip_date": row_date(tip),
        "match_date": row_date(tip),
        "tip_payload": tip,
        "legs_payload": leg_payload,
        "match_result": without_transient(result) if isinstance(result, dict) else {},
        "result_home": result_home,
        "result_away": result_away,
        "ht_home": ht_home,
        "ht_away": ht_away,
        "group_key": str(data.get("group_key") or group),
        "telegram_chat_id": anyv(data, ["telegram_chat_id", "chat_id", "tg_chat_id", "channel_id"], None),
        "telegram_msg_id": anyv(data, ["telegram_msg_id", "telegram_message_id", "message_id", "tg_message_id"], None),
        "raw": raw_evidence,
        "settled_at": NOW.isoformat() if status in {"win", "loss", "void"} else None,
    }



def preserve_telegram_edit_receipts(rows: Sequence[Dict[str, Any]],
                                    existing: Sequence[Dict[str, Any]]) -> int:
    """Keep original-message edit receipts across repeat settlement upserts.

    Only reuse a receipt for the same closed tip and the same Telegram message.
    New or changed results/messages must remain eligible for their own edit.
    """
    previous = {str(item.get("settlement_id")): item for item in existing
                if item.get("settlement_id")}
    preserved = 0
    keys = ("telegram_edit_ok", "telegram_edit_attempts",
            "telegram_evidence_deferrals", "telegram_edit_error", "telegram_edited_at",
            "telegram_edit_surface", "telegram_image_result_verified")
    for row in rows:
        old = previous.get(str(row.get("settlement_id") or ""))
        if not old:
            continue
        if not _original_update_allowed(row) and not _same_historical_scorer_transport(row, old):
            continue
        if old.get("status") != row.get("status") or old.get("tip_id") != row.get("tip_id"):
            continue
        if not (row.get("telegram_msg_id") and row.get("telegram_chat_id")
                and str(row["telegram_msg_id"]) == str(old.get("telegram_msg_id"))
                and str(row["telegram_chat_id"]) == str(old.get("telegram_chat_id"))):
            continue
        # A receipt confirms one specific visible result, not every future update.
        if any(row.get(key) != old.get(key) for key in ("legs_payload", "reason", "profit", "result_home", "result_away")):
            continue
        old_raw = old.get("raw")
        if not isinstance(old_raw, dict):
            continue
        raw = dict(row.get("raw") or {})
        for key in keys:
            if key in old_raw:
                raw[key] = old_raw[key]
        row["raw"] = raw
        preserved += 1
    return preserved


def existing_settlements() -> List[Dict[str, Any]]:
    rows = sb_get_keyset("netrattler_settlements", "settlement_id", {"select": "*"}, max_rows=20000)
    if rows is None:
        log("Settlement-Historie unvollstaendig geladen (Seitenfehler) -> Abbruch statt Fehlbewertung", "ERROR")
        raise SystemExit(3)
    # Previous order semantics: newest settled first (NULLs last), deterministic tie-break.
    rows.sort(key=lambda r: str(r.get("settlement_id") or ""))
    rows.sort(key=lambda r: str(r.get("settled_at") or ""), reverse=True)
    rows.sort(key=lambda r: r.get("settled_at") is None)
    log(f"Settlement-Historie geladen: {len(rows)} (keyset)")
    return rows

def existing_status_map(rows: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    output: Dict[str, str] = {}
    for row in rows:
        tid = str(row.get("tip_id") or "")
        if tid and tid not in output:
            output[tid] = normalized_status(row.get("status"))
    return output


def _confirmed_all_void(settlement: Dict[str, Any]) -> bool:
    """Only publish VOID backed by a non-appearance result on every leg."""
    if normalized_status(settlement.get("status")) != "void":
        return False
    legs = settlement.get("legs_payload") or []
    return bool(isinstance(legs, list) and legs and all(
        isinstance(item, dict) and normalized_status(item.get("status")) == "void"
        and str(item.get("reason") or "").startswith("void: Spieler ohne Einsatz")
        for item in legs))


def _data_gap_notice(settlement: Dict[str, Any]) -> bool:
    """Administrative missing-data closure, never a bookmaker VOID verdict."""
    return normalized_status(settlement.get("status")) == "void" and str(
        settlement.get("reason") or "").startswith(("void: kein Ergebnis nach", "void: nicht bewertbar nach"))


def _legacy_scorer_absence_label(settlement: Dict[str, Any]) -> bool:
    """Identify a historical label for transport preservation only, never proof."""
    return (normalized_status(settlement.get("status")) == "void"
            and settlement.get("market_group") == "scorer"
            and not settlement.get("legs_payload")
            and str(settlement.get("reason") or "").startswith(
                "void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)"))


def _same_historical_scorer_transport(row: Dict[str, Any], old: Dict[str, Any]) -> bool:
    if not (_legacy_scorer_absence_label(row) and _legacy_scorer_absence_label(old)):
        return False
    if row.get("source_table") != "tips" or old.get("source_table") != "tips":
        return False
    current_tip, old_tip = row.get("tip_payload"), old.get("tip_payload")
    if not isinstance(current_tip, dict) or not isinstance(old_tip, dict):
        return False
    source_id = current_tip.get("id")
    old_id = old_tip.get("id")
    if (type(source_id) not in (int, str) or type(old_id) not in (int, str)
            or not re.fullmatch(r"[1-9][0-9]*", str(source_id))
            or str(source_id) != str(old_id)):
        return False
    if any(row.get(k) != old.get(k) for k in ("tip_date", "match_date", "ht_home", "ht_away", "reason_code", "result_label")):
        return False
    current_raw, old_raw = row.get("raw"), old.get("raw")
    if not isinstance(current_raw, dict) or not isinstance(old_raw, dict):
        return False
    return all(current_raw.get(k) == old_raw.get(k) for k in ("result_source", "result_fixture_id"))


def _confirmed_scorer_no_appearance(settlement: Dict[str, Any]) -> bool:
    """No standalone scorer DNP receipt contract exists yet.

    A historical reason string is not affirmative native participation proof.
    Leave existing terminal status untouched, but never authorize a source
    update or an original-image edit from that string alone.
    """
    return False

def _original_update_allowed(settlement: Dict[str, Any]) -> bool:
    return (normalized_status(settlement.get("status")) in {"win", "loss"}
            or _confirmed_all_void(settlement)
            or _confirmed_scorer_no_appearance(settlement))


def _odds_guard_void(settlement: Dict[str, Any]) -> bool:
    """Spiel bewertbar, aber die gespeicherte Quote ist unmoeglich (z.B. 239.0 auf 1X2)."""
    return normalized_status(settlement.get("status")) == "void" and str(
        settlement.get("reason") or "").startswith("unplausible odds ")


def _writes_to_source(settlement: Dict[str, Any]) -> bool:
    """Write results only with sporting proof; never convert data gaps to VOID."""
    return (settlement.get("status") in {"win", "loss"}
            or _odds_guard_void(settlement)
            or _confirmed_all_void(settlement)
            or _confirmed_scorer_no_appearance(settlement))


def source_tips_behind(settled: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Settlement is already win/loss but the source row is still pending.

    edit_updates only fires on a status change, so a source row whose earlier write
    failed (or never happened) stayed pending forever. Only current sporting
    evidence from this run is written; no Telegram message is sent or edited."""
    return [row for row in settled or ()
            if row.get("status") in {"win", "loss"}
            and normalized_status((row.get("tip_payload") or {}).get("status")) == "pending"]


def update_source_tip(settlement: Dict[str, Any]) -> None:
    if not UPDATE_SOURCE_TIPS or not _writes_to_source(settlement):
        return
    payload = settlement.get("tip_payload") or {}
    table = settlement.get("source_table") or payload.get("_table") or ""
    column, value = source_key(payload)
    if not table or not column:
        return

    status = settlement["status"]
    if table == "tips":
        patch = {
            "status": status,
            "result": status,
            "result_home": settlement.get("result_home"),
            "result_away": settlement.get("result_away"),
            "result_ht_home": settlement.get("ht_home"),
            "result_ht_away": settlement.get("ht_away"),
            "profit_units": settlement.get("profit_units"),
            "settled_at": NOW.isoformat(),
        }
        if sb_patch(table, column, value, patch):
            return
        log(f"Konnte vollständiges tips-Settlement nicht schreiben: {value}", "WARN")
        return

    if table == "netrattler_builder_picks":
        patch = {
            "status": status,
            "result": status,
            "profit": settlement.get("profit"),
            "profit_units": settlement.get("profit_units"),
            "settled_at": NOW.isoformat(),
        }
        if sb_patch(table, column, value, patch):
            return
        log(f"Konnte Builder-Settlement nicht schreiben: {value}", "WARN")

def dedup_history(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # One historical bet per tip_id. Newest settlement wins.
    best: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        tid = str(row.get("tip_id") or row.get("settlement_id") or "")
        if not tid:
            continue
        current = best.get(tid)
        current_ts = str(current.get("settled_at") or "") if current else ""
        row_ts = str(row.get("settled_at") or "")
        if current is None or row_ts >= current_ts:
            best[tid] = row
    from netrattler_scorer_identity import dedupe_history as dedupe_scorers
    return _dedup_builder_legsets(dedupe_scorers(list(best.values())))


def _builder_legset_key(row: Dict[str, Any]) -> Optional[tuple]:
    """Gleicher Tag + identische Leg-Menge (Spieler/Markt/Linie/Spiel) = dieselbe Wette, auch bei anderer builder_id."""
    if row.get("market_group") != "builder" and row.get("source_table") != "netrattler_builder_picks":
        return None
    legs = legs_of(row.get("tip_payload") or {})
    if not legs:
        return None
    sig = frozenset(
        (str(l.get("player") or "").strip().lower(), str(l.get("market") or l.get("category") or "").strip().lower(),
         str(l.get("line") or ""), str(l.get("match") or "").strip().lower())
        for l in legs
    )
    return (str(row.get("tip_date") or "")[:10], sig)


def _dedup_builder_legsets(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[tuple, Dict[str, Any]] = {}
    out: List[Dict[str, Any]] = []
    for row in rows:
        key = _builder_legset_key(row)
        if key is None:
            out.append(row)
            continue
        cur = seen.get(key)
        if cur is None:
            seen[key] = row
            out.append(row)
            continue
        # Ergebnisse bevorzugen: abgeschlossene Zeile ersetzt eine offene; sonst die erste behalten.
        if normalized_status(cur.get("status")) not in {"win", "loss"} and normalized_status(row.get("status")) in {"win", "loss"}:
            out[out.index(cur)] = row
            seen[key] = row
    return out


def period_start(period: str) -> str:
    if period == "today":
        return TODAY_S
    if period == "week":
        return (TODAY - timedelta(days=6)).isoformat()
    if period == "month":
        # rollierend 30 Tage: Kalendermonat war am Monatsersten kleiner als die 7-Tage-Basis (ROI inkonsistent)
        return (TODAY - timedelta(days=29)).isoformat()
    if period == "year":
        return TODAY.replace(month=1, day=1).isoformat()
    return "1900-01-01"


def synthetic_builder_quote(row: Dict[str, Any]) -> bool:
    """True, wenn die Builder-"Gesamtquote" nur das Produkt von Einzelquoten ist, das so nie
    spielbar war: mehrere Beine desselben Spiels (korreliert) oder Beine verschiedener Buchmacher.
    Eine abweichende (also beobachtete) Gesamtquote bleibt gueltig. Nur Lese-Filter fuer ROI."""
    if row.get("market_group") != "builder":
        return False
    data = unpack(row.get("tip_payload") or {})
    legs = [x for x in legs_of(data) if isinstance(x, dict)]
    if len(legs) < 2:
        legs = [lp.get("leg") or {} for lp in unique_leg_payloads(row.get("legs_payload"))]
    if len(legs) < 2:
        return False
    product = 1.0
    for leg in legs:
        price = as_float(leg.get("odds"), 0.0)
        if price <= 1:
            return False
        product *= price
    quote = as_float(row.get("odds"), 0.0) or as_float(data.get("total_odds"), 0.0)
    if quote <= 1 or abs(quote - product) / product > 0.02:
        return False
    matches = [norm(leg.get("match") or "") for leg in legs]
    same_game = len({m for m in matches if m}) < sum(1 for m in matches if m)
    books = {str(leg.get("source") or "").strip().lower() for leg in legs} - {""}
    return same_game or len(books) > 1


def summary(rows: Sequence[Dict[str, Any]], group: str, period: str, style: str = "", leg_count: int = 0) -> Dict[str, Any]:
    start = period_start(period)
    selected = []
    for row in dedup_history(rows):
        if group and _row_group(row) != group:
            continue
        if row.get("source_table") == "netrattler_builder_picks":
            if not confirmed_builder_delivery(row.get("tip_payload") or {}):
                continue
        if style and str(row.get("builder_style") or "") != style:
            continue
        if leg_count and as_int(row.get("leg_count")) != leg_count:
            continue
        status = normalized_status(row.get("status"))
        if status not in {"win", "loss"}:
            continue
        if str(row.get("tip_date") or "")[:10] < start:
            continue
        item = dict(row)
        item["status"] = status
        selected.append(item)
    bets = len(selected)
    wins = sum(x["status"] == "win" for x in selected)
    losses = bets - wins
    # Count all graded selections, but calculate financial ROI only for
    # tips with an observed combined quote and a real positive stake.
    financial = [x for x in selected if as_float(x.get("odds"), 0.0) > 1
                 and plausible_ticket_odds(str(x.get("market_group") or group), x.get("odds"))
                 and as_float(x.get("stake"), 0.0) > 0 and x.get("profit") is not None
                 and not synthetic_builder_quote(x)]
    stake = sum(as_float(x.get("stake"), 0.0) for x in financial)
    profit = sum(as_float(x.get("profit"), 0.0) for x in financial)
    roi = 100.0 * profit / stake if stake > 0 else 0.0
    return {
        "bets": bets,
        "priced": len(financial),
        "wins": wins,
        "losses": losses,
        "stake": round(stake, 2),
        "profit": round(profit, 2),
        "roi": round(roi, 1),
        "winrate": round(100.0 * wins / bets, 1) if bets else 0.0,
    }


def save_group_stats(history: Sequence[Dict[str, Any]]) -> None:
    rows = []
    for group in GROUP_ORDER:
        for period in ("today", "week", "month", "year", "alltime"):
            stats = summary(history, group, period)
            rows.append({
                "stat_id": hsh("group", period, group),
                "period": period,
                "market_group": group,
                **stats,
                "updated_at": NOW.isoformat(),
            })
    log(f"Gruppenstats gespeichert: {sb_upsert('netrattler_group_stats', rows, 'stat_id')}")


def save_dimension_stats(history: Sequence[Dict[str, Any]]) -> None:
    rows: List[Dict[str, Any]] = []
    closed = [x for x in dedup_history(history) if normalized_status(x.get("status")) in {"win", "loss"}]
    styles = sorted({str(x.get("builder_style") or "") for x in closed if x.get("builder_style")})
    leg_counts = sorted({as_int(x.get("leg_count")) for x in closed if as_int(x.get("leg_count")) >= 2})
    for period in ("month", "year", "alltime"):
        for style in styles:
            stats = summary(closed, "builder", period, style=style)
            rows.append({
                "stat_id": hsh("builder_style", period, style),
                "period": period,
                "dimension_type": "builder_style",
                "dimension_value": style,
                **stats,
                "updated_at": NOW.isoformat(),
            })
        for count in leg_counts:
            stats = summary(closed, "", period, leg_count=count)
            rows.append({
                "stat_id": hsh("leg_count", period, count),
                "period": period,
                "dimension_type": "leg_count",
                "dimension_value": str(count),
                **stats,
                "updated_at": NOW.isoformat(),
            })
    if rows:
        log(f"Dimensionstats gespeichert: {sb_upsert('netrattler_performance_stats', rows, 'stat_id')}")


def match_label(settlement: Dict[str, Any]) -> str:
    payload = settlement.get("tip_payload") or {}
    home, away, match = match_parts(payload)
    if not match and not (home and away):
        for leg in legs_of(payload):
            home, away, match = match_parts(leg)
            if match or (home and away):
                break
    return match or f"{home} vs {away}".strip(" vs") or "Unbekanntes Spiel"


def report_market_text(payload: Dict[str, Any]) -> str:
    text = market_text(payload)
    if text != "Market nicht erkannt":
        return text
    parts = []
    for leg in legs_of(payload):
        label = str(leg.get("player") or "").strip()
        cat = str(leg.get("category") or "").strip()
        line = leg.get("line")
        piece = " ".join(x for x in (label, cat, f"O{line}" if line not in (None, "") else "") if x)
        if piece:
            parts.append(piece)
    return " + ".join(parts) or text


def unique_leg_payloads(legs_payload: Any) -> List[Dict[str, Any]]:
    """Builder-Auswertung: ein identisches Bein (Spieler/Markt/Linie/Spiel) nur einmal zeigen und zaehlen.
    Aeltere Settlements enthalten dasselbe Bein teils doppelt (frueherer Merge-Fehler)."""
    out, seen = [], set()
    for lp in legs_payload or []:
        if not isinstance(lp, dict):
            continue
        leg = lp.get("leg") or {}
        key = (str(leg.get("player") or "").strip().lower(),
               str(leg.get("market") or leg.get("category") or "").strip().lower(),
               str(leg.get("line") if leg.get("line") is not None else ""),
               str(leg.get("match") or "").strip().lower())
        if key in seen and any(key[:3]):
            continue
        seen.add(key)
        out.append(lp)
    return out


def format_settlement(settlement: Dict[str, Any]) -> str:
    payload = settlement.get("tip_payload") or {}
    profit = settlement.get("profit")
    # Ohne echte Quote nie "Profit: n/a" (alle Gruppen, nicht nur Builder): zaehlt nur in W/L, nicht im ROI.
    profit_line = (
        f"Profit: {as_float(profit):+.2f}U" if profit is not None
        else "<i>Nicht im ROI (keine echte Gesamtquote)</i>"
    )
    if synthetic_builder_quote(settlement):
        profit_line = "<i>Nicht im ROI (keine echte Gesamtquote)</i>"
    legs_payload = unique_leg_payloads(settlement.get("legs_payload"))
    if settlement.get("market_group") == "builder" and legs_payload:
        icon = {"win": "✅", "loss": "❌", "void": "➖", "pending": "⏳"}
        rows = []
        for lp in legs_payload:
            leg = lp.get("leg") or {}
            name = str(leg.get("market") or leg.get("player") or "").strip()
            pl = str(leg.get("player") or "").strip()
            if pl and pl.lower() not in name.lower():
                name = f"{pl} {name}"
            detail = str(lp.get("reason") or "")
            actual = detail.split(" · ")[1] if lp.get("status") in ("win", "loss") and detail.count(" · ") >= 2 else ""
            rows.append(f"{icon.get(lp.get('status'), '⏳')} {name}" + (f" → {actual}" if actual else ""))
        return (
            f"{settlement['result_label']} <b>BUILDER RESULT</b> · {match_label(settlement)}\n"
            + "\n".join(rows) + "\n"
            f"{settlement.get('reason', '')}\n"
            f"{profit_line}"
        )
    return (
        f"{settlement['result_label']} <b>{settlement['market_group'].upper()}</b>\n"
        f"{match_label(settlement)}\n"
        f"{report_market_text(payload)}\n"
        f"{settlement.get('reason', '')}\n"
        f"{profit_line}"
    )


MIN_ROI_BASE = 10


def roi_text(stats: Dict[str, Any]) -> str:
    """ROI nur mit ausgewiesener Basis; zu kleine Basis (echte Quote) wird nicht als ROI verkauft."""
    priced = stats.get("priced", stats["bets"])
    if priced < MIN_ROI_BASE:
        return f"ROI n/a (nur {priced} Tipps mit echter Quote)"
    icon = "🟢" if stats["profit"] >= 0 else "🔴"
    suffix = "" if priced == stats["bets"] else f" (Basis {priced}/{stats['bets']} mit echter Quote)"
    return f"ROI <b>{stats['roi']:+.1f}%</b> · {stats['profit']:+.2f}U {icon}{suffix}"


def performance_lines(history: Sequence[Dict[str, Any]], group: str) -> List[str]:
    labels = [("Heute", "today"), ("7 Tage", "week"), ("30 Tage", "month"), ("Jahr", "year"), ("All Time", "alltime")]
    lines = []
    for label, period in labels:
        stats = summary(history, group, period)
        if stats["bets"]:
            lines.append(f"{label}: <b>{stats['wins']}-{stats['losses']}</b> / {stats['bets']} · {roi_text(stats)}")
    return lines


def learned_chat(group: str, rows: Sequence[Dict[str, Any]]) -> str:
    """Gruppen-Chat: Secret, sonst der Chat, in den die Tipps der Gruppe real gesendet wurden."""
    configured = GROUPS.get(group) or ""
    if configured and configured != TG_DEFAULT:
        return configured
    cnt = Counter(str(r.get("telegram_chat_id")) for r in rows
                  if r.get("market_group") == group and r.get("telegram_chat_id")
                  and str(r.get("telegram_chat_id")) != str(TG_DEFAULT))
    return cnt.most_common(1)[0][0] if cnt else (configured or GROUPS.get("default") or "")


BUILDER_RESULT_PROBE = "builder_result_sent"
# 1 = Builder-Ergebnis zusaetzlich/ausschliesslich im Original-Tipp editieren (alt); Standard: getrennte Auswertung.
BUILDER_RESULT_IN_TIP = os.getenv("SETTLEMENT_BUILDER_IN_TIP", "1") == "1"


def _sent_builder_results() -> set:
    """Bereits als eigene Auswertung gesendete Builder (tip_id), dauerhaft in netrattler_card_diag."""
    rows = sb_get_paged("netrattler_card_diag", {"select": "info", "info->>probe": f"eq.{BUILDER_RESULT_PROBE}"},
                        max_rows=5000, quiet=True) or []
    out = set()
    for row in rows:
        for tid in ((row.get("info") or {}).get("tip_ids") or []):
            out.add(str(tid))
    return out


def _remember_builder_results(tip_ids: Sequence[str]) -> None:
    if not tip_ids:
        return
    try:
        requests.post(f"{SUPABASE_URL}/rest/v1/netrattler_card_diag", headers=headers("return=minimal"), timeout=20,
                      data=json.dumps({"info": {"probe": BUILDER_RESULT_PROBE, "tip_ids": list(tip_ids)}}))
    except Exception as exc:
        log(f"Builder-Result-Marker nicht gespeichert: {type(exc).__name__}", "WARN")


def telegram_send(chat_id: str, text: str) -> bool:
    # Settlement must update the original user-facing message, never create
    # a second Telegram result notification while original-only mode is on.
    if os.getenv("SETTLEMENT_TG_ORIGINAL_EDIT_ONLY", "1") == "1":
        return False
    if not TG_TOKEN or not chat_id:
        return False
    for attempt in range(3):
        try:
            r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", timeout=20,
                              json={"chat_id": chat_id, "text": text[:3900], "parse_mode": "HTML",
                                    "disable_web_page_preview": True})
            if r.ok:
                return True
            if r.status_code == 429 and attempt < 2:
                try:
                    wait = int(((r.json() or {}).get("parameters") or {}).get("retry_after") or 3)
                except Exception:
                    wait = 3
                time.sleep(min(65, max(1, wait + 1)))
                continue
            log(f"Telegram sendMessage {r.status_code}: {str(r.text)[:120]}", "WARN")
            return False
        except Exception as exc:
            log(f"Telegram sendMessage Fehler: {type(exc).__name__}", "WARN")
            return False
    return False


_REPEATED_LINE_RE = re.compile(r"\b((?:over|under)\s+\d+(?:\.\d+)?)(?:\s+\1\b)+", re.I)


def builder_result_leg_name(leg: Dict[str, Any]) -> str:
    """Leg name for builder evaluations: same label as the builder card (category + N+ line),
    raw provider text only as fallback with doubled line suffixes collapsed ("Over 0.5 Over 0.5")."""
    pl = str(leg.get("player") or "").strip()
    pl = re.sub(r"\s+player's$", "", pl, flags=re.I).strip()
    label = ""
    try:
        from types import SimpleNamespace
        from netrattler_builder_cards import builder_leg_label
        if str(leg.get("category") or "").strip():
            label = builder_leg_label(SimpleNamespace(category=leg.get("category"), line=leg.get("line"),
                                                      market=leg.get("market")))
    except Exception:
        label = ""
    if (not label or "Linie prüfen" in label or label == str(leg.get("category") or "")
            or label == str(leg.get("market") or "")):
        label = str(leg.get("market") or "").strip()
        if " | " in label:
            parts = [p.strip() for p in label.split(" | ") if p.strip()]
            kept: List[str] = []
            for part in parts:
                if not any(part.lower() in k.lower() for k in kept):
                    kept.append(part)
            label = " · ".join(kept)
        label = _REPEATED_LINE_RE.sub(r"\1", label)
    if pl and pl.lower() not in label.lower():
        label = f"{pl} {label}".strip()
    return label or pl


def format_builder_result(row: Dict[str, Any]) -> str:
    """Eigene Auswertung eines Builders: Ergebnis je Bein, keine ROI-/Profitzeilen (Builder haben keine echte Gesamtquote)."""
    import html
    status = normalized_status(row.get("status"))
    icon = {"win": "✅", "loss": "❌"}.get(status, "➖")
    payload = row.get("tip_payload") or {}
    data = unpack(payload)
    try:
        from netrattler_builder_styles import public_style
        style = public_style(data.get("style") or "")
    except Exception:
        style = ""
    legs = unique_leg_payloads(row.get("legs_payload"))
    leg_icon = {"win": "✅", "loss": "❌", "void": "➖", "pending": "⏳"}
    won = sum(1 for lp in legs if lp.get("status") == "win")
    counted = sum(1 for lp in legs if lp.get("status") in ("win", "loss"))
    head = f"{icon} <b>{html.escape(match_label(row))}</b>" + (f" · {html.escape(style)}" if style else "")
    lines = [head]
    for lp in legs:
        leg = lp.get("leg") or {}
        name = builder_result_leg_name(leg)
        detail = str(lp.get("reason") or "")
        actual = detail.split(" · ")[1] if lp.get("status") in ("win", "loss") and detail.count(" · ") >= 2 else ""
        lines.append(f"  {leg_icon.get(lp.get('status'), '⏳')} {html.escape(name)}" + (f" → {html.escape(actual)}" if actual else ""))
    if counted:
        lines.append(f"  <i>{won}/{counted} Beine getroffen</i>")
    return "\n".join(lines)


def _builder_diag(info: Dict[str, Any]) -> None:
    try:
        requests.post(f"{SUPABASE_URL}/rest/v1/netrattler_card_diag", headers=headers("return=minimal"), timeout=20,
                      data=json.dumps({"info": {"probe": "builder_result_run", **info}}))
    except Exception:
        pass


def send_builder_results(existing: Sequence[Dict[str, Any]], settled: Sequence[Dict[str, Any]]) -> int:
    """Getrennte Auswertung fuer Builder in der Builder-Gruppe, genau einmal je Builder (Marker in netrattler_card_diag)."""
    days = max(1, int(os.getenv("SETTLEMENT_BUILDER_RESULT_DAYS", "3")))
    cutoff = (TODAY - timedelta(days=days)).isoformat()
    limit = max(0, int(os.getenv("SETTLEMENT_BUILDER_RESULT_MAX", "80")))
    by_id: Dict[str, Dict[str, Any]] = {}
    for row in list(existing) + list(settled):  # spaetere Zeilen (frisch ausgewertet) ersetzen aeltere
        by_id[str(row.get("tip_id") or "")] = row
    try:
        sent = _sent_builder_results()
    except Exception as exc:
        log(f"Builder-Result-Marker nicht lesbar ({type(exc).__name__}); keine Auswertung gesendet", "WARN")
        _builder_diag({"error": f"marker_read:{type(exc).__name__}"})
        return 0
    todo = []
    for tid, row in by_id.items():
        if not tid or tid in sent or row.get("market_group") != "builder":
            continue
        if normalized_status(row.get("status")) not in {"win", "loss"}:
            continue
        if str(row.get("tip_date") or "")[:10] < cutoff:
            continue
        if not confirmed_builder_delivery(row.get("tip_payload") or row):
            continue
        todo.append(row)
    todo.sort(key=lambda r: (str(r.get("tip_date") or ""), match_label(r)))
    _stats = Counter()
    for _tid, _row in by_id.items():
        if _row.get("market_group") == "builder":
            _stats["builder_rows"] += 1
            _stats[f"status_{normalized_status(_row.get('status'))}"] += 1
            _stats["delivered"] += 1 if confirmed_builder_delivery(_row.get("tip_payload") or _row) else 0
    todo = todo[:limit]
    chat = learned_chat("builder", list(existing) + list(settled)) if todo else ""
    _builder_diag({"todo": len(todo), "already_sent": len(sent), "has_chat": bool(chat), "has_token": bool(TG_TOKEN), **dict(_stats)})
    if not todo:
        return 0
    if not chat:
        log("Builder-Auswertung: kein Telegram-Chat gefunden", "WARN")
        return 0
    header = "✅❌ <b>RESULT SETTLEMENT · BUILDER</b>"
    messages, block, size = [], [], len(header)
    for row in todo:
        text = format_builder_result(row)
        if block and size + len(text) + 2 > 3500:
            messages.append((block, header + "\n\n" + "\n\n".join(x[1] for x in block)))
            block, size = [], len(header)
        block.append((row, text))
        size += len(text) + 2
    if block:
        messages.append((block, header + "\n\n" + "\n\n".join(x[1] for x in block)))
    sent_ids = []
    for blk, text in messages:
        if telegram_send(chat, text):
            sent_ids += [str(x[0].get("tip_id")) for x in blk]
            time.sleep(1.2)
    _remember_builder_results(sent_ids)
    log(f"Builder-Auswertung gesendet: {len(sent_ids)}/{len(todo)} Builder in {len(messages)} Nachricht(en)")
    return len(sent_ids)


def send_group_reports(newly_closed, current, history):
    """Builder bekommen eine getrennte Auswertung; alle anderen Tipps werden im Original-Tipp bzw. in der Karte aktualisiert."""
    try:
        if not BUILDER_RESULT_IN_TIP:
            send_builder_results(EXISTING_FOR_REPORTS, current)
    except Exception as exc:
        log(f"Builder-Auswertung uebersprungen: {type(exc).__name__}: {str(exc)[:100]}", "WARN")


EXISTING_FOR_REPORTS: List[Dict[str, Any]] = []


def send_roi_report(history):
    """No separate settlement/ROI messages."""
    return None


RECONCILED_MARK = "closed_combo_corner_snapshot"
_LEG_KEYS = ("legs", "builder_legs", "combo_legs", "selections", "legs_payload")
# Explicit per-settlement authorization for a later image repair (default none); attempt gates stay.
RECONCILED_EDIT_ALLOW = frozenset(x.strip() for x in os.getenv("SETTLEMENT_RECONCILED_EDIT_ALLOW", "").split(",") if x.strip())
_FINISHED = {"finished", "ft"}
_CORNER_QUOTE = re.compile(r"([1-9][0-9]{0,18}):([1-9][0-9]{0,9}):([1-9][0-9]{0,9}):over:(\d{1,2}\.5)")


def _exact_int(value: Any) -> Optional[int]:
    return value if type(value) is int and value >= 0 else None


def _native_ids(row: Dict[str, Any]) -> set:
    data = unpack(row)
    table = data.get("_result_table")
    if table == "netrattler_api_corner_history":
        value = data.get("fixture_id")
    elif table == "match_results" and str(data.get("source") or "").casefold() == "apifootball":
        value = data.get("event_id")
    else:
        value = data.get("fixture_id") or data.get("event_id")
    value = str(value or "").strip()
    return {value} if value else set()


def _native_corner_leg_identity(leg: Dict[str, Any]) -> Optional[Tuple[str, float, Any]]:
    """Only the leg's own stored API-Football corner receipt; no parent/tip defaults."""
    fid = str(leg.get("fixture_id") or "").strip()
    quote = _CORNER_QUOTE.fullmatch(str(leg.get("quote_id") or "").strip())
    line = leg.get("line")
    if (leg.get("fixture_provider") != "api-football" or not quote or quote.group(1) != fid
            or type(line) not in (int, float) or isinstance(line, bool)
            or not (6.5 <= float(line) <= 14.5 and float(line) % 1 == .5)
            or float(quote.group(4)) != float(line)):
        return None
    expected = f"over {float(line):g} ecken"
    if (str(leg.get("market") or "") != "corners" or str(leg.get("side") or "").strip().casefold() != "over"
            or any(str(leg.get(k) or "").strip().casefold() != expected for k in ("tip", "selection"))
            or any(str(leg.get(k) or "").strip() for k in ("team", "player", "selection_team"))
            or _corner_result_scope(leg, "corners") != "match"):
        return None
    if not all(str(leg.get(k) or "").isdigit() for k in ("home_id", "away_id")) or leg["home_id"] == leg["away_id"]:
        return None
    try:
        kickoff = datetime.fromisoformat(str(leg.get("kickoff") or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if kickoff.tzinfo is None or kickoff.utcoffset() is None:
        return None
    return fid, float(line), kickoff


def _raw_pair(value: Any) -> Optional[Tuple[str, str]]:
    parts = str(value or "").split(" vs ")
    if len(parts) != 2 or not all(p.strip() for p in parts):
        return None
    return parts[0].strip().casefold(), parts[1].strip().casefold()


def _row_pair(row: Dict[str, Any]) -> Tuple[str, str]:
    return (str(row.get("home_team") or "").strip().casefold(), str(row.get("away_team") or "").strip().casefold())


def _native_corner_leg_result(leg: Dict[str, Any], rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """One exact API-Football fixture: match_results FT row + corner-history row, same id/day/order/FT."""
    identity = _native_corner_leg_identity(leg)
    pair = _raw_pair(leg.get("match"))
    home, away, _ = match_parts(leg)
    if identity is None or pair is None or not (home and away):
        return None
    fid, _, kickoff = identity
    day = kickoff.astimezone(timezone.utc).date().isoformat()
    related = [row for row in rows if fid in _native_ids(row)]
    mr = [r for r in related if unpack(r).get("_result_table") == "match_results"
          and str(unpack(r).get("source") or "").casefold() == "apifootball"]
    ch = [r for r in related if unpack(r).get("_result_table") == "netrattler_api_corner_history"]
    if len(mr) != 1 or len(ch) != 1 or len(related) != 2:
        return None
    mrow, crow = unpack(mr[0]), unpack(ch[0])
    if str(mrow.get("status") or "").strip().casefold() not in _FINISHED:
        return None
    ft = (_exact_int(mrow.get("home_score")), _exact_int(mrow.get("away_score")))
    goals = (_exact_int(crow.get("home_goals")), _exact_int(crow.get("away_goals")))
    corners = (_exact_int(crow.get("home_corners")), _exact_int(crow.get("away_corners")))
    if None in ft or ft != goals or None in corners:
        return None
    for row in (mr[0], ch[0]):
        if row_date(row) != day or _row_pair(unpack(row)) != pair:
            return None
    # Any other loaded row of this ordered fixture/day: no other native id, no other FT.
    for row in rows:
        if row is mr[0] or row is ch[0]:
            continue
        h, a, hs, aw = score_row(row)
        if row_date(row) != day or not (_strict_team_match(home, h) and _strict_team_match(away, a)):
            continue
        if _native_ids(row) - {fid} or (hs is not None and aw is not None and (hs, aw) != ft):
            return None
    h, a, _, _ = score_row(ch[0])
    return {"home": h, "away": a, "home_score": ft[0], "away_score": ft[1],
            "home_corners": corners[0], "away_corners": corners[1],
            "raw": ch[0], "result_source": "netrattler_api_corner_history"}


def _reconciled(row: Dict[str, Any]) -> bool:
    if str(row.get("settlement_id") or "") in RECONCILED_EDIT_ALLOW:
        return False
    return any(isinstance(x, dict) and x.get("reconciled") == RECONCILED_MARK for x in row.get("legs_payload") or [])


def reconcile_closed_combo_corner_legs(existing: Sequence[Dict[str, Any]],
                                       rows: Sequence[Dict[str, Any]],
                                       busy_tip_ids: Any = ()) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Pure: complete pending exact corner legs of already LOST combos from loaded native rows.

    Never changes parent status, profit/ROI, Telegram receipts or other legs.
    Returns (existing_row, patch) pairs; no reads, no writes.
    """
    busy = {str(t) for t in busy_tip_ids}
    out = []
    for row in existing:
        if (row.get("market_group") not in {"combo", "combo_multi"} or normalized_status(row.get("status")) != "loss"
                or str(row.get("tip_id") or "") in busy):
            continue
        raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
        if raw.get("strict_match") is not True:
            continue
        legs = row.get("legs_payload")
        payload = row.get("tip_payload") if isinstance(row.get("tip_payload"), dict) else {}
        alternatives = [_legs_of_raw({key: payload[key]}) for key in _LEG_KEYS if key in payload]
        if not alternatives or any(alt != alternatives[0] for alt in alternatives):
            continue  # missing or contradictory original selections
        originals = legs_of(payload)
        if (not isinstance(legs, list) or not isinstance(originals, list) or len(legs) != len(originals)
                or not legs or not all(isinstance(x, dict) and isinstance(x.get("leg"), dict) for x in legs)):
            continue
        # Stored legs must be the original selections; proved legs must carry their own exact id.
        if any(x["leg"] != o for x, o in zip(legs, originals)):
            continue
        if any(x.get("status") not in {"win", "loss", "pending"} for x in legs):
            continue
        before = Counter(x.get("status") for x in legs)
        if not before["loss"] or str(row.get("reason") or "") != (
                f"{before['win']}/{len(legs)} Legs gewonnen · {before['loss']} verloren · {before['pending']} offen"):
            continue  # the stored LOSS must already be proved by another leg
        if any(x.get("status") == "pending" and (x.get("result_source") or x.get("result_fixture_id")) for x in legs):
            continue
        if any(x.get("status") != "pending" and (
                str(x.get("result_fixture_id") or "") != str(x["leg"].get("fixture_id") or "")
                or not str(x.get("result_fixture_id") or "") or not str(x.get("result_source") or "").strip())
               for x in legs):
            continue
        new_legs = [dict(x) for x in legs]
        changed = False
        for item in new_legs:
            if item.get("status") != "pending":
                continue
            leg = item["leg"]
            result = _native_corner_leg_result(leg, rows)
            if result is None:
                continue
            merged = {"date": row.get("tip_date"), **leg}
            status, reason = settle_player_market(merged, [], result)
            if status not in {"win", "loss"}:
                continue
            item.update(status=status, reason=reason, result_source=result["result_source"],
                        result_fixture_id=str(leg["fixture_id"]), reconciled=RECONCILED_MARK)
            changed = True
        if not changed:
            continue
        counts = Counter(x.get("status") for x in new_legs)
        recomputed = "loss" if counts["loss"] else "pending" if counts["pending"] else "win"
        if recomputed != "loss":
            continue
        reason = f"{counts['win']}/{len(new_legs)} Legs gewonnen · {counts['loss']} verloren · {counts['pending']} offen"
        out.append((row, {"legs_payload": new_legs, "reason": reason}))
    return out


CAS_FILTER_MAX = 6000


def apply_closed_combo_corner_legs(pairs: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> int:
    """Compare-and-swap PATCH of legs_payload/reason only on the exact old stored row."""
    done = 0
    for row, patch in pairs:
        sid = str(row.get("settlement_id") or "")
        old_legs = json.dumps(row.get("legs_payload"), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if not sid or len(_url_quote(f"eq.{old_legs}", safe="")) > CAS_FILTER_MAX:
            continue  # no defensible compare-and-swap filter: leave the row untouched
        try:
            response = requests.patch(
                f"{SUPABASE_URL}/rest/v1/netrattler_settlements", headers=headers("return=representation"),
                params={"settlement_id": f"eq.{sid}", "status": "eq.loss",
                        "reason": f"eq.{row.get('reason') or ''}", "legs_payload": f"eq.{old_legs}",
                        "select": "settlement_id,status,reason,legs_payload"},
                data=json.dumps(patch, ensure_ascii=False, default=str), timeout=20)
            body = response.json() if response.status_code == 200 else None
        except Exception:
            body = None
        if (isinstance(body, list) and len(body) == 1 and body[0].get("settlement_id") == sid
                and body[0].get("status") == "loss" and body[0].get("legs_payload") == patch["legs_payload"]
                and body[0].get("reason") == patch["reason"]):
            done += 1
    return done


def refreshable_closed_builders(existing):
    """A lost builder can still have unresolved legs; keep grading those legs."""
    cutoff = (TODAY - timedelta(days=7)).isoformat()
    out = []
    for row in existing:
        if row.get("market_group") != "builder" or row.get("status") not in {"win", "loss"}:
            continue
        if str(row.get("tip_date") or "") < cutoff:
            continue
        if not any(isinstance(leg, dict) and leg.get("status") == "pending" for leg in row.get("legs_payload") or []):
            continue
        payload = dict(row.get("tip_payload") or {})
        if not confirmed_builder_delivery(payload):
            continue
        payload["_table"] = row.get("source_table") or "netrattler_builder_picks"
        out.append(payload)
    return out


def _cmp_value(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, (int, float)):
        return f"{float(value):.6f}"
    if isinstance(value, str):
        try:
            return f"{float(value):.6f}" if value.strip() and value.strip().lower() not in {"nan", "inf", "-inf", "infinity"} else value
        except ValueError:
            return value
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


# match_result carries the provider row ("raw") and the fuzzy match_score. The same fixture is
# often found via another source/order on the next run -> identical scores, different raw blob.
# That alone must not rewrite the settlement (status/reason/scores are compared separately).
_MATCH_RESULT_VOLATILE = ("raw", "match_score", "result_source", "_result_table")


def _cmp_field(key: str, value: Any) -> str:
    # Learning-only evidence accompanies actual new/changed settlements. It
    # must never by itself rewrite a historical row or trigger a Telegram edit.
    if key == "raw" and isinstance(value, dict):
        value = {k: v for k, v in value.items() if k not in ("learning_result_leg", "learning_result_legs")}
    # match_result is a TEXT column: the stored value comes back as a JSON string.
    if key == "match_result" and isinstance(value, str) and value.strip()[:1] in ("{", "["):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if key == "match_result" and isinstance(value, dict):
        value = {k: v for k, v in value.items() if k not in _MATCH_RESULT_VOLATILE}
    return _cmp_value(value)


def changed_settlements(settled: Sequence[Dict[str, Any]], existing: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Nur neue oder inhaltlich geaenderte Settlements upserten.
    Frueher wurden bei jedem Lauf alle ~3300 offenen Zeilen samt JSON-Payload neu geschrieben
    (tote Tupel/Bloat in netrattler_settlements). settled_at allein ist keine Aenderung."""
    if os.getenv("SETTLEMENT_WRITE_UNCHANGED", "0") == "1":
        return list(settled)
    by_id = {str(r.get("settlement_id")): r for r in existing or [] if r.get("settlement_id") is not None}
    out = []
    diff_keys: Counter = Counter()
    for row in settled:
        cur = by_id.get(str(row.get("settlement_id")))
        if cur is None:
            diff_keys["<new>"] += 1
            out.append(row)
            continue
        changed = [k for k, v in row.items() if k != "settled_at" and _cmp_field(k, v) != _cmp_field(k, cur.get(k))]
        if changed:
            diff_keys.update(changed)
            for k in changed:
                if k not in CHANGED_SETTLEMENT_SAMPLES:
                    CHANGED_SETTLEMENT_SAMPLES[k] = {"old": _cmp_field(k, cur.get(k))[:160], "new": _cmp_field(k, row.get(k))[:160]}
            out.append(row)
    if diff_keys:
        CHANGED_SETTLEMENT_KEYS.clear()
        CHANGED_SETTLEMENT_KEYS.update(diff_keys)
    return out


# Diagnostics: which columns triggered rewrites in the last changed_settlements() call.
CHANGED_SETTLEMENT_KEYS: Counter = Counter()
CHANGED_SETTLEMENT_SAMPLES: Dict[str, Dict[str, str]] = {}


def stale_pending_final_tip_ids(existing: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Pending settlement rows of tips-table tips: tip_id -> its pending settlement_ids.

    Older rows carry a legacy settlement_id (pre-v24 hash), so a sync must update
    exactly these rows instead of inserting a second row under stable_settlement_id()."""
    out: Dict[str, List[str]] = {}
    for row in existing or ():
        if str(row.get("status") or "") != "pending":
            continue
        if str(row.get("source_table") or "") != "tips":
            continue
        tid = str(row.get("tip_id") or "")
        sid = str(row.get("settlement_id") or "")
        if tid and sid:
            out.setdefault(tid, []).append(sid)
    return out


def rows_for_pending_ids(synced: Sequence[Dict[str, Any]], pending_ids: Dict[str, List[str]]) -> List[Dict[str, Any]]:
    """Write each synced result onto the existing pending row(s) of that tip (in place)."""
    out: List[Dict[str, Any]] = []
    for row in synced or ():
        for sid in pending_ids.get(str(row.get("tip_id") or ""), []):
            item = dict(row)
            item["settlement_id"] = sid
            out.append(item)
    return out


def sync_final_source_tips(source_rows: Sequence[Dict[str, Any]], results: Sequence[Dict[str, Any]],
                           player_stats: Sequence[Dict[str, Any]], *, corner_observations=None, corner_origins=None) -> Tuple[List[Dict[str, Any]], Counter]:
    """Re-check tips that are already win/loss in `tips` but still pending in netrattler_settlements.

    load_tips() only loads open tips, so a tip closed by another path (in-bot settlement)
    left its settlement row pending forever: wrong group evaluations, stale backlog.
    Each such tip is settled again from stored result evidence. The settlement row is
    only synced when the evidence reproduces exactly the status recorded in `tips`.
    Missing or contradicting evidence keeps the row unchanged (counted for diagnostics).
    No Telegram edit, no 'newly closed' announcement - these are historical tips."""
    synced: List[Dict[str, Any]] = []
    stats: Counter = Counter()
    for row in source_rows or ():
        src_status = normalized_status(anyv(unpack(row), ["status", "result"], ""))
        if src_status not in {"win", "loss"}:
            stats["source_not_final"] += 1
            continue
        tip = dict(row)
        tip["_table"] = "tips"
        tip["status"] = "pending"
        tip["result"] = None
        settled = settle_tip(tip, results, player_stats, corner_observations=corner_observations, corner_origins=corner_origins)
        if settled.get("status") == src_status:
            synced.append(settled)
            stats["synced"] += 1
        elif settled.get("status") == "pending":
            stats["no_evidence"] += 1
        else:
            stats["conflict"] += 1
            log(f"Sync-Konflikt {tip_id(row)}: tips={src_status} evidence={settled.get('status')}", "WARN")
    return synced, stats


def _load_source_tips_by_id(ids: Sequence[str]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    ids = [i for i in ids if i and "," not in i and ")" not in i]
    for start in range(0, len(ids), 80):
        chunk = ids[start:start + 80]
        rows.extend(sb_get_paged("tips", {"select": "*", "tip_id": "in.(" + ",".join(chunk) + ")",
                                         "status": "in.(win,loss,won,lost)"}, max_rows=200, quiet=True))
    return rows


def _final_sync_extra_days(source_rows: Sequence[Dict[str, Any]], loaded_days: set) -> List[str]:
    """Legacy aliases only reuse already loaded evidence; never extend provider coverage."""
    return sorted({row_date(r) for r in source_rows if r.get("status") in {"win", "loss"}} - loaded_days)


def main() -> None:
    log("⚽ NETRATTLER Settlement FINAL V25 MULTISOURCE startet")
    log(f"Config: SofaScore={'ON' if RESULT_USE_SOFASCORE else 'OFF'} · Timeout={RESULT_HTTP_TIMEOUT}s · Limit={LIMIT}")
    if not SUPABASE_URL or not SUPABASE_KEY:
        log("SUPABASE_URL oder SUPABASE_KEY fehlt", "ERROR")
        raise SystemExit(2)

    existing = existing_settlements()
    repaired_voids = repair_legacy_false_voids(existing)
    restore_confirmed_voids(existing)
    try:
        reconciled = reconcile_pending_with_void_sources(existing)
        reconciled += reconcile_unpublished_builders(existing)
        if reconciled:
            log(f"Pending-Settlements mit VOID-Quelltipp abgeglichen: {reconciled}")
    except Exception as exc:
        log(f"VOID-Abgleich uebersprungen: {str(exc)[:120]}", "WARN")
    if repaired_voids:
        log(f"Legacy-False-VOIDs wieder auf pending gesetzt: {repaired_voids}")
    previous = existing_status_map(existing)
    tips = load_tips()
    loaded_ids = {tip_id(tip) for tip in tips}
    tips.extend(tip for tip in refreshable_closed_builders(existing) if tip_id(tip) not in loaded_ids)
    from netrattler_reviewed_players import recoverable as reviewed_player_recovery
    known_ids = {tip_id(tip) for tip in tips}
    recovered = reviewed_player_recovery(existing, unpack, confirmed_builder_delivery,
                                         match_parts, row_date, _strict_team_match)
    tips.extend(tip for tip in recovered if tip_id(tip) not in known_ids)
    log(f"Reviewed player data: timeout-VOID candidates={len(recovered)}")
    dates = sorted({row_date(tip) for tip in tips})
    log(f"Dates: {dates}")
    corner_origins = {}
    corner_observations = []
    results = load_results(dates, tips, corner_origins=corner_origins,
                           corner_observations=corner_observations)
    scorer_observations = []
    observation_read = {"complete": True}
    player_stats = load_player_stats(tips, scorer_observations=scorer_observations, observation_read=observation_read if _scorer_conflict_keys(tips)[0] else None)

    # V25: targeted FotMob + SofaScore detail fallback. Only exact date/home/away
    # fixtures are enriched, and only then are detail/player-stat calls made.
    try:
        from netrattler_result_enrichment import collect_for_tips
        extra_results, extra_player_stats = collect_for_tips(tips, match_parts, row_date, log=lambda m: log(m, "INFO"), teams_match=_strict_team_match)
        if extra_results:
            corner_observations.extend(deepcopy(row) for row in extra_results
                                       if _strict_corner_pair(row) is not None)
            results.extend(extra_results)
        if extra_player_stats:
            collect_scorer_observations(extra_player_stats, _scorer_conflict_keys(tips), scorer_observations)
            player_stats.extend(_aggregate_player_rows(extra_player_stats))
        log(f"V25 enrichment merged: results +{len(extra_results)} · player_stats +{len(extra_player_stats)}")
    except Exception as exc:
        # No complete pre-merge conflict view if enrichment/projection failed.
        observation_read["complete"] = False
        log(f"V25 enrichment fallback skipped: {str(exc)[:120]}", "WARN")

    terminal_corner_ids = {str(row.get("tip_id")) for row in existing if normalized_status(row.get("status")) in {"win", "loss", "void"}}
    settled = [settle_tip(tip, results, player_stats,
                          scorer_observations=scorer_observations if observation_read["complete"] else None,
                          scorer_conflicts=scorer_observations,
                          corner_observations=corner_observations, corner_origins=corner_origins,
                          protect_pending_corner=str(tip_id(tip)) not in terminal_corner_ids) for tip in tips]
    # Never reopen a previously terminal scorer merely because sources conflict now.
    terminal_scorers = {str(row.get("tip_id")) for row in existing
                        if normalized_status(row.get("status")) in {"win", "loss", "void"}}
    settled = [row for row in settled if not (row["market_group"] == "scorer"
               and row["reason"] == "Scorer-Quellen widersprechen sich"
               and str(row["tip_id"]) in terminal_scorers)]
    preserved = preserve_telegram_edit_receipts(settled, existing)
    if preserved:
        log(f"Telegram-Edit-Receipts vor Upsert erhalten: {preserved}")
    log(f"Counts: {dict(Counter(x['status'] for x in settled))}")
    log(f"Nach Gruppen: {dict(Counter(x['market_group'] for x in settled))}")
    pending_reasons = Counter(x.get("reason") or "" for x in settled if x.get("status") == "pending")
    log(f"Pending-Gründe Top: {pending_reasons.most_common(12)}")

    newly_closed = [
        row for row in settled
        if row["status"] in {"win", "loss"} and previous.get(str(row["tip_id"])) not in {"win", "loss"}
    ]
    log(f"Neu abgeschlossen: {len(newly_closed)}")

    to_write = changed_settlements(settled, existing)
    saved = sb_upsert("netrattler_settlements", to_write, "settlement_id") if to_write else 0
    log(f"Settlements gespeichert: {saved} (unveraendert uebersprungen: {len(settled) - len(to_write)})")
    if CHANGED_SETTLEMENT_KEYS:
        top = CHANGED_SETTLEMENT_KEYS.most_common(10)
        log(f"Settlement-Rewrite-Felder: {top}")
        try:
            requests.post(f"{SUPABASE_URL}/rest/v1/netrattler_card_diag", headers=headers("return=minimal"), timeout=20,
                          data=json.dumps({"info": {"probe": "settlement_churn", "written": len(to_write),
                                                    "keys": dict(top),
                                                    "samples": {k: CHANGED_SETTLEMENT_SAMPLES.get(k) for k, _ in top[:4]}}}))
        except Exception:
            pass
    combo_legs = reconcile_closed_combo_corner_legs(existing, PRE_DEDUP_RESULTS, {str(x.get("tip_id")) for x in settled})
    if combo_legs:
        log(f"Closed combo corner legs completed: {apply_closed_combo_corner_legs(combo_legs)}/{len(combo_legs)}")
    stale_voids = [row for row in settled if row["status"] == "void" and _writes_to_source(row)][:300]
    for row in stale_voids:  # idempotent: keeps tips.status in sync with the settlement (no Telegram edit)
        update_source_tip(row)
    if stale_voids:
        log(f"Stale-VOIDs in tips synchronisiert: {len(stale_voids)}")
    edited_count = 0
    old_rows = {str(row.get("tip_id")): row for row in existing}
    edit_updates = [row for row in settled if _original_update_allowed(row)
                    and not _reconciled(old_rows.get(str(row["tip_id"]), {})) and (
        previous.get(str(row["tip_id"])) != row["status"]
        or (_confirmed_all_void(row) and normalized_status((row.get("tip_payload") or {}).get("status")) == "pending")
        or row.get("legs_payload") != old_rows.get(str(row["tip_id"]), {}).get("legs_payload"))]
    for row in edit_updates:
        update_source_tip(row)
        if row.get("market_group") == "builder" and not BUILDER_RESULT_IN_TIP:
            continue  # Builder: eigene Auswertung (send_builder_results), nicht im Tipp
        edited = edit_original_tip(row)
        edited_count += bool(edited)
        _save_tip_edit_receipt(row, edited)
    edited_ids = {str(row.get("tip_id")) for row in edit_updates}
    behind = [row for row in source_tips_behind(settled) if str(row.get("tip_id")) not in edited_ids]
    for row in behind:
        update_source_tip(row)
    if behind:
        log(f"Quelltipps an bestehendes Settlement angeglichen: {len(behind)}")
    if edit_updates:
        log(f"Original-Tipps direkt editiert: {edited_count}/{len(edit_updates)}")
    retry_unedited_originals(existing, edit_updates, scorer_results=results)
    try:
        _today = datetime.now(timezone.utc).date()
        _recent_by_tip = {}
        for r in list(existing) + list(settled):
            if (r.get("status") in {"win", "loss", "void"} or
                    (r.get("market_group") == "scorer" and r.get("status") == "pending")) and (
                    str(r.get("tip_date") or "")[:10] >= str(
                        _today - timedelta(days=max(2, min(7, int(os.getenv("SETTLEMENT_TG_REPLAY_DAYS", "7"))))))):
                _recent_by_tip[str(r.get("tip_id") or r.get("settlement_id"))] = r
        _recent = list(_recent_by_tip.values())
    except Exception:
        _recent = list(newly_closed)
    # Legacy stadium cards use the historical card-history updater. New
    # candidate receipts are edited by exact chat/message/fixture/quote IDs.
    send_result_cards(_recent or newly_closed)
    try:
        send_card_only_results(list(existing) + list(settled), results, dates)
    except Exception as exc:  # optional: never blocks the settlement run
        log(f"Karten ohne Tipp-Datensatz uebersprungen: {type(exc).__name__}: {str(exc)[:120]}", "WARN")
    if os.getenv("SETTLEMENT_TG_ORIGINAL_EDIT_ONLY", "1") == "1":
        log("Owner-only: exakte Candidate-Bildbelege plus freigegebene Stadionkarten")

    synced_rows: List[Dict[str, Any]] = []
    if os.getenv("SETTLEMENT_SYNC_FINAL_TIPS", "1") == "1":
        try:
            open_ids = {tip_id(t) for t in tips}
            pending_ids = {k: v for k, v in stale_pending_final_tip_ids(existing).items() if k not in open_ids}
            stale_ids = sorted(pending_ids)
            source_rows = _load_source_tips_by_id(stale_ids) if stale_ids else []
            if source_rows:
                loaded_days = set(dates)
                extra_days = _final_sync_extra_days(source_rows, loaded_days)
                sync_results = list(results)
                sync_corner_observations = list(corner_observations)
                sync_corner_origins = dict(corner_origins)
                if extra_days:
                    sync_results.extend(load_results(extra_days, corner_origins=sync_corner_origins,
                                                     corner_observations=sync_corner_observations))
                synced_rows, sync_stats = sync_final_source_tips(source_rows, sync_results, player_stats,
                                                                corner_observations=sync_corner_observations,
                                                                corner_origins=sync_corner_origins)
                synced_rows = rows_for_pending_ids(synced_rows, pending_ids)
                if synced_rows:
                    sb_upsert("netrattler_settlements", synced_rows, "settlement_id")
                log(f"Final-Tipp-Sync (tips final, Settlement pending): {len(source_rows)} geprüft · {dict(sync_stats)}")
        except Exception as exc:
            log(f"Final-Tipp-Sync uebersprungen: {str(exc)[:120]}", "WARN")

    history = dedup_history(existing + settled + synced_rows)
    EXISTING_FOR_REPORTS[:] = list(existing)
    save_group_stats(history)
    save_dimension_stats(history)
    send_group_reports(newly_closed, settled, history)
    send_roi_report(history)
    log("✅ NETRATTLER Settlement FINAL V25 MULTISOURCE fertig")


if __name__ == "__main__":
    main()
