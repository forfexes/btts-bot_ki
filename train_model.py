#!/usr/bin/env python3
"""
NETRATTLER ML-Training-Script
==============================
Trainiert XGBoost-Modelle für ALLE verfügbaren NETRATTLER-Kanäle: BTTS, Over/Under, HT, 1X2, Double Chance, Team Goals, Corners, Cards, Shots und Player Props.
Wird wöchentlich via GitHub Actions ausgeführt.
Speichert trainierte Modelle in Supabase (Tabelle: ml_models).

Features pro Spiel:
- Elo-Rating Heim/Auswärts (rollend berechnet)
- Form letzte 5 Spiele (Heim: Tore erzielt/kassiert, Auswärts ebenso)
- Heim-BTTS-Rate letzte 10 Spiele
- Auswärts-BTTS-Rate letzte 10 Spiele
- Heim-Over2.5-Rate letzte 10 Spiele
- Auswärts-Over2.5-Rate letzte 10 Spiele
- Elo-Differenz
"""

import os, sys, json, math, base64, io, pickle, statistics
import requests
import numpy as np
import re
import unicodedata
import pandas as pd
from datetime import datetime, timezone

# ML
import xgboost as xgb
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import brier_score_loss, roc_auc_score

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY", "")

_TRAINING_FINGERPRINT = ""
_TRAINING_STATE_SAMPLES = 0
_INPUT_STATE_FINGERPRINT = ""
_INPUT_STATE_SAMPLES = 0

class TrainingReadError(RuntimeError):
    """Incomplete configured training input; never promote or persist its state."""


def _training_rows(response, table, max_rows, *, allow_missing=False, select="*"):
    """Validate actual REST page; only a known optional table may be absent."""
    status = response.status_code
    if allow_missing and table == "football_historical_matches" and status == 404:
        try:
            body = response.json()
        except Exception:
            body = None
        if isinstance(body, dict) and body.get("code") == "PGRST205":
            return None
    if not response.ok:
        raise TrainingReadError(f"Supabase {table} HTTP {status}; training input unavailable")
    try:
        rows = response.json()
    except Exception as exc:
        raise TrainingReadError(f"Supabase {table} malformed JSON") from exc
    if not isinstance(rows, list) or len(rows) > max_rows or any(not isinstance(row, dict) for row in rows):
        raise TrainingReadError(f"Supabase {table} malformed or oversized page")
    if select != "*":
        required = set(select.split(","))
        if any(not required.issubset(row) for row in rows):
            raise TrainingReadError(f"Supabase {table} missing projected columns")
    return rows


def _supabase_count_state(table: str) -> dict:
    """Cheap exact-count state probe; do not fetch unused raw payloads."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        return {"table": table, "count": -1}
    headers = {
        "apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}",
        "Prefer": "count=exact", "Range": "0-0",
    }
    # Existing state fingerprint uses match_date before created_at. Only
    # the optional historical table has an unverified future schema.
    select = {
        "match_results": "match_date,created_at",
        "player_game_log": "match_date",
        "odds_history": "match_date",
    }.get(table, "*")
    try:
        r = requests.get(
            f"{SUPABASE_URL.rstrip('/')}/rest/v1/{table}", headers=headers,
            params={"select": select, "limit": "1"}, timeout=10,
        )
        rows = _training_rows(r, table, 1, allow_missing=True, select=select)
        if rows is None:
            return {"table": table, "count": -1}
        content_range = str(r.headers.get("content-range") or "")
        suffix = content_range.rsplit("/", 1)[-1] if "/" in content_range else ""
        if not suffix.isdigit():
            raise TrainingReadError(f"Supabase {table} exact count unavailable")
        count = int(suffix)
        if len(rows) != min(1, count):
            raise TrainingReadError(f"Supabase {table} inconsistent exact count")
        row = rows[0] if rows else {}
        latest = row.get("match_date") or row.get("date") or row.get("created_at") or row.get("collected_at") or ""
        return {"table": table, "count": count, "latest": str(latest)}
    except TrainingReadError:
        raise
    except Exception as exc:
        raise TrainingReadError(f"Supabase {table} count probe failed") from exc

def _quick_input_guard() -> tuple[bool, str, str, int]:
    """Cheap Supabase-only guard before downloading/rebuilding the full history frame.

    Weekly Actions can exit in seconds when the normalized input tables have not
    changed. Only explicitly unconfigured offline calls may fall back; configured\n    mandatory REST failures abort before history loading.
    """
    try:
        from netrattler_model_registry_v37 import training_fingerprint, should_retrain
    except Exception:
        return True, "registry-unavailable", "", 0
    if not SUPABASE_URL or not SUPABASE_KEY:
        return True, "no-supabase", "", 0
    tables = ("match_results", "football_historical_matches", "player_game_log", "odds_history")
    states = [_supabase_count_state(table) for table in tables]
    if all(int(item.get("count", -1) or -1) < 0 for item in states):
        return True, "input-probe-unavailable", "", 0
    samples = sum(max(0, int(item.get("count", 0) or 0)) for item in states)
    fp = training_fingerprint(rows=samples, columns=tables, extra=states)
    should, reason = should_retrain(
        "input_probe", fp, samples,
        min_new_samples=int(os.getenv("NETRATTLER_RETRAIN_MIN_NEW_SAMPLES", "75")),
        max_age_days=int(os.getenv("NETRATTLER_RETRAIN_MAX_AGE_DAYS", "14")),
    )
    return should, reason, fp, samples


def _training_guard(df) -> tuple[bool, str, str, int]:
    """Return (train?, reason, fingerprint, sample_state)."""
    try:
        from netrattler_model_registry_v37 import training_fingerprint, should_retrain
    except Exception:
        return True, "registry-unavailable", "", len(df)
    player_state = _supabase_count_state("player_game_log")
    result_state = _supabase_count_state("match_results")
    max_date = ""
    try:
        max_date = str(pd.to_datetime(df["date"], errors="coerce").max())
    except Exception:
        pass
    extra = {"player": player_state, "results": result_state}
    samples = len(df) + max(0, int(player_state.get("count", 0) or 0))
    fp = training_fingerprint(rows=len(df), columns=list(df.columns), max_date=max_date, extra=extra)
    should, reason = should_retrain(
        "all_models", fp, samples,
        min_new_samples=int(os.getenv("NETRATTLER_RETRAIN_MIN_NEW_SAMPLES", "75")),
        max_age_days=int(os.getenv("NETRATTLER_RETRAIN_MAX_AGE_DAYS", "14")),
    )
    return should, reason, fp, samples

# ── Datenquellen ──────────────────────────────────────────────────────────────
OPENFOOTBALL_SOURCES = [
    ("en.1", "Premier League"),
    ("de.1", "Bundesliga"),
    ("es.1", "La Liga"),
    ("it.1", "Serie A"),
    ("fr.1", "Ligue 1"),
    ("en.2", "Championship"),
    ("nl.1", "Eredivisie"),
    ("pt.1", "Primeira Liga"),
]
SEASONS = ["2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25"]

# Football-Data.co.uk — mehrere Saisons, mehr Features (Schüsse, Ecken, Karten)
FD_CO_UK_LEAGUES = {
    "E0": "Premier League", "E1": "Championship", "E2": "League One",
    "D1": "Bundesliga", "D2": "2. Bundesliga",
    "SP1": "La Liga", "SP2": "Segunda Division",
    "I1": "Serie A", "I2": "Serie B",
    "F1": "Ligue 1", "F2": "Ligue 2",
    "N1": "Eredivisie", "P1": "Primeira Liga",
    "B1": "Jupiler Pro League", "T1": "Super Lig",
    "SC0": "Scottish Premiership", "G1": "Super League Greece",
}
def _season_labels(start_year: int, end_year: int):
    return [f"{y}-{str(y + 1)[-2:]}" for y in range(start_year, end_year + 1)]


_FD_START_YEAR = int(os.environ.get("FD_START_YEAR", "2010"))
_FD_END_YEAR = int(os.environ.get("FD_END_YEAR", str(datetime.now(timezone.utc).year)))
FD_CO_UK_SEASONS = [x.strip() for x in os.environ.get("FD_SEASONS", "").split(",") if x.strip()] or _season_labels(_FD_START_YEAR, _FD_END_YEAR)


# ── Elo-Konfiguration ─────────────────────────────────────────────────────────
ELO_BASE = 1500
ELO_K = 20
ELO_HOME_ADV = 60


# ═══════════════════════════════════════════════════════════════════════════════
# 1. DATEN LADEN
# ═══════════════════════════════════════════════════════════════════════════════

def _to_int_or_none(value):
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except Exception:
        return None


def _to_float_or_none(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(str(value).strip().replace(",", "."))
    except Exception:
        return None


def _parse_match_date(value):
    raw = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw[:10], fmt).date().isoformat()
        except Exception:
            pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except Exception:
        return None


def _norm_team(value):
    import re as _re
    value = str(value or "").lower().strip()
    value = _re.sub(r"\b(fc|cf|ac|sc|sv|afc)\b", " ", value)
    value = _re.sub(r"[^a-z0-9à-ž]+", " ", value, flags=_re.I)
    return " ".join(value.split())


def _match_key(match_date, home, away):
    return f"{str(match_date)[:10]}|{_norm_team(home)}|{_norm_team(away)}"


def _odds_richness(row):
    return sum(1 for k in [
        "odd_home", "odd_draw", "odd_away", "over25_odds", "under25_odds",
        "bet365_home", "bet365_draw", "bet365_away", "pinnacle_home", "pinnacle_draw", "pinnacle_away",
    ] if row.get(k) not in (None, ""))


def _row_stat_richness(row):
    """Used before dedup: keep Football-Data/Supabase rows with corners/cards/shots over empty GitHub rows."""
    score = 0
    for k in ["shots_home", "shots_away", "corners_home", "corners_away", "cards_home", "cards_away"]:
        v = row.get(k)
        if v is not None and v != "":
            score += 1
    return score


def _fetch_supabase_rows(table, select="*", order=None, limit_total=50000):
    if not SUPABASE_URL or not SUPABASE_KEY:
        return []
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
    }
    rows = []
    step = 1000  # Supabase/PostgREST free projects often cap one request at 1000
    for offset in range(0, limit_total, step):
        page_limit = min(step, limit_total - offset)
        params = {"select": select, "limit": page_limit, "offset": offset}
        if order:
            params["order"] = order
        try:
            r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=headers, params=params, timeout=45)
            batch = _training_rows(r, table, page_limit, allow_missing=(offset == 0), select=select)
            if batch is None:  # Only exact optional PGRST205 on the first page.
                print(f"   ⏭️ optional Supabase {table} absent")
                return []
            # If a count is returned, never accept a short page inconsistent
            # with it. Preserve intentional row caps (without claiming full history).
            content_range = str(r.headers.get("content-range") or "")
            suffix = content_range.rsplit("/", 1)[-1] if "/" in content_range else ""
            if suffix.isdigit() and len(batch) < page_limit and offset + len(batch) < int(suffix):
                raise TrainingReadError(f"Supabase {table} inconsistent short page")
            rows.extend(batch)
            if len(batch) < page_limit:
                break
        except TrainingReadError:
            raise
        except Exception as exc:
            raise TrainingReadError(f"Supabase {table} page failed at offset {offset}; no partial input") from exc
    if limit_total > 0 and len(rows) == limit_total:
        print(f"   ⚠️ Supabase {table}: intentional training row cap {limit_total} reached")
    return rows


_SETTLED_TIP_SELECT = "id,date,league,home_team,away_team,actual_score,result"


def _load_settled_tip_rows(limit_total=10000):
    """Read settled tips in a stable bounded ID order, proving each REST page.

    Request the exact total once, stop at the deliberate training cap, and
    never treat a failed/short page or repeated ID as a complete cohort.
    This is a checked paginated read, not a transactional database snapshot.
    """
    if not SUPABASE_URL or not SUPABASE_KEY:
        return []
    if type(limit_total) is not int or not 0 < limit_total <= 10000:
        raise TrainingReadError("invalid settled-tip row cap")
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"}
    offset = 0
    target = None
    count_total = None
    rows = []
    last_id = None
    while target is None or offset < target:
        page_limit = min(1000, (target if target is not None else limit_total) - offset)
        first = target is None
        try:
            r = requests.get(
                f"{SUPABASE_URL.rstrip('/')}/rest/v1/ml_tips",
                headers={**headers, **({"Prefer": "count=exact"} if first else {})},
                params={"settled": "eq.true", "select": _SETTLED_TIP_SELECT,
                        "order": "id.asc", "limit": str(page_limit), "offset": str(offset)},
                timeout=15,
            )
            batch = _training_rows(r, "ml_tips", page_limit, select=_SETTLED_TIP_SELECT)
            content_range = str(r.headers.get("content-range") or "")
            match = re.fullmatch(r"(?:(\d+)-(\d+)|\*)/(\d+|\*)", content_range)
            if not match:
                raise TrainingReadError("Supabase ml_tips invalid Content-Range")
            low, high, total = match.groups()
            if first:
                if not total.isdigit():
                    raise TrainingReadError("Supabase ml_tips exact count unavailable")
                count_total = int(total)
                target = min(limit_total, count_total)
            elif total != "*" and int(total) != count_total:
                raise TrainingReadError("Supabase ml_tips count changed during paging")
            expected = min(page_limit, target - offset)
            if len(batch) != expected or (
                expected == 0 and (low is not None or high is not None)
            ) or (
                expected > 0 and (low is None or int(low) != offset or int(high) != offset + expected - 1)
            ):
                raise TrainingReadError("Supabase ml_tips incomplete exact-count response")
            for row in batch:
                native_id = row["id"]
                if type(native_id) is str and re.fullmatch(r"[1-9][0-9]{0,18}", native_id):
                    native_id = int(native_id)
                if type(native_id) is not int or not 0 < native_id <= 2**63 - 1:
                    raise TrainingReadError("Supabase ml_tips invalid native ID")
                if last_id is not None and native_id <= last_id:
                    raise TrainingReadError("Supabase ml_tips duplicate or unordered native ID")
                last_id = native_id
            rows.extend(batch)
            offset += len(batch)
        except TrainingReadError:
            raise
        except Exception as exc:
            raise TrainingReadError(f"Supabase ml_tips page failed at offset {offset}; no partial input") from exc
    if count_total > limit_total:
        print(f"   ⚠️ Supabase ml_tips: intentional training row cap {limit_total} reached")
    return rows


def _normalize_result_row(row, default_source="supabase"):
    home = row.get("home") or row.get("home_team")
    away = row.get("away") or row.get("away_team")
    hg = row.get("home_goals", row.get("home_score"))
    ag = row.get("away_goals", row.get("away_score"))
    dt = row.get("date") or row.get("match_date")
    if not home or not away or hg is None or ag is None or not dt:
        return None
    try:
        hg = int(float(hg))
        ag = int(float(ag))
    except Exception:
        return None

    return {
        "date": dt,
        "season": str(dt)[:4],
        "league": row.get("league") or row.get("competition") or "Supabase Results",
        "source": row.get("source") or default_source,
        "home": str(home).strip(),
        "away": str(away).strip(),
        "home_goals": hg,
        "away_goals": ag,
        "ht_home": _to_int_or_none(row.get("ht_home")),
        "ht_away": _to_int_or_none(row.get("ht_away")),
        "shots_home": _to_int_or_none(row.get("shots_home") or row.get("home_shots") or row.get("HS")),
        "shots_away": _to_int_or_none(row.get("shots_away") or row.get("away_shots") or row.get("AS")),
        "corners_home": _to_int_or_none(row.get("corners_home") or row.get("home_corners") or row.get("HC")),
        "corners_away": _to_int_or_none(row.get("corners_away") or row.get("away_corners") or row.get("AC")),
        "cards_home": _to_int_or_none(row.get("cards_home") or row.get("home_cards") or row.get("HY") or row.get("home_yellow")),
        "cards_away": _to_int_or_none(row.get("cards_away") or row.get("away_cards") or row.get("AY") or row.get("away_yellow")),
        "match_id": row.get("match_id") or row.get("event_id"),
        "odd_home": _to_float_or_none(row.get("odd_home") or row.get("odds_home")),
        "odd_draw": _to_float_or_none(row.get("odd_draw") or row.get("odds_draw")),
        "odd_away": _to_float_or_none(row.get("odd_away") or row.get("odds_away")),
        "over25_odds": _to_float_or_none(row.get("over25_odds") or row.get("odds_over25")),
        "under25_odds": _to_float_or_none(row.get("under25_odds") or row.get("odds_under25")),
    }



def _load_supabase_match_table(table: str, limit_total: int = 100000):
    rows = []
    for row in _fetch_supabase_rows(table, select="*", order="match_date.asc", limit_total=limit_total):
        norm = _normalize_result_row(row, table)
        if norm:
            rows.append(norm)
    print(f"   ✅ Supabase {table}: {len(rows)} Spiele")
    return rows


_ODDS_KEYS = ("match_date", "captured_date", "source", "match_id", "market", "bookmaker", "selection")
_ODDS_TEXT_KEYS = _ODDS_KEYS[2:]
_ODDS_SELECT = "match_date,home_team,away_team,market,bookmaker,selection,odds"
_ODDS_ORDER = ",".join(f"{key}.asc" for key in _ODDS_KEYS)


def _pgrst_quote(value):
    """Double-quoted PostgREST literal; reserved , . ( ) : stay data."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _odds_cursor_filter(cursor, keys):
    """Keyset predicate (k1,...,kn) > cursor as nested PostgREST and/or.

    Comparisons run server-side with the column collation, exactly like ORDER BY;
    the client never compares strings itself.
    """
    branches = []
    for i, key in enumerate(keys):
        terms = [f"{k}.eq.{_pgrst_quote(cursor[k])}" for k in keys[:i]] + [f"{key}.gt.{_pgrst_quote(cursor[key])}"]
        branches.append(terms[0] if len(terms) == 1 else "and(" + ",".join(terms) + ")")
    return "(" + ",".join(branches) + ")"


def _iso_date(value, *, nullable=False):
    """Strict real calendar date 'YYYY-MM-DD' (no collation involved)."""
    if value is None and nullable:
        return None
    if type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            pass
    raise TrainingReadError("Supabase odds_history invalid ISO date in keyset row")


def _odds_row_key(row):
    """Validated full ordering key (superset of the primary key); match_date may be NULL."""
    key = tuple(row.get(k) for k in _ODDS_KEYS)
    _iso_date(key[0], nullable=True)
    _iso_date(key[1])
    if any(type(v) is not str for v in key[2:]):
        raise TrainingReadError("Supabase odds_history invalid cursor text key")
    return key


def _odds_pk_digest(key):
    """Table primary key (source, match_id, market, bookmaker, captured_date, selection)."""
    import hashlib
    pk = (key[2], key[3], key[4], key[5], key[1], key[6])
    return hashlib.blake2b(json.dumps(pk, ensure_ascii=False).encode(), digest_size=16).digest()


def _content_range_total(response):
    content_range = str(getattr(response, "headers", {}).get("content-range") or "")
    suffix = content_range.rsplit("/", 1)[-1] if "/" in content_range else ""
    return int(suffix) if suffix.isdigit() else None


def _fetch_odds_history_keyset(limit_total):
    """Same rows and order as OFFSET paging over _ODDS_ORDER, without OFFSET.

    Phase 1 pages non-NULL match_date rows (PostgreSQL ASC puts NULLs last),
    phase 2 the NULL match_date rows, each by keyset over the full unique
    order. A redundant match_date lower bound lets the existing
    (match_date, captured_date) index start at the cursor.

    Every page is proven: HTTP/JSON/size/projection (_training_rows), strict ISO
    dates, global primary-key uniqueness, date monotonicity (dates only; text
    order stays server-side), phase membership, and the end of a phase: a short
    page contradicting a numeric Content-Range total aborts; without a total a
    non-empty short page is confirmed by one narrow limit=1 probe after its last
    row that must be empty. Any failure aborts with no partial input. The row
    cap is unchanged and stops without a probe.
    """
    if not SUPABASE_URL or not SUPABASE_KEY:
        return []
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"}
    select = _ODDS_SELECT + ",captured_date,source,match_id"
    rows, seen_pk = [], set()

    def request(phase, cursor, page_limit):
        params = {"select": select, "order": _ODDS_ORDER, "limit": page_limit}
        if phase == "not_null":
            keys = _ODDS_KEYS
            params["match_date"] = "not.is.null" if cursor is None else f"gte.{cursor['match_date']}"
        else:
            keys = _ODDS_KEYS[1:]
            params["match_date"] = "is.null"
            if cursor is not None:
                params["captured_date"] = f"gte.{cursor['captured_date']}"
        if cursor is not None:
            params["or"] = _odds_cursor_filter(cursor, keys)
        r = requests.get(f"{SUPABASE_URL}/rest/v1/odds_history", headers=headers, params=params, timeout=45)
        return r, _training_rows(r, "odds_history", page_limit, select=select)

    for phase in ("not_null", "null"):
        cursor, last_dates = None, None
        while len(rows) < limit_total:
            page_limit = min(1000, limit_total - len(rows))
            where = f"{phase} after {len(rows)} rows"
            try:
                r, batch = request(phase, cursor, page_limit)
                page_keys = []
                for row in batch:
                    key = _odds_row_key(row)
                    if (key[0] is None) != (phase == "null"):
                        raise TrainingReadError("Supabase odds_history row outside keyset phase")
                    dates = (_iso_date(key[0], nullable=True), _iso_date(key[1]))
                    if phase == "not_null":
                        monotone = last_dates is None or dates >= last_dates
                    else:
                        monotone = last_dates is None or dates[1] >= last_dates[1]
                    if not monotone:
                        raise TrainingReadError("Supabase odds_history keyset date order regressed")
                    last_dates = dates
                    digest = _odds_pk_digest(key)
                    if digest in seen_pk:
                        raise TrainingReadError("Supabase odds_history duplicate primary key across pages")
                    seen_pk.add(digest)
                    page_keys.append(key)
                total = _content_range_total(r)
                short = len(batch) < page_limit
                if short and total is not None and total > len(batch):
                    raise TrainingReadError("Supabase odds_history short page contradicts Content-Range")
                if short and batch and total is None:
                    probe_cursor = dict(zip(_ODDS_KEYS, page_keys[-1]))
                    probe_response, probe = request(phase, probe_cursor, 1)
                    probe_total = _content_range_total(probe_response)
                    if probe or (probe_total is not None and probe_total != 0):
                        raise TrainingReadError("Supabase odds_history short page is not the proven end")
            except TrainingReadError:
                raise
            except Exception as exc:
                raise TrainingReadError(f"Supabase odds_history keyset page failed ({where}); no partial input") from exc
            rows.extend(batch)
            if short:
                break
            cursor = dict(zip(_ODDS_KEYS, page_keys[-1]))
        if len(rows) >= limit_total:
            break
    if limit_total > 0 and len(rows) == limit_total:
        print(f"   ⚠️ Supabase odds_history: intentional training row cap {limit_total} reached")
    # Return exactly the previously projected columns.
    wanted = _ODDS_SELECT.split(",")
    return [{k: row[k] for k in wanted} for row in rows]


def _load_odds_history(limit_total: int = 200000):
    print("📥 Lade Supabase odds_history (alle Bookies)...")
    # Only the seven columns the merge below reads; captured_date/source
    # still determine server ordering but are not needed in the payload. Ordered oldest-first, so the row cap must
    # stay above the table size or the NEWEST odds are silently dropped
    # (odds_history passed 250k rows in Oct 2026 once live sources landed).
    raw = _fetch_odds_history_keyset(limit_total)
    by_key = {}
    for row in raw:
        dt = _parse_match_date(row.get("match_date"))
        home, away = row.get("home_team"), row.get("away_team")
        odd = _to_float_or_none(row.get("odds"))
        if not dt or not home or not away or not odd:
            continue
        key = _match_key(dt, home, away)
        by_key.setdefault(key, []).append(row)
    print(f"   ✅ odds_history: {len(raw)} Rows / {len(by_key)} Matches")
    return by_key


def _merge_odds_into_match(row, odds_rows):
    if not odds_rows:
        return row
    buckets = {}
    for o in odds_rows:
        market = str(o.get("market") or "").lower()
        book = str(o.get("bookmaker") or "").lower()
        sel = str(o.get("selection") or "").lower()
        odd = _to_float_or_none(o.get("odds"))
        if odd:
            buckets.setdefault((market, sel), []).append((book, odd))

    def values(market_names, selections):
        vals = []
        for (market, sel), items in buckets.items():
            if any(m in market for m in market_names) and any(s == sel or s in sel for s in selections):
                vals.extend(items)
        return vals

    def consensus(items):
        nums = [v for _, v in items if v and v > 1]
        return statistics.median(nums) if nums else None

    def book(items, names):
        for name in names:
            vals = [v for b, v in items if name in b]
            if vals:
                return vals[-1]
        return None

    hv, dv, av = values(["1x2", "h2h", "match_odds"], ["home"]), values(["1x2", "h2h", "match_odds"], ["draw"]), values(["1x2", "h2h", "match_odds"], ["away"])
    ov, uv = values(["total", "over_under"], ["over_2_5", "over_2.5", "over"]), values(["total", "over_under"], ["under_2_5", "under_2.5", "under"])
    for k, v in {
        "odd_home": consensus(hv), "odd_draw": consensus(dv), "odd_away": consensus(av),
        "over25_odds": consensus(ov), "under25_odds": consensus(uv),
        "bet365_home": book(hv, ["bet365"]), "bet365_draw": book(dv, ["bet365"]), "bet365_away": book(av, ["bet365"]),
        "pinnacle_home": book(hv, ["pinnacle"]), "pinnacle_draw": book(dv, ["pinnacle"]), "pinnacle_away": book(av, ["pinnacle"]),
        "betfair_home": book(hv, ["betfair"]), "betfair_draw": book(dv, ["betfair"]), "betfair_away": book(av, ["betfair"]),
        "bet365_over25": book(ov, ["bet365"]), "bet365_under25": book(uv, ["bet365"]),
        "pinnacle_over25": book(ov, ["pinnacle"]), "pinnacle_under25": book(uv, ["pinnacle"]),
    }.items():
        if row.get(k) in (None, "") and v is not None:
            row[k] = v
    row["odds_source_count"] = len({str(o.get("bookmaker") or "") for o in odds_rows})
    return row


def _fuse_match_group(group):
    """Fuse fields from all sources instead of dropping useful duplicate-source columns."""
    group = list(group)
    group.sort(key=lambda r: (_row_stat_richness(r), _odds_richness(r)), reverse=True)
    out = dict(group[0])
    all_keys = set().union(*(r.keys() for r in group))
    for key in all_keys:
        _current = out.get(key)
        _missing = _current is None or _current == ""
        try:
            _missing = _missing or (isinstance(_current, float) and math.isnan(_current))
        except Exception:
            pass
        if _missing:
            for row in group[1:]:
                value = row.get(key)
                if value is not None and value != "":
                    try:
                        if isinstance(value, float) and math.isnan(value):
                            continue
                    except Exception:
                        pass
                    out[key] = value
                    break
    out["source_count"] = len({str(r.get("source") or "unknown") for r in group})
    out["sources"] = ",".join(sorted({str(r.get("source") or "unknown") for r in group}))[:1000]
    return out


def load_all_matches():
    """Lädt alle verfügbaren Spiele aus mehreren Quellen."""
    all_rows = []

    print("📥 ML-Quellen aktiv: openfootball GitHub, Football-Data.co.uk, martj42 GitHub, Supabase ml_tips, Supabase match_results, Supabase player_match_stats")
    print("   Hinweis: GitHub Registry ist Quellen-Metadaten. Trainiert wird mit geladenen Match-/Player-Daten aus diesen Quellen.")

    # ── 1. openfootball (JSON, mehrere Saisons) ────────────────────────────
    print("📥 Lade openfootball Daten...")
    for season in SEASONS:
        for code, league in OPENFOOTBALL_SOURCES:
            url = f"https://raw.githubusercontent.com/openfootball/football.json/master/{season}/{code}.json"
            try:
                r = requests.get(url, timeout=10)
                if not r.ok:
                    continue
                data = r.json()
                for match in data.get("matches", []):
                    score = match.get("score")
                    if not score:
                        continue
                    ft = score.get("ft", [])
                    ht = score.get("ht", [])
                    if len(ft) < 2:
                        continue
                    all_rows.append({
                        "date": match.get("date", ""),
                        "season": season,
                        "league": league,
                        "source": "openfootball/football.json",
                        "match_id": None,
                        "home": match.get("team1", "").replace(" FC", "").replace(" CF", "").strip(),
                        "away": match.get("team2", "").replace(" FC", "").replace(" CF", "").strip(),
                        "home_goals": int(ft[0]),
                        "away_goals": int(ft[1]),
                        "ht_home": int(ht[0]) if len(ht) >= 2 else None,
                        "ht_away": int(ht[1]) if len(ht) >= 2 else None,
                        "shots_home": None, "shots_away": None,
                        "corners_home": None, "corners_away": None,
                        "cards_home": None, "cards_away": None,
                    })
            except Exception as e:
                print(f"  ⚠️  openfootball {season} {league}: {e}")

    print(f"   ✅ openfootball: {len(all_rows)} Spiele")

    # ── 2. Football-Data.co.uk (CSV, mehr Features: Schüsse/Ecken/Karten) ──
    print("📥 Lade Football-Data.co.uk CSV-Daten...")
    fd_count = 0
    for season_str, league_code in [(s, lc) for s in FD_CO_UK_SEASONS for lc in FD_CO_UK_LEAGUES]:
        # Season-Format: "2021-22" → "2122"
        parts = season_str.split("-")
        fd_season = parts[0][-2:] + parts[1][-2:]
        url = f"https://www.football-data.co.uk/mmz4281/{fd_season}/{league_code}.csv"
        try:
            r = requests.get(url, timeout=12)
            if not r.ok or not r.text or len(r.text) < 100:
                continue
            import csv as _csv, io as _io
            reader = _csv.DictReader(_io.StringIO(r.text))
            for row in reader:
                try:
                    if not row.get("HomeTeam") or not row.get("FTHG"):
                        continue
                    _date = _parse_match_date(row.get("Date"))
                    _home = row.get("HomeTeam", "").strip()
                    _away = row.get("AwayTeam", "").strip()
                    if not _date or not _home or not _away:
                        continue
                    all_rows.append({
                        "date": _date,
                        "season": season_str,
                        "league": FD_CO_UK_LEAGUES[league_code],
                        "source": "football_data_co_uk",
                        "match_id": f"fd_{season_str}_{league_code}_{_norm_team(_home)}_{_norm_team(_away)}_{_date}",
                        "home": _home,
                        "away": _away,
                        "home_goals": _to_int_or_none(row.get("FTHG")),
                        "away_goals": _to_int_or_none(row.get("FTAG")),
                        "ht_home": _to_int_or_none(row.get("HTHG")),
                        "ht_away": _to_int_or_none(row.get("HTAG")),
                        "shots_home": _to_float_or_none(row.get("HS")),
                        "shots_away": _to_float_or_none(row.get("AS")),
                        "sot_home": _to_float_or_none(row.get("HST")),
                        "sot_away": _to_float_or_none(row.get("AST")),
                        "corners_home": _to_float_or_none(row.get("HC")),
                        "corners_away": _to_float_or_none(row.get("AC")),
                        "cards_home": _to_float_or_none(row.get("HY")),
                        "cards_away": _to_float_or_none(row.get("AY")),
                        # Bet365 + Pinnacle + Betfair/market consensus. All are pre-match odds.
                        "bet365_home": _to_float_or_none(row.get("B365CH") or row.get("B365H")),
                        "bet365_draw": _to_float_or_none(row.get("B365CD") or row.get("B365D")),
                        "bet365_away": _to_float_or_none(row.get("B365CA") or row.get("B365A")),
                        "pinnacle_home": _to_float_or_none(row.get("PSCH") or row.get("PSH") or row.get("PH")),
                        "pinnacle_draw": _to_float_or_none(row.get("PSCD") or row.get("PSD") or row.get("PD")),
                        "pinnacle_away": _to_float_or_none(row.get("PSCA") or row.get("PSA") or row.get("PA")),
                        "betfair_home": _to_float_or_none(row.get("BFEH") or row.get("BFH")),
                        "betfair_draw": _to_float_or_none(row.get("BFED") or row.get("BFD")),
                        "betfair_away": _to_float_or_none(row.get("BFEA") or row.get("BFA")),
                        "odd_home": _to_float_or_none(row.get("AvgH") or row.get("B365CH") or row.get("B365H") or row.get("PSH")),
                        "odd_draw": _to_float_or_none(row.get("AvgD") or row.get("B365CD") or row.get("B365D") or row.get("PSD")),
                        "odd_away": _to_float_or_none(row.get("AvgA") or row.get("B365CA") or row.get("B365A") or row.get("PSA")),
                        "over25_odds": _to_float_or_none(row.get("Avg>2.5") or row.get("B365>2.5") or row.get("P>2.5")),
                        "under25_odds": _to_float_or_none(row.get("Avg<2.5") or row.get("B365<2.5") or row.get("P<2.5")),
                        "bet365_over25": _to_float_or_none(row.get("B365>2.5")),
                        "bet365_under25": _to_float_or_none(row.get("B365<2.5")),
                        "pinnacle_over25": _to_float_or_none(row.get("P>2.5")),
                        "pinnacle_under25": _to_float_or_none(row.get("P<2.5")),
                    })
                    fd_count += 1
                except (ValueError, TypeError):
                    continue
        except Exception as e:
            print(f"  ⚠️  FD.co.uk {season_str} {league_code}: {str(e)[:50]}")

    print(f"   ✅ Football-Data.co.uk: {fd_count} Spiele (mit Schüssen/Ecken/Karten)")

    # ── 3. martj42 Länderspiele ────────────────────────────────────────────
    print("📥 Lade martj42 Länderspiele...")
    intl_count = 0
    try:
        r = requests.get(
            "https://raw.githubusercontent.com/martj42/international_results/master/results.csv",
            timeout=15,
        )
        if r.ok:
            import csv as _csv, io as _io
            reader = _csv.DictReader(_io.StringIO(r.text))
            for row in reader:
                try:
                    date_str = row.get("date", "")
                    if not date_str or date_str < "2010-01-01":
                        continue  # nur ab 2010 (neuere Fussball-Ära)
                    all_rows.append({
                        "date": date_str,
                        "season": date_str[:4],
                        "league": "International",
                        "source": "martj42/international_results",
                        "match_id": None,
                        "home": row.get("home_team", "").strip(),
                        "away": row.get("away_team", "").strip(),
                        "home_goals": int(row.get("home_score", 0) or 0),
                        "away_goals": int(row.get("away_score", 0) or 0),
                        "ht_home": None, "ht_away": None,
                        "shots_home": None, "shots_away": None,
                        "corners_home": None, "corners_away": None,
                        "cards_home": None, "cards_away": None,
                    })
                    intl_count += 1
                except (ValueError, TypeError):
                    continue
    except Exception as e:
        print(f"  ⚠️  martj42: {e}")
    print(f"   ✅ martj42: {intl_count} Länderspiele (ab 2010)")

    # ── 4. Supabase ml_tips (eigene Bot-Ergebnisse als Trainingsquelle) ────
    if SUPABASE_URL and SUPABASE_KEY:
        print("📥 Lade Supabase ml_tips (eigene Bot-Ergebnisse)...")
        supabase_count = 0
        try:
            tips = _load_settled_tip_rows()
            for tip in tips:
                try:
                    if not tip.get("actual_score") or not tip.get("result"):
                        continue
                    score_parts = tip["actual_score"].split("-")
                    if len(score_parts) != 2:
                        continue
                    all_rows.append({
                        "date": tip.get("date", ""),
                        "season": "bot",
                        "league": tip.get("league", "Bot"),
                        "home": tip.get("home_team", ""),
                        "away": tip.get("away_team", ""),
                        "home_goals": int(score_parts[0]),
                        "away_goals": int(score_parts[1]),
                        "ht_home": None, "ht_away": None,
                        "shots_home": None, "shots_away": None,
                        "corners_home": None, "corners_away": None,
                        "cards_home": None, "cards_away": None,
                    })
                    supabase_count += 1
                except Exception:
                    continue
        except TrainingReadError:
            raise
        except Exception as exc:
            raise TrainingReadError("Supabase ml_tips read failed") from exc
        print(f"   ✅ Supabase ml_tips: {supabase_count} eigene Spiele")

# ── 5. Supabase match_results (Result-Scraper/Source-Hub Output) ───────
    print("📥 Lade Supabase match_results...")
    mr_count = 0
    for row in _fetch_supabase_rows("match_results", select="source,match_date,home_team,away_team,home_score,away_score,ht_home,ht_away,league,event_id", order="match_date.asc,id.asc", limit_total=30000):
        norm = _normalize_result_row(row, "supabase_match_results")
        if norm:
            all_rows.append(norm)
            mr_count += 1
    print(f"   ✅ Supabase match_results: {mr_count} Spiele")

    # V34: Import-Harvester tables contain many more GitHub/Open-Source historical matches.
    all_rows.extend(_load_supabase_match_table("football_historical_matches", limit_total=150000))

    # Merge every bookmaker/source from odds_history into matching games.
    odds_by_key = _load_odds_history(limit_total=int(os.getenv("NETRATTLER_TRAIN_ODDS_LIMIT", "1000000")))
    for _row in all_rows:
        _dt = _parse_match_date(_row.get("date"))
        if _dt:
            _row["date"] = _dt
            _merge_odds_into_match(_row, odds_by_key.get(_match_key(_dt, _row.get("home"), _row.get("away")), []))

    # Sortieren nach Datum
    df = pd.DataFrame(all_rows)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date", "home", "away"]).sort_values("date").reset_index(drop=True)

    # Multi-source fusion: preserve stats/odds from every successful source.
    stat_cols = ["shots_home", "shots_away", "corners_home", "corners_away", "cards_home", "cards_away"]
    for _c in stat_cols:
        if _c not in df.columns:
            df[_c] = None
    if "source" not in df.columns:
        df["source"] = "unknown"
    df["_dedup_key"] = df.apply(lambda r: _match_key(r["date"].date().isoformat(), r["home"], r["away"]), axis=1)
    fused = []
    for _, _g in df.groupby("_dedup_key", sort=False):
        fused.append(_fuse_match_group(_g.drop(columns=["_dedup_key"]).to_dict("records")))
    df = pd.DataFrame(fused)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.sort_values("date").reset_index(drop=True)

    print("   📊 Stat-Abdeckung nach Dedup:",
          "shots", int(pd.to_numeric(df.get("shots_home"), errors="coerce").notna().sum()),
          "corners", int(pd.to_numeric(df.get("corners_home"), errors="coerce").notna().sum()),
          "cards", int(pd.to_numeric(df.get("cards_home"), errors="coerce").notna().sum()))

    print(f"\n✅ TOTAL: {len(df)} Spiele aus {df['league'].nunique()} Ligen, {df['date'].dt.year.nunique()} Jahre")
    print(f"   Datum: {df['date'].min().date()} bis {df['date'].max().date()}")
    return df


# ═══════════════════════════════════════════════════════════════════════════════
# 2. ELO-RATINGS ROLLEND BERECHNEN
# ═══════════════════════════════════════════════════════════════════════════════

def compute_elo_ratings(df):
    """
    Berechnet Elo-Ratings für jeden Eintrag NACH dem Spiel, 
    sodass Features vor-dem-Spiel sauber sind (kein Data-Leakage).
    """
    ratings = {}  # {team_key: elo}

    elo_before_home = []
    elo_before_away = []

    for _, row in df.iterrows():
        h = row["home"]
        a = row["away"]

        r_h = ratings.get(h, ELO_BASE)
        r_a = ratings.get(a, ELO_BASE)

        elo_before_home.append(r_h)
        elo_before_away.append(r_a)

        # Update nach Spiel
        h_adj = r_h + ELO_HOME_ADV
        exp_h = 1 / (1 + 10 ** ((r_a - h_adj) / 400))
        actual_h = 1.0 if row["home_goals"] > row["away_goals"] else (
            0.5 if row["home_goals"] == row["away_goals"] else 0.0
        )
        margin_mult = 1.0 + (abs(row["home_goals"] - row["away_goals"]) - 1) * 0.15 \
            if abs(row["home_goals"] - row["away_goals"]) > 1 else 1.0
        delta = ELO_K * margin_mult * (actual_h - exp_h)

        ratings[h] = r_h + delta
        ratings[a] = r_a - delta

    df = df.copy()
    df["elo_home"] = elo_before_home
    df["elo_away"] = elo_before_away
    df["elo_diff"] = df["elo_home"] - df["elo_away"]
    df["elo_home"] = pd.to_numeric(df["elo_home"], errors="coerce")
    df["elo_away"] = pd.to_numeric(df["elo_away"], errors="coerce")
    df["elo_diff"] = pd.to_numeric(df["elo_diff"], errors="coerce")
    return df


# ═══════════════════════════════════════════════════════════════════════════════
# 3. FORM-FEATURES (rollend, kein Data-Leakage)
# ═══════════════════════════════════════════════════════════════════════════════

def compute_form_features(df, n=10):
    """
    Rolling Form-Features pro Team (aus vergangenen Spielen):
    BTTS-Rate, Over2.5-Rate, Ø Tore erzielt/kassiert
    """
    df = df.copy()
    df["btts"] = ((df["home_goals"] > 0) & (df["away_goals"] > 0)).astype(int)
    df["over25"] = ((df["home_goals"] + df["away_goals"]) > 2).astype(int)
    df["total_goals"] = df["home_goals"] + df["away_goals"]
    # Halbzeitstand unbekannt (martj42, Bot-Tipps, ...) ist NICHT 0:0 -> Target/Feature = NaN
    _ht_h = pd.to_numeric(df["ht_home"], errors="coerce")
    _ht_a = pd.to_numeric(df["ht_away"], errors="coerce")
    _ht_known = _ht_h.notna() & _ht_a.notna()
    df["ht_known"] = _ht_known.astype(int)
    df["btts_ht"] = np.where(_ht_known, ((_ht_h > 0) & (_ht_a > 0)).astype(int), np.nan)
    df["over15_ht"] = np.where(_ht_known, ((_ht_h + _ht_a) > 1).astype(int), np.nan)

    # V31: weitere Channel-Targets für Training
    df["over15"] = ((df["home_goals"] + df["away_goals"]) > 1).astype(int)
    df["over35"] = ((df["home_goals"] + df["away_goals"]) > 3).astype(int)
    df["btts_over25"] = ((df["btts"] == 1) & (df["over25"] == 1)).astype(int)
    df["home_win"] = (df["home_goals"] > df["away_goals"]).astype(int)
    df["draw"] = (df["home_goals"] == df["away_goals"]).astype(int)
    df["away_win"] = (df["away_goals"] > df["home_goals"]).astype(int)

    # Corners/Cards nur trainieren, wenn echte Football-Data.co.uk Werte vorhanden sind.
    # Bei openfootball/martj42 bleiben diese Targets NaN und werden im Training sauber gedroppt.
    corners_total = pd.to_numeric(df.get("corners_home"), errors="coerce") + pd.to_numeric(df.get("corners_away"), errors="coerce")
    cards_total = pd.to_numeric(df.get("cards_home"), errors="coerce") + pd.to_numeric(df.get("cards_away"), errors="coerce")
    df["corners_over85"] = np.where(corners_total.notna(), (corners_total > 8).astype(int), np.nan)
    df["corners_over95"] = np.where(corners_total.notna(), (corners_total > 9).astype(int), np.nan)
    df["cards_over25"] = np.where(cards_total.notna(), (cards_total > 2).astype(int), np.nan)
    df["cards_over35"] = np.where(cards_total.notna(), (cards_total > 3).astype(int), np.nan)

    # V32 TRAIN-ALL: alle Match-/Kanal-Targets, die aus den vorhandenen Daten ableitbar sind.
    total_goals = pd.to_numeric(df["home_goals"], errors="coerce") + pd.to_numeric(df["away_goals"], errors="coerce")
    home_goals = pd.to_numeric(df["home_goals"], errors="coerce")
    away_goals = pd.to_numeric(df["away_goals"], errors="coerce")
    ht_goals = pd.to_numeric(df["ht_home"], errors="coerce") + pd.to_numeric(df["ht_away"], errors="coerce")
    shots_total = pd.to_numeric(df.get("shots_home"), errors="coerce") + pd.to_numeric(df.get("shots_away"), errors="coerce")

    df["over05"] = (total_goals > 0).astype(int)
    df["over45"] = (total_goals > 4).astype(int)
    df["under25"] = (total_goals < 3).astype(int)
    df["under35"] = (total_goals < 4).astype(int)
    df["btts_no"] = (df["btts"] == 0).astype(int)

    df["home_over05"] = (home_goals > 0).astype(int)
    df["home_over15"] = (home_goals > 1).astype(int)
    df["home_over25"] = (home_goals > 2).astype(int)
    df["away_over05"] = (away_goals > 0).astype(int)
    df["away_over15"] = (away_goals > 1).astype(int)
    df["away_over25"] = (away_goals > 2).astype(int)
    df["home_clean_sheet"] = (away_goals == 0).astype(int)
    df["away_clean_sheet"] = (home_goals == 0).astype(int)

    df["home_or_draw"] = ((df["home_win"] == 1) | (df["draw"] == 1)).astype(int)
    df["away_or_draw"] = ((df["away_win"] == 1) | (df["draw"] == 1)).astype(int)
    df["home_or_away"] = ((df["home_win"] == 1) | (df["away_win"] == 1)).astype(int)

    df["over05_ht"] = np.where(_ht_known, (ht_goals > 0).astype(int), np.nan)
    df["under15_ht"] = np.where(_ht_known, (ht_goals < 2).astype(int), np.nan)
    df["home_win_ht"] = np.where(_ht_known, (_ht_h > _ht_a).astype(int), np.nan)
    df["draw_ht"] = np.where(_ht_known, (_ht_h == _ht_a).astype(int), np.nan)
    df["away_win_ht"] = np.where(_ht_known, (_ht_a > _ht_h).astype(int), np.nan)

    for line in [65, 75, 85, 95, 105, 115]:
        col = f"corners_over{line}"
        df[col] = np.where(corners_total.notna(), (corners_total > (line / 10.0)).astype(int), np.nan)

    for line in [15, 25, 35, 45, 55]:
        col = f"cards_over{line}"
        df[col] = np.where(cards_total.notna(), (cards_total > (line / 10.0)).astype(int), np.nan)

    for line in [185, 205, 225, 245, 265, 285]:
        col = f"shots_over{line}"
        df[col] = np.where(shots_total.notna(), (shots_total > (line / 10.0)).astype(int), np.nan)

    # Team-History aufbauen {team: [list of match dicts]}
    team_history = {}

    feat_btts_h, feat_btts_a = [], []
    feat_o25_h, feat_o25_a = [], []
    feat_goals_scored_h, feat_goals_scored_a = [], []
    feat_goals_conceded_h, feat_goals_conceded_a = [], []
    feat_btts_ht_h, feat_btts_ht_a = [], []
    feat_o15ht_h, feat_o15ht_a = [], []

    for _, row in df.iterrows():
        home, away = row["home"], row["away"]

        def _get_stats(team, is_home_team):
            hist = team_history.get(team, [])
            if not hist:
                return [0.5, 0.5, 1.35, 1.15, 0.4, 0.4]
            last = hist[-n:]
            if is_home_team:
                scored = [m["home_goals"] for m in last if m["is_home"]] + \
                         [m["away_goals"] for m in last if not m["is_home"]]
                conceded = [m["away_goals"] for m in last if m["is_home"]] + \
                           [m["home_goals"] for m in last if not m["is_home"]]
            else:
                scored = [m["home_goals"] for m in last if m["is_home"]] + \
                         [m["away_goals"] for m in last if not m["is_home"]]
                conceded = [m["away_goals"] for m in last if m["is_home"]] + \
                           [m["home_goals"] for m in last if not m["is_home"]]

            btts_r = sum(m["btts"] for m in last) / len(last)
            o25_r = sum(m["over25"] for m in last) / len(last)
            avg_s = sum(scored) / len(scored) if scored else 1.2
            avg_c = sum(conceded) / len(conceded) if conceded else 1.2
            _bh = [m["btts_ht"] for m in last if m["btts_ht"] == m["btts_ht"]]   # NaN = HT unbekannt
            _oh = [m["over15_ht"] for m in last if m["over15_ht"] == m["over15_ht"]]
            btts_ht_r = sum(_bh) / len(_bh) if _bh else 0.4
            o15ht_r = sum(_oh) / len(_oh) if _oh else 0.4
            return [btts_r, o25_r, avg_s, avg_c, btts_ht_r, o15ht_r]

        sh = _get_stats(home, True)
        sa = _get_stats(away, False)

        feat_btts_h.append(sh[0])
        feat_o25_h.append(sh[1])
        feat_goals_scored_h.append(sh[2])
        feat_goals_conceded_h.append(sh[3])
        feat_btts_ht_h.append(sh[4])
        feat_o15ht_h.append(sh[5])

        feat_btts_a.append(sa[0])
        feat_o25_a.append(sa[1])
        feat_goals_scored_a.append(sa[2])
        feat_goals_conceded_a.append(sa[3])
        feat_btts_ht_a.append(sa[4])
        feat_o15ht_a.append(sa[5])

        # Update History
        match_info = {
            "is_home": True,
            "home_goals": row["home_goals"],
            "away_goals": row["away_goals"],
            "btts": row["btts"],
            "over25": row["over25"],
            "btts_ht": row["btts_ht"],
            "over15_ht": row["over15_ht"],
        }
        team_history.setdefault(home, []).append(match_info)
        away_info = {**match_info, "is_home": False}
        team_history.setdefault(away, []).append(away_info)

    df["btts_rate_home"] = feat_btts_h
    df["btts_rate_away"] = feat_btts_a
    df["o25_rate_home"] = feat_o25_h
    df["o25_rate_away"] = feat_o25_a
    df["avg_scored_home"] = feat_goals_scored_h
    df["avg_scored_away"] = feat_goals_scored_a
    df["avg_conceded_home"] = feat_goals_conceded_h
    df["avg_conceded_away"] = feat_goals_conceded_a
    df["btts_ht_rate_home"] = feat_btts_ht_h
    df["btts_ht_rate_away"] = feat_btts_ht_a
    df["o15ht_rate_home"] = feat_o15ht_h
    df["o15ht_rate_away"] = feat_o15ht_a

    # Kombinierte Features
    df["btts_rate_combined"] = (df["btts_rate_home"] + df["btts_rate_away"]) / 2
    df["o25_rate_combined"] = (df["o25_rate_home"] + df["o25_rate_away"]) / 2
    df["exp_goals"] = df["avg_scored_home"] + df["avg_scored_away"]
    df["avg_conceded_combined"] = (df["avg_conceded_home"] + df["avg_conceded_away"]) / 2

    # ── Rolling Schüsse/Ecken/Karten (aus football-data.co.uk) ────────────
    # Nur wo Daten vorhanden (sonst 0 = neutral)
    shot_avg_h, shot_avg_a = [], []
    corner_avg_h, corner_avg_a = [], []
    card_avg_h, card_avg_a = [], []
    team_shots = {}
    team_corners = {}
    team_cards = {}

    for _, row in df.iterrows():
        home, away = row["home"], row["away"]

        def _avg(store, team, default):
            hist = store.get(team, [])[-10:]
            return sum(hist) / len(hist) if hist else default

        shot_avg_h.append(_avg(team_shots, home, 11.0))
        shot_avg_a.append(_avg(team_shots, away, 10.0))
        corner_avg_h.append(_avg(team_corners, home, 5.0))
        corner_avg_a.append(_avg(team_corners, away, 4.5))
        card_avg_h.append(_avg(team_cards, home, 1.5))
        card_avg_a.append(_avg(team_cards, away, 1.5))

        # Update mit echten Werten wenn vorhanden
        if row.get("shots_home") is not None and row["shots_home"] > 0:
            team_shots.setdefault(home, []).append(row["shots_home"])
            team_shots.setdefault(away, []).append(row["shots_away"])
        if row.get("corners_home") is not None and row["corners_home"] > 0:
            team_corners.setdefault(home, []).append(row["corners_home"])
            team_corners.setdefault(away, []).append(row["corners_away"])
        if row.get("cards_home") is not None:
            team_cards.setdefault(home, []).append(row["cards_home"])
            team_cards.setdefault(away, []).append(row["cards_away"])

    df["avg_shots_home"] = shot_avg_h
    df["avg_shots_away"] = shot_avg_a
    df["avg_corners_home"] = corner_avg_h
    df["avg_corners_away"] = corner_avg_a
    df["avg_cards_home"] = card_avg_h
    df["avg_cards_away"] = card_avg_a
    df["total_shots_exp"] = df["avg_shots_home"] + df["avg_shots_away"]
    df["total_corners_exp"] = df["avg_corners_home"] + df["avg_corners_away"]
    df["total_cards_exp"] = df["avg_cards_home"] + df["avg_cards_away"]

    # ── Form-Punkte (W=3/D=1/L=0 — aus bestehendem Feature-Engineering-Code) ──
    form_pts_home = []
    form_pts_away = []
    streak_win_home = []
    streak_win_away = []

    # Nochmal über History iterieren für Punkte-Features (getrennt, sauber)
    team_results = {}
    for _, row in df.iterrows():
        home, away = row["home"], row["away"]

        def _form_pts(team, last_k=5):
            hist = team_results.get(team, [])[-last_k:]
            pts = sum(3 if r == "W" else 1 if r == "D" else 0 for r in hist)
            return pts / 15.0  # max 15 Punkte (5 Siege) → normiert auf 0-1

        def _streak(team):
            hist = team_results.get(team, [])
            streak = 0
            for r in reversed(hist):
                if r == "W":
                    streak += 1
                else:
                    break
            return min(streak / 5.0, 1.0)  # normiert

        form_pts_home.append(_form_pts(home))
        form_pts_away.append(_form_pts(away))
        streak_win_home.append(_streak(home))
        streak_win_away.append(_streak(away))

        # Ergebnis für dieses Spiel speichern
        if row["home_goals"] > row["away_goals"]:
            team_results.setdefault(home, []).append("W")
            team_results.setdefault(away, []).append("L")
        elif row["home_goals"] < row["away_goals"]:
            team_results.setdefault(home, []).append("L")
            team_results.setdefault(away, []).append("W")
        else:
            team_results.setdefault(home, []).append("D")
            team_results.setdefault(away, []).append("D")

    df["form_pts_home"] = form_pts_home
    df["form_pts_away"] = form_pts_away
    df["form_pts_diff"] = df["form_pts_home"] - df["form_pts_away"]
    df["streak_win_home"] = streak_win_home
    df["streak_win_away"] = streak_win_away

    # ── H2H Features aus Match-History ──
    h2h_history = {}
    h2h_btts = []
    h2h_avg_goals = []
    h2h_matches = []

    for _, row in df.iterrows():
        h, a = row["home"], row["away"]
        key = tuple(sorted([h, a]))
        hist = h2h_history.get(key, [])

        if hist:
            h2h_btts.append(sum(m["btts"] for m in hist) / len(hist))
            h2h_avg_goals.append(sum(m["goals"] for m in hist) / len(hist))
            h2h_matches.append(min(len(hist) / 10.0, 1.0))
        else:
            h2h_btts.append(0.5)      # Prior: 50% wenn keine H2H-Daten
            h2h_avg_goals.append(2.5)
            h2h_matches.append(0.0)

        h2h_history.setdefault(key, []).append({
            "btts": int(row["home_goals"] > 0 and row["away_goals"] > 0),
            "goals": row["home_goals"] + row["away_goals"],
        })

    df["h2h_btts_rate"] = h2h_btts
    df["h2h_avg_goals"] = h2h_avg_goals
    df["h2h_matches_norm"] = h2h_matches

    # 🆕 Erzwinge numerischen Dtype für alle Feature-Spalten — verhindert
    # dass gemischte Quellen (int/None/string) eine Spalte zu 'object' machen,
    # was dropna()/XGBoost unvorhersehbar verhalten lassen kann.
    _numeric_cols = [
        "btts_rate_home", "btts_rate_away", "o25_rate_home", "o25_rate_away",
        "avg_scored_home", "avg_scored_away", "avg_conceded_home", "avg_conceded_away",
        "btts_ht_rate_home", "btts_ht_rate_away", "o15ht_rate_home", "o15ht_rate_away",
        "btts_rate_combined", "o25_rate_combined", "exp_goals", "avg_conceded_combined",
        "avg_shots_home", "avg_shots_away", "avg_corners_home", "avg_corners_away",
        "avg_cards_home", "avg_cards_away", "total_shots_exp", "total_corners_exp",
        "total_cards_exp", "form_pts_home", "form_pts_away", "form_pts_diff",
        "streak_win_home", "streak_win_away", "h2h_btts_rate", "h2h_avg_goals",
        "h2h_matches_norm",
    ]
    for col in _numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # 🆕 Shots/Ecken/Karten mit 0 füllen (openfootball/martj42 haben None → 0 = neutral/unbekannt)
    # So werden alle 33.000+ Spiele genutzt statt nur die 148 mit FD.co.uk-Daten
    for col in ["avg_shots_home", "avg_shots_away", "total_shots_exp",
                "avg_corners_home", "avg_corners_away", "total_corners_exp",
                "avg_cards_home", "avg_cards_away", "total_cards_exp"]:
        if col in df.columns:
            df[col] = df[col].fillna(0.0)

    return df



def add_market_odds_features(df):
    """Pre-match bookmaker consensus features. Missing odds use neutral priors plus availability flags."""
    for col in [
        "odd_home", "odd_draw", "odd_away", "over25_odds", "under25_odds",
        "bet365_home", "bet365_draw", "bet365_away", "pinnacle_home", "pinnacle_draw", "pinnacle_away",
        "betfair_home", "betfair_draw", "betfair_away", "bet365_over25", "bet365_under25",
        "pinnacle_over25", "pinnacle_under25", "source_count", "odds_source_count",
    ]:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")

    def implied(series):
        return np.where(series > 1.0, 1.0 / series, np.nan)

    home_p, draw_p, away_p = implied(df["odd_home"]), implied(df["odd_draw"]), implied(df["odd_away"])
    total = home_p + draw_p + away_p
    df["odds_available_1x2"] = np.where(np.isfinite(total), 1.0, 0.0)
    df["market_margin_1x2"] = np.where(np.isfinite(total), total - 1.0, 0.0)
    df["market_home_prob"] = np.where(np.isfinite(total) & (total > 0), home_p / total, 1/3)
    df["market_draw_prob"] = np.where(np.isfinite(total) & (total > 0), draw_p / total, 1/3)
    df["market_away_prob"] = np.where(np.isfinite(total) & (total > 0), away_p / total, 1/3)

    over_p, under_p = implied(df["over25_odds"]), implied(df["under25_odds"])
    total_ou = over_p + under_p
    df["odds_available_ou25"] = np.where(np.isfinite(total_ou), 1.0, 0.0)
    df["market_over25_prob"] = np.where(np.isfinite(total_ou) & (total_ou > 0), over_p / total_ou, 0.5)
    df["market_under25_prob"] = np.where(np.isfinite(total_ou) & (total_ou > 0), under_p / total_ou, 0.5)

    # Sharp/soft deltas: Pinnacle and Bet365 compared with consensus.
    for side in ["home", "draw", "away"]:
        consensus = pd.to_numeric(df[f"odd_{side}"], errors="coerce")
        for book in ["pinnacle", "bet365", "betfair"]:
            b = pd.to_numeric(df[f"{book}_{side}"], errors="coerce")
            df[f"{book}_{side}_delta"] = np.where(
                (b > 1) & (consensus > 1), (1 / b) - (1 / consensus), 0.0
            )

    df["source_count_norm"] = pd.to_numeric(df["source_count"], errors="coerce").fillna(1).clip(1, 10) / 10.0
    df["odds_source_count_norm"] = pd.to_numeric(df["odds_source_count"], errors="coerce").fillna(0).clip(0, 20) / 20.0
    # Match runtime's coverage definition: only past rolling averages, not
    # the availability of this fixture's eventual box score.
    stat_present = sum(pd.to_numeric(df.get(c, pd.Series(0.0, index=df.index)), errors="coerce").gt(0).astype(int)
                       for c in ["avg_shots_home", "avg_shots_away", "avg_corners_home",
                                 "avg_corners_away", "avg_cards_home", "avg_cards_away"])
    df["stat_coverage"] = stat_present / 6.0
    return df


# ═══════════════════════════════════════════════════════════════════════════════
# 4A. ROBUSTE KALIBRIERUNG — kein Crash bei einseitigen CV-Folds
# ═══════════════════════════════════════════════════════════════════════════════

def _ordered_fixture_days(fixture_dates, n_rows):
    """UTC calendar days in existing chronological row order, else no split."""
    if fixture_dates is None:
        return None
    try:
        days = pd.DatetimeIndex(pd.to_datetime(fixture_dates, errors="coerce", utc=True)).normalize()
    except (TypeError, ValueError):
        return None
    if len(days) != n_rows or days.hasnans or not days.is_monotonic_increasing:
        return None
    return days


def _day_calibration_cv(y, fixture_dates, n_splits):
    """Expanding-window CV; entire fixture days remain on exactly one side.
    Keep only folds with both target classes in fit and calibration. With fewer
    than two valid folds, calibration is disabled rather than shuffling time.
    """
    y_arr = np.asarray(y)
    days = _ordered_fixture_days(fixture_dates, len(y_arr))
    if days is None:
        return []
    unique_days = days.unique()
    if len(unique_days) < n_splits + 1:
        return []
    blocks = np.array_split(np.arange(len(unique_days)), n_splits + 1)
    valid = []
    for block in blocks[1:]:
        cutoff = unique_days[block[0]]
        last = unique_days[block[-1]]
        fit = np.flatnonzero(days < cutoff)
        calibrate = np.flatnonzero((days >= cutoff) & (days <= last))
        if (len(np.unique(y_arr[fit])) == 2
                and len(np.unique(y_arr[calibrate])) == 2):
            valid.append((fit, calibrate))
    return valid if len(valid) >= 2 else []


def _day_holdout_split(fixture_dates, n_rows, frac=0.8):
    """Approximate row fraction, moved to beginning of the boundary fixture day."""
    days = _ordered_fixture_days(fixture_dates, n_rows)
    if days is None or not 0 < frac < 1 or n_rows < 2:
        return None
    target = max(1, min(n_rows - 1, int(n_rows * frac)))
    split = int(days.searchsorted(days[target], side="left"))  # index/scalar share datetime resolution
    return split if 0 < split < n_rows else None


def _safe_fit_classifier(base_model, X, y, model_name, prefer_calibration=True, fixture_dates=None):
    """Calibrate only on strictly later fixture days; fall back without calibration."""
    y_arr = np.asarray(y).astype(int)
    classes, counts = np.unique(y_arr, return_counts=True)
    if len(classes) < 2:
        raise ValueError(f"{model_name}: only one class in target")

    minority = int(counts.min())
    if (not prefer_calibration) or minority < 2:
        print(f"   ⚠️ Calibration AUS: Minderheitsklasse nur {minority} Samples")
        base_model.fit(X, y_arr)
        return base_model

    try:
        requested_folds = max(2, min(3, int(os.getenv("NETRATTLER_CALIBRATION_FOLDS", "2"))))
    except Exception:
        requested_folds = 2
    n_splits = max(2, min(requested_folds, minority))
    cv = _day_calibration_cv(y_arr, fixture_dates, n_splits)
    if not cv:
        print(f"   ⚠️ Calibration AUS: {model_name}: keine zwei zeitlich getrennten Folds mit beiden Klassen")
        base_model.fit(X, y_arr)
        return base_model

    try:
        # Explicit ensemble avoids cross_val_predict, which requires every row
        # to be in a test fold (impossible for the initial historical fit block).
        calibrated = CalibratedClassifierCV(base_model, method="sigmoid", cv=cv, ensemble=True)
        calibrated.fit(X, y_arr)
        return calibrated
    except Exception as e:
        print(f"   ⚠️ Calibration-Fallback für {model_name}: {str(e)[:120]}")
        base_model.fit(X, y_arr)
        return base_model


def _safe_auc(y_true, proba):
    try:
        if len(np.unique(y_true)) < 2:
            return 0.5
        return roc_auc_score(y_true, proba)
    except Exception:
        return 0.5


# ═══════════════════════════════════════════════════════════════════════════════
# 4. MODELL TRAINIEREN
# ═══════════════════════════════════════════════════════════════════════════════

# IMPORTANT: keep this exactly aligned with btts_bot._ML_FEATURE_COLS.
# Runtime now reproduces the same team/stat/market context and the model registry
# rejects stale signatures before inference.
FEATURE_COLS = [
    'elo_home', 'elo_away', 'elo_diff',
    'btts_rate_home', 'btts_rate_away', 'btts_rate_combined',
    'o25_rate_home', 'o25_rate_away', 'o25_rate_combined',
    'avg_scored_home', 'avg_scored_away', 'avg_conceded_home',
    'avg_conceded_away', 'exp_goals', 'avg_conceded_combined',
    'btts_ht_rate_home', 'btts_ht_rate_away', 'o15ht_rate_home',
    'o15ht_rate_away', 'form_pts_home', 'form_pts_away',
    'form_pts_diff', 'streak_win_home', 'streak_win_away',
    'h2h_btts_rate', 'h2h_avg_goals', 'h2h_matches_norm',
    'avg_shots_home', 'avg_shots_away', 'total_shots_exp',
    'avg_corners_home', 'avg_corners_away', 'total_corners_exp',
    'avg_cards_home', 'avg_cards_away', 'total_cards_exp',
    'source_count_norm', 'stat_coverage', 'odds_source_count_norm',
    'odds_available_1x2', 'market_margin_1x2', 'market_home_prob',
    'market_draw_prob', 'market_away_prob', 'odds_available_ou25',
    'market_over25_prob', 'market_under25_prob', 'pinnacle_home_delta',
    'pinnacle_draw_delta', 'pinnacle_away_delta', 'bet365_home_delta',
    'bet365_draw_delta', 'bet365_away_delta', 'betfair_home_delta',
    'betfair_draw_delta', 'betfair_away_delta',
]


def _honest_holdout(base_model, X, y, model_name, frac=0.8, fixture_dates=None):
    """Separate chronological day-disjoint holdout; no evaluation day used to fit.
    Returns (brier, auc, n_eval). Production fitting happens afterwards.
    Feature provenance is a separate requirement; this protects split chronology.
    """
    from sklearn.base import clone
    split = _day_holdout_split(fixture_dates, len(X), frac)
    if split is None:
        print(f"   ⚠️ Holdout-Eval AUS: {model_name}: keine eindeutige Tagesgrenze")
        return None, None, 0
    X_tr, y_tr, X_ev, y_ev = X[:split], y[:split], X[split:], y[split:]
    if len(X_ev) < 20 or len(np.unique(y_tr)) < 2:
        return None, None, len(X_ev)
    try:
        days = _ordered_fixture_days(fixture_dates, len(X))
        ev_model = _safe_fit_classifier(clone(base_model), X_tr, y_tr, model_name + "_holdout",
                                        fixture_dates=days[:split])
        proba = ev_model.predict_proba(X_ev)[:, 1]
        return float(brier_score_loss(y_ev, proba)), float(_safe_auc(y_ev, proba)), len(X_ev)
    except Exception as exc:
        print(f"   ⚠️ Holdout-Eval fehlgeschlagen für {model_name}: {str(exc)[:120]}")
        return None, None, len(X_ev)


def _valid_temporal_evaluation(split, brier, auc, n_eval):
    """An unavailable holdout is not an observed low-skill model."""
    return (split is not None and n_eval >= 20
            and all(type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1
                    for value in (brier, auc)))


def _skill_meta(brier, auc, y_eval_rate):
    base = float(y_eval_rate) * (1.0 - float(y_eval_rate))
    return {
        "base_brier": round(base, 4),
        "no_skill": bool(brier is None or brier >= base * 0.995),
        "eval": "temporal_holdout_20pct",
        "holdout_partition": "fixture_day",
    }


def train_model(df, target_col, model_name):
    """Trainiert XGBoost-Klassifikator mit Time-Series-CV und Kalibrierung."""
    # 🆕 Diagnostik VOR dropna — zeigt welche Spalte das Problem verursacht
    print(f"\n{'='*60}")
    print(f"🧠 Trainiere Modell: {model_name}")
    print(f"   Rohdaten: {len(df)} Zeilen")

    nan_report = []
    for col in FEATURE_COLS + [target_col]:
        if col not in df.columns:
            nan_report.append(f"   ❌ FEHLENDE SPALTE: {col}")
            continue
        n_nan = df[col].isna().sum()
        if n_nan > 0:
            pct = round(n_nan / len(df) * 100, 1)
            nan_report.append(f"   ⚠️  {col}: {n_nan} NaN ({pct}%)")

    if nan_report:
        print(f"   📋 NaN-Diagnose ({len(nan_report)} betroffene Spalten):")
        for line in nan_report[:15]:  # Max 15 Zeilen zeigen
            print(line)

    df_clean = df.dropna(subset=FEATURE_COLS + [target_col])
    print(f"   Nach dropna: {len(df_clean)} Zeilen (von {len(df)})")

    # 🆕 Schutz: iloc-Cut proportional statt fix 200 (verhindert leeres df bei kleinen Datensätzen)
    cut = min(200, max(0, len(df_clean) // 20))
    df_clean = df_clean.iloc[cut:].reset_index(drop=True)
    print(f"   Nach iloc[{cut}:]: {len(df_clean)} Zeilen")

    X = df_clean[FEATURE_COLS].values
    y = df_clean[target_col].values

    # 🆕 Abbruch mit klarer Meldung statt Crash, wenn zu wenig Daten
    if len(X) < 50:
        print(f"   ❌ ÜBERSPRINGE {model_name}: nur {len(X)} Datensätze (min. 50 nötig)")
        print(f"   → Prüfe NaN-Diagnose oben um die Ursache zu finden")
        return None, {
            "model_name": model_name,
            "skipped": True,
            "reason": f"only {len(X)} samples after cleaning",
            "trained_at": datetime.now(timezone.utc).isoformat(),
        }

    if y.mean() == 0 or y.mean() == 1:
        print(f"   ❌ ÜBERSPRINGE {model_name}: keine Varianz im Target ({y.mean():.0%} positiv)")
        return None, {
            "model_name": model_name,
            "skipped": True,
            "reason": "no variance in target",
            "trained_at": datetime.now(timezone.utc).isoformat(),
        }

    print(f"   Datensätze: {len(X)}, Positiv-Rate: {y.mean():.1%}")

    # XGBoost-Parameter
    base_model = xgb.XGBClassifier(
        n_estimators=int(os.getenv("NETRATTLER_XGB_ESTIMATORS", "200")),
        tree_method="hist",
        max_depth=4,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        min_child_weight=10,
        eval_metric="logloss",
        random_state=42,
        n_jobs=-1,
    )

    # Keep the final fixture-day holdout separate from every calibration fold.
    fixture_dates = df_clean["date"].values if "date" in df_clean.columns else None
    split = _day_holdout_split(fixture_dates, len(X))
    brier, auc, n_eval = _honest_holdout(base_model, X, y, model_name, fixture_dates=fixture_dates)
    if not _valid_temporal_evaluation(split, brier, auc, n_eval):
        return None, {"model_name": model_name, "skipped": True,
                      "reason": "no valid temporal holdout", "holdout_samples": n_eval}
    calibrated = _safe_fit_classifier(base_model, X, y, model_name, fixture_dates=fixture_dates)
    eval_rate = float(np.mean(y[split:]))
    skill = _skill_meta(brier, auc, eval_rate)
    print(f"   ✅ Holdout Brier: {brier:.4f} vs Basis {skill['base_brier']:.4f} | AUC {auc:.4f} | n={n_eval}")
    if skill["no_skill"]:
        print(f"   ⚠️ {model_name}: kein Mehrwert gegenüber Basisrate — Laufzeit nutzt Fallback")

    return calibrated, {
        "model_name": model_name,
        "feature_cols": FEATURE_COLS,
        "brier_score": round(brier, 4),
        "roc_auc": round(auc, 4),
        **skill,
        "training_samples": len(X),
        "holdout_samples": n_eval,
        "positive_rate": round(eval_rate, 3),
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_fingerprint": _TRAINING_FINGERPRINT or None,
        "model_family": "match",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 5. IN SUPABASE SPEICHERN
# ═══════════════════════════════════════════════════════════════════════════════

def _existing_model_meta(model_name):
    try:
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/ml_models",
            headers={"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"},
            params={"select": "meta", "model_name": f"eq.{model_name}", "limit": "1"},
            timeout=20,
        )
        rows = _training_rows(r, "ml_models", 1, select="meta")
        if not rows:
            return None
        m = rows[0].get("meta")
        return json.loads(m) if isinstance(m, str) else (m or None)
    except TrainingReadError:
        raise
    except Exception as exc:
        raise TrainingReadError("Supabase ml_models metadata read failed") from exc


def _keep_existing_model(meta, existing=None):
    """True = altes Modell behalten (neues hat keinen Mehrwert, altes schon)."""
    if os.getenv("NETRATTLER_ALLOW_NO_SKILL_OVERWRITE", "0") == "1":
        return False
    if not meta.get("no_skill"):
        return False
    old = existing if existing is not None else _existing_model_meta(meta.get("model_name", ""))
    return bool(old) and old.get("no_skill") is False


def save_model_to_supabase(model, meta):
    """Serialisiert Modell via pickle + base64 und speichert in Supabase."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("⚠️  Kein Supabase-Zugang — Modell lokal gespeichert als Fallback")
        with open(f"{meta['model_name']}.pkl", "wb") as f:
            pickle.dump({"model": model, "meta": meta, "feature_cols": FEATURE_COLS}, f)
        return

    # Schutz bei taeglichem Training: ein neues Modell ohne Mehrwert darf ein
    # gespeichertes Modell mit Mehrwert nicht ueberschreiben.
    if _keep_existing_model(meta):
        print(f"   ⏭️ {meta['model_name']}: neues Modell ohne Mehrwert — bestehendes Modell bleibt aktiv")
        return

    buf = io.BytesIO()
    pickle.dump({"model": model, "meta": meta, "feature_cols": FEATURE_COLS}, buf)
    model_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    payload = {
        "model_name": meta["model_name"],
        "model_data": model_b64,
        "meta": json.dumps(meta),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    # 🆕 UPSERT via ?on_conflict=model_name (verhindert 409 bei wiederholtem Training)
    r = requests.post(
        f"{SUPABASE_URL}/rest/v1/ml_models",
        headers=headers,
        params={"on_conflict": "model_name"},
        json=payload,
        timeout=30,
    )
    if r.ok:
        size_kb = len(model_b64) / 1024
        print(f"   ✅ {meta['model_name']} in Supabase gespeichert/aktualisiert ({size_kb:.0f} KB)")

    else:
        raise TrainingReadError(f"Supabase ml_models HTTP {r.status_code}; model not persisted")

    # Additive V37 registry: feature signature + metrics + dataset fingerprint.
    try:
        from netrattler_model_registry_v37 import register_model
        if register_model(meta, storage_table="ml_models", status="active"):
            print(f"   🧾 Registry aktualisiert: {meta['model_name']}")
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
# 6. PLAYER-PROP TRAINING — TRAIN ALL
# ═══════════════════════════════════════════════════════════════════════════════

PLAYER_STAT_ALIASES = {
    "shots_on_target": "sot",
    "sot": "sot",
    "shots": "shots",
    "goals": "goals",
    "assists": "assists",
    "passes": "passes",
    "tackles": "tackles",
    "tackles_committed": "tackles",
    "fouls_committed": "fouls_committed",
    "fouls_won": "fouls_won",
    "fouls_received": "fouls_won",
    "cards": "cards",
    "yellow_cards": "cards",
    "red_cards": "cards",
    "corners": "corners",
    "minutes": "minutes",
}

PLAYER_FEATURE_COLS = [
    "games_prior", "avg_minutes", "avg_shots", "avg_sot", "avg_goals", "avg_assists",
    "avg_passes", "avg_tackles", "avg_fouls_committed", "avg_fouls_won",
    "avg_cards", "avg_corners", "avg_source_count",
    # 🎭 Rollen-Kontext (Favorit vs. Außenseiter) — der Bot lernt die Spielzustand-Rolle:
    "elo_diff", "opponent_elo", "is_home", "is_favorite",
]


def _safe_rest_get(table, params, page_size=1000, max_pages=60, recent_day_keys=()):
    """Return a complete read or an explicitly bounded newest complete-day slice.

    None means the read failed (never reuse partial rows). A player slice has
    deterministic date-descending keyset pagination with the table's native
    unique keys ascending. If the budget ends on a full page, remove the
    entire oldest observed day, whose remaining rows may not have been read.
    This bounds transfers without claiming a transactional DB snapshot.
    """
    if not SUPABASE_URL or not SUPABASE_KEY:
        print(f"   ⚠️ {table}: Supabase-Zugang fehlt")
        return None
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
    }
    rows = []
    seen = set()
    last = None

    def filter_value(value):
        # PostgREST quoted filter literals protect parentheses, commas and quotes.
        if type(value) is int:
            return str(value)
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("missing native paging identity")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    for page in range(max_pages):
        p = dict(params)
        p["limit"] = page_size
        if recent_day_keys:
            p["order"] = "match_date.desc," + ",".join(k + ".asc" for k in recent_day_keys)
            p["match_date"] = "not.is.null"
            if last is not None:
                day, *prior_keys = last
                terms = ["match_date.lt." + day]
                prefix = ["match_date.eq." + day]
                for key, value in zip(recent_day_keys, prior_keys):
                    literal = filter_value(value)
                    terms.append("and(" + ",".join(prefix + [key + ".gt." + literal]) + ")")
                    prefix.append(key + ".eq." + literal)
                p["or"] = "(" + ",".join(terms) + ")"
        else:
            p["offset"] = page * page_size
        try:
            r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=headers, params=p, timeout=45)
            if r.status_code == 402:
                raise TrainingReadError(f"Supabase {table} HTTP 402; stop training")
            if not r.ok:
                print(f"   ⚠️ {table} GET {r.status_code}: {r.text[:300]} — Lesefehler, keine Teilmenge")
                return None
            batch = r.json()
            if not isinstance(batch, list) or any(not isinstance(row, dict) for row in batch) or len(batch) > page_size:
                raise ValueError("unexpected page response")
            if recent_day_keys:
                for row in batch:
                    day = row.get("match_date")
                    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                        raise ValueError("missing or invalid fixture date")
                    datetime.strptime(day, "%Y-%m-%d")
                    native = tuple(row.get(k) for k in recent_day_keys)
                    for value in native:
                        filter_value(value)
                    if native in seen or (last is not None and day > last[0]):
                        raise ValueError("duplicate paging identity or unordered fixture dates")
                    seen.add(native)
                    last = (day, *native)
            rows.extend(batch)
            if len(batch) < page_size:
                if recent_day_keys:
                    print(f"   ✅ {table}: vollstaendiger datierter Lesebereich {len(rows)} Zeilen")
                return rows
        except TrainingReadError:
            raise
        except Exception as e:
            print(f"   ⚠️ {table} GET exception: {e} — Lesefehler, keine Teilmenge")
            return None
    if recent_day_keys and rows:
        boundary = rows[-1]["match_date"]
        kept = [row for row in rows if row["match_date"] > boundary]
        print(f"   ⚠️ {table}: Leselimit {max_pages} Seiten; juengster kompletter Tagesbereich "
              f"{len(kept)} Zeilen, Grenztag {boundary} verworfen ({len(rows)-len(kept)} Zeilen)")
        return kept if kept else None
    print(f"   ⚠️ {table}: Leselimit {max_pages} Seiten; keine unvollstaendige Historie")
    return None


def load_player_prop_training_frame():
    """Lädt player_match_stats und baut spielerbasierte Rolling-Features."""
    print("\n📥 Lade Player-Stats für Player-Prop Training...")
    select_cols = ",".join([
        "source", "event_id", "match_date", "league", "team", "player_id", "player_name",
        "stat_name", "stat_value", "minutes", "shots", "sot", "goals", "assists",
        "passes", "tackles", "fouls_committed", "fouls_won", "cards", "corners",
        "home_team", "away_team", "opponent", "home_away", "team_name", "id",
    ])
    # Bevorzugt: schlanke L20-Tabelle player_game_log (1 Zeile je Spieler+Spiel).
    raw = []
    _src_table = "player_game_log"
    raw = _safe_rest_get(
        "player_game_log",
        {"select": "source,event_id,player_key,match_date,league,team,player_id,player_name,minutes,shots,sot,"
                   "goals,assists,passes,tackles,fouls_committed,fouls_won,yellow_cards,"
                   "home_team,away_team"},
        page_size=1000,
        max_pages=120,
        recent_day_keys=("player_key", "event_id"),
    )
    if raw is None:
        print("   ⚠️ player_game_log nicht vollstaendig lesbar; kein Player-Prop Training")
        return pd.DataFrame()
    if raw:
        for _r in raw:
            _r["cards"] = _r.pop("yellow_cards", None)
    else:
        _src_table = "player_match_stats"
        raw = _safe_rest_get(
            "player_match_stats",
            {"select": select_cols},
            page_size=1000,
            max_pages=60,
            recent_day_keys=("id",),
        )
    if not raw:
        print("   ⚠️ Keine Player-Stats gefunden")
        return pd.DataFrame()

    dfp = pd.DataFrame(raw)
    print(f"   ✅ {_src_table} geladen: {len(dfp)} Rows")

    # Basis-Keys
    for c in ["source", "event_id", "match_date", "league", "team", "player_id", "player_name"]:
        if c not in dfp.columns:
            dfp[c] = None
    dfp["player_key"] = dfp["player_id"].fillna("").astype(str)
    dfp.loc[dfp["player_key"].eq(""), "player_key"] = dfp["player_name"].fillna("").astype(str)

    # Wide columns normalisieren
    stat_cols = ["minutes", "shots", "sot", "goals", "assists", "passes", "tackles",
                 "fouls_committed", "fouls_won", "cards", "corners"]
    for c in stat_cols:
        if c not in dfp.columns:
            dfp[c] = np.nan
        dfp[c] = pd.to_numeric(dfp[c], errors="coerce")
    if _src_table == "player_match_stats":
        # Historical wide rows defaulted omitted corners to 0. A wide
        # value alone cannot prove this statistic was actually observed.
        dfp["corners"] = np.nan

    # stat_name/stat_value rows in wide cols mappen
    if "stat_name" in dfp.columns and "stat_value" in dfp.columns:
        tmp = dfp[["event_id", "match_date", "league", "team", "player_key", "player_name", "stat_name", "stat_value"]].copy()
        tmp["stat_norm"] = tmp["stat_name"].astype(str).str.lower().map(PLAYER_STAT_ALIASES)
        # Preserve explicit corner observations (including measured zero),
        # but never turn a malformed value or a conflicting count into one.
        corner_bool = tmp["stat_norm"].eq("corners") & tmp["stat_value"].map(
            lambda value: isinstance(value, (bool, np.bool_)))
        tmp["stat_value"] = pd.to_numeric(tmp["stat_value"], errors="coerce")
        tmp.loc[corner_bool, "stat_value"] = np.nan
        tmp = tmp[tmp["stat_norm"].notna()]
        corner_mask = tmp["stat_norm"].eq("corners")
        if corner_mask.any():
            corners = tmp[corner_mask].copy()
            valid = (corners["stat_value"].notna() & np.isfinite(corners["stat_value"])
                     & (corners["stat_value"] >= 0) & (corners["stat_value"] % 1 == 0))
            corners.loc[~valid, "stat_value"] = np.nan
            corner_keys = ["event_id", "match_date", "league", "team", "player_key",
                           "player_name", "stat_norm"]
            corners = corners.groupby(corner_keys, dropna=False)["stat_value"].agg(
                ["min", "max", "count", "size"]).reset_index()
            corners = corners[(corners["min"] == corners["max"])
                              & (corners["count"] == corners["size"])]
            corners = corners.rename(columns={"min": "stat_value"}).drop(
                columns=["max", "count", "size"])
            tmp = pd.concat([tmp[~corner_mask], corners], ignore_index=True)
        if not tmp.empty:
            piv = tmp.pivot_table(
                index=["event_id", "match_date", "league", "team", "player_key", "player_name"],
                columns="stat_norm",
                values="stat_value",
                aggfunc="sum",
            ).reset_index()
            for c in stat_cols:
                if c not in piv.columns:
                    piv[c] = np.nan
        else:
            piv = pd.DataFrame(columns=["event_id", "match_date", "league", "team", "player_key", "player_name"] + stat_cols)
    else:
        piv = pd.DataFrame(columns=["event_id", "match_date", "league", "team", "player_key", "player_name"] + stat_cols)

    # Wide rows aggregieren und mit Pivot kombinieren
    wide = dfp.groupby(["event_id", "match_date", "league", "team", "player_key", "player_name"], dropna=False)[stat_cols].max().reset_index()
    combined = pd.concat([wide, piv], ignore_index=True, sort=False)
    if combined.empty:
        return pd.DataFrame()

    combined = combined.groupby(["event_id", "match_date", "league", "team", "player_key", "player_name"], dropna=False)[stat_cols].max().reset_index()
    source_counts = dfp.groupby(["event_id", "player_key"], dropna=False)["source"].nunique().rename("source_count").reset_index()
    combined = combined.merge(source_counts, on=["event_id", "player_key"], how="left")
    combined["source_count"] = pd.to_numeric(combined["source_count"], errors="coerce").fillna(1.0)
    combined["match_date"] = pd.to_datetime(combined["match_date"], errors="coerce")
    combined = combined.dropna(subset=["match_date", "player_key"]).sort_values(["player_key", "match_date"])

    # Which stats a source actually reported. Missing must NOT become a 0-label
    # (e.g. ESPN reports no tackles/passes -> those rows would teach "0 tackles").
    for c in stat_cols:
        combined[f"{c}__reported"] = pd.to_numeric(combined[c], errors="coerce").notna()
    # Missing Stats: 0, Minuten unbekannt: Median/0
    for c in stat_cols:
        combined[c] = pd.to_numeric(combined[c], errors="coerce").fillna(0.0)

    # 🎭 Rollen-Kontext-Lookups (Favorit/Außenseiter) — vor der Rolling-Schleife
    def _nt(s):
        if s is None or pd.isna(s):
            return ""
        t = unicodedata.normalize("NFKD", str(s).lower().strip())
        t = "".join(c for c in t if not unicodedata.combining(c))
        return re.sub(r"[^a-z0-9]", "", t)
    # Rating dates are day resolution. Never use same-day or later ratings,
    # nor a median derived from future teams. Resolve conflicts fail-closed.
    from bisect import bisect_left
    _elo_by_day = {}
    neutral_absent_elo = False
    try:
        _erows = _safe_rest_get("team_elo_history",
            {"select": "team_name,elo,rating_date", "order": "rating_date.desc"},
            page_size=1000, max_pages=25)
        if _erows is None:
            print("   ⚠️ Elo-Historie nicht vollstaendig lesbar; nur neutraler Kontext")
        for _er in (_erows or []):
            _tn = _nt(_er.get("team_name"))
            _day = _er.get("rating_date")
            _value = _er.get("elo")
            if not _tn or not isinstance(_day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", _day):
                continue
            try:
                datetime.strptime(_day, "%Y-%m-%d")
                if isinstance(_value, bool):
                    continue
                _rating = float(_value)
                if not math.isfinite(_rating) or _rating <= 0:
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            _elo_by_day.setdefault(_tn, {}).setdefault(_day, set()).add(_rating)
        # Only a completed read/explicit unavailable return and no valid dated
        # rows can prove the neutral convention used by this training frame.
        neutral_absent_elo = not _elo_by_day and (_erows is None or isinstance(_erows, list))
    except TrainingReadError:
        raise
    except Exception:
        _elo_by_day = {}
    _elo_map = {team: (sorted(days), days) for team, days in _elo_by_day.items()}

    def _asof_elo(team, match_day):
        entry = _elo_map.get(team)
        if not entry:
            return float(ELO_BASE)
        dates, ratings = entry
        index = bisect_left(dates, match_day) - 1
        if index < 0:
            return float(ELO_BASE)
        values = ratings[dates[index]]
        return next(iter(values)) if len(values) == 1 else float(ELO_BASE)

    def _event_key(row):
        ev = row.get("event_id")
        day = _parse_match_date(row.get("match_date"))
        league = row.get("league")
        if ev is None or pd.isna(ev) or not str(ev).strip() or day is None:
            return None
        return (str(ev), day, "" if league is None or pd.isna(league) else str(league))

    _event_observations = {}
    for _, _r in dfp.iterrows():
        _key = _event_key(_r)
        _hn, _an = _nt(_r.get("home_team")), _nt(_r.get("away_team"))
        if _key is not None and (_hn or _an):
            _event_observations.setdefault(_key, set()).add((_hn, _an))
    _event_teams = {}
    for _key, _pairs in _event_observations.items():
        _complete = {(h, a) for h, a in _pairs if h and a and h != a}
        if len(_complete) != 1:
            continue
        _hn, _an = next(iter(_complete))
        # A partial or duplicated observation must not contradict the only
        # complete ordered fixture. Resolve conflicting records as unknown.
        if all((not h or h == _hn) and (not a or a == _an) for h, a in _pairs):
            _event_teams[_key] = (_hn, _an)

    # Rolling Features pro Spieler, strikt nur Vergangenheit
    rows = []
    hist = {}
    pending_key = None
    pending_history = []
    for _, row in combined.iterrows():
        pk = str(row["player_key"])
        day_key = (pk, row["match_date"].date())
        # Fixture histories have date, not a reliably ordered kickoff time.
        # All appearances for one player on a day see identical earlier-day
        # history. Do not learn from a same-day game of unknown ordering.
        if day_key != pending_key:
            if pending_key is not None:
                hist.setdefault(pending_key[0], []).extend(pending_history)
            pending_key = day_key
            pending_history = []
        h = hist.get(pk, [])
        feat = dict(row)
        feat["games_prior"] = len(h)

        def avg_stat(stat, default=0.0):
            vals = [x.get(stat) for x in h[-8:]]
            vals = [v for v in vals if v is not None and not (isinstance(v, float) and math.isnan(v))]
            if not vals:
                return default
            return float(np.mean(vals))

        for stat in stat_cols:
            feat[f"avg_{stat}"] = avg_stat(stat, 0.0)
        feat["avg_source_count"] = avg_stat("source_count", 1.0)

        # 🎭 Rollen-Kontext-Features: Favorit/Außenseiter aus Elo-Differenz
        _team = row.get("team") or ""
        _hn, _an = _event_teams.get(_event_key(row), ("", ""))
        _tn = _nt(_team)
        if _tn and _hn and _an and _hn != _an and _tn in (_hn, _an):
            _is_home = 1.0 if _tn == _hn else 0.0
            _opp = _an if _is_home else _hn
            _match_day = row["match_date"].date().isoformat()
            _team_elo = _asof_elo(_tn, _match_day)
            _opp_elo = _asof_elo(_opp, _match_day)
            feat["elo_diff"] = _team_elo - _opp_elo
            feat["opponent_elo"] = _opp_elo
            feat["is_home"] = _is_home
            feat["is_favorite"] = 1.0 if (_team_elo - _opp_elo + (65 if _is_home else -65)) > 0 else 0.0
        else:
            # Unknown side is neither away nor favorite/underdog. Keep a
            # neutral numeric feature without inventing an opponent or role.
            feat["elo_diff"] = 0.0
            feat["opponent_elo"] = float(ELO_BASE)
            feat["is_home"] = 0.5
            feat["is_favorite"] = 0.5

        rows.append(feat)
        pending_history.append({**{s: (float(row.get(s, 0.0)) if bool(row.get(f"{s}__reported", True)) else None)
                                            for s in stat_cols}, "source_count": float(row.get("source_count", 1.0))})

    out = pd.DataFrame(rows)
    for c in PLAYER_FEATURE_COLS:
        if c not in out.columns:
            out[c] = 0.0
        out[c] = pd.to_numeric(out[c], errors="coerce").fillna(0.0)

    if "match_date" in out.columns:
        out = out.sort_values("match_date", kind="stable").reset_index(drop=True)  # chronological for the holdout
    if neutral_absent_elo:
        out.attrs["elo_context"] = "neutral_absent"
    print(f"   ✅ Player-Prop Trainingsframe: {len(out)} Spieler-Matches")
    return out


def train_player_prop_model(dfp, stat, line, model_name):
    if dfp.empty or stat not in dfp.columns:
        print(f"   ⏭️ {model_name}: keine Daten für {stat}")
        return None, {"model_name": model_name, "skipped": True, "reason": f"no data for {stat}", "trained_at": datetime.now(timezone.utc).isoformat()}

    d = dfp.copy()
    rep = f"{stat}__reported"
    if rep in d.columns:
        d = d[d[rep].astype(bool)]
    d["target"] = (pd.to_numeric(d[stat], errors="coerce").fillna(0.0) > line).astype(int)
    d = d.dropna(subset=PLAYER_FEATURE_COLS + ["target"])
    d = d[d["games_prior"] >= 1].reset_index(drop=True)

    print(f"\n{'='*60}")
    print(f"🎯 Trainiere Player-Prop Modell: {model_name}")
    print(f"   Daten: {len(d)} | Target: {stat} > {line}")

    if len(d) < 80:
        print(f"   ⏭️ zu wenig Daten")
        return None, {"model_name": model_name, "skipped": True, "reason": f"only {len(d)} samples", "trained_at": datetime.now(timezone.utc).isoformat()}
    if d["target"].nunique() < 2:
        print(f"   ⏭️ keine Varianz")
        return None, {"model_name": model_name, "skipped": True, "reason": "no target variance", "trained_at": datetime.now(timezone.utc).isoformat()}

    X = d[PLAYER_FEATURE_COLS].values
    y = d["target"].values
    print(f"   Positiv-Rate: {y.mean():.1%}")

    base_model = xgb.XGBClassifier(
        n_estimators=int(os.getenv("NETRATTLER_PLAYER_XGB_ESTIMATORS", "160")),
        tree_method="hist",
        max_depth=3,
        learning_rate=0.05,
        subsample=0.85,
        colsample_bytree=0.85,
        min_child_weight=8,
        eval_metric="logloss",
        random_state=42,
        n_jobs=-1,
    )
    fixture_dates = d["match_date"].values if "match_date" in d.columns else None
    split = _day_holdout_split(fixture_dates, len(X))
    brier, auc, n_eval = _honest_holdout(base_model, X, y, model_name, fixture_dates=fixture_dates)
    if not _valid_temporal_evaluation(split, brier, auc, n_eval):
        return None, {"model_name": model_name, "skipped": True,
                      "reason": "no valid temporal holdout", "holdout_samples": n_eval}
    calibrated = _safe_fit_classifier(base_model, X, y, model_name, fixture_dates=fixture_dates)
    eval_rate = float(np.mean(y[split:]))
    skill = _skill_meta(brier, auc, eval_rate)
    print(f"   ✅ Holdout Brier: {brier:.4f} vs Basis {skill['base_brier']:.4f} | AUC {auc:.4f} | n={n_eval}")

    meta = {
        "model_name": model_name,
        "feature_cols": PLAYER_FEATURE_COLS,
        "model_family": "player_prop",
        "stat": stat,
        "line": line,
        "brier_score": round(float(brier), 4),
        "roc_auc": round(float(auc), 4),
        **skill,
        "training_samples": int(len(X)),
        "holdout_samples": n_eval,
        "positive_rate": round(eval_rate, 3),
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "training_fingerprint": _TRAINING_FINGERPRINT or None,
    }
    # Metadata applies to this exact fitted subset, not other models or
    # historical registry rows. Verify all actual feature values first.
    if (dfp.attrs.get("elo_context") == "neutral_absent"
            and (d["elo_diff"] == 0.0).all() and (d["opponent_elo"] == ELO_BASE).all()
            and d["is_home"].isin((0.0, 0.5, 1.0)).all()
            and (d["is_favorite"] == d["is_home"]).all()):
        meta["elo_context"] = "neutral_absent"
    return calibrated, meta


def train_all_player_prop_models():
    dfp = load_player_prop_training_frame()
    prop_targets = [
        ("shots", 0.5, "player_shots_over05_model"),
        ("shots", 1.5, "player_shots_over15_model"),
        ("shots", 2.5, "player_shots_over25_model"),
        ("sot", 0.5, "player_sot_over05_model"),
        ("sot", 1.5, "player_sot_over15_model"),
        ("goals", 0.5, "player_goal_over05_model"),
        ("assists", 0.5, "player_assist_over05_model"),
        ("passes", 24.5, "player_passes_over245_model"),
        ("passes", 34.5, "player_passes_over345_model"),
        ("passes", 44.5, "player_passes_over445_model"),
        ("tackles", 0.5, "player_tackles_over05_model"),
        ("tackles", 1.5, "player_tackles_over15_model"),
        ("fouls_committed", 0.5, "player_fouls_committed_over05_model"),
        ("fouls_committed", 1.5, "player_fouls_committed_over15_model"),
        ("fouls_won", 0.5, "player_fouls_won_over05_model"),
        ("fouls_won", 1.5, "player_fouls_won_over15_model"),
        ("cards", 0.5, "player_card_over05_model"),
        ("corners", 0.5, "player_corners_over05_model"),
    ]

    metas = {}
    for stat, line, model_name in prop_targets:
        model, meta = train_player_prop_model(dfp, stat, line, model_name)
        metas[model_name] = meta
        if model is not None:
            save_model_to_supabase(model, meta)
        else:
            print(f"   ⏭️ {model_name} übersprungen: {meta.get('reason')}")
    return metas


# ═══════════════════════════════════════════════════════════════════════════════
# 7. HAUPTPROGRAMM
# ═══════════════════════════════════════════════════════════════════════════════

def main():
    global _INPUT_STATE_FINGERPRINT, _INPUT_STATE_SAMPLES, _TRAINING_FINGERPRINT, _TRAINING_STATE_SAMPLES
    print("🧠 NETRATTLER ML-Training startet — TRAIN ALL SOURCES + ODDS V34...")
    print(f"   Zeitstempel: {datetime.now(timezone.utc).isoformat()}")

    # V37 stage-1 retraining guard: skip even the expensive history/source load when
    # normalized Supabase input state is unchanged. Configured failed reads abort.
    _quick_train, _quick_reason, _INPUT_STATE_FINGERPRINT, _INPUT_STATE_SAMPLES = _quick_input_guard()
    _FORCE = os.getenv("NETRATTLER_FORCE_RETRAIN", "0") == "1"
    if _FORCE:
        _quick_train, _quick_reason = True, "forced"
    print(f"🧾 Input Guard: {_quick_reason} | fingerprint={_INPUT_STATE_FINGERPRINT or 'n/a'}")
    if not _quick_train:
        print("✅ Input-Tabellen unverändert — kompletter Trainingslauf übersprungen.")
        raise SystemExit(0)

    # Daten laden
    df = load_all_matches()

    # V37 stage-2 retraining guard: after normalization, expensive feature+XGB
    # work is skipped when no meaningful new training state exists.
    global_guard = _training_guard(df)
    _do_train, _guard_reason, _TRAINING_FINGERPRINT, _TRAINING_STATE_SAMPLES = global_guard
    if _FORCE:
        _do_train, _guard_reason = True, "forced"
    print(f"🧾 Retrain Guard: {_guard_reason} | fingerprint={_TRAINING_FINGERPRINT or 'n/a'}")
    if not _do_train:
        print("✅ Trainingsdaten unverändert/zu wenig neu — teures Retraining übersprungen.")
        raise SystemExit(0)

    # Features berechnen
    print("\n📊 Berechne Elo-Ratings...")
    df = compute_elo_ratings(df)
    print("📊 Berechne Form-Features...")
    df = compute_form_features(df)
    print("📊 Berechne Multi-Source- und Bookmaker-Features...")
    df = add_market_odds_features(df)

    # Targets definieren
    targets = {
        # BTTS / Goals
        "btts_model": "btts",
        "btts_no_model": "btts_no",
        "over05_model": "over05",
        "over15_model": "over15",
        "over25_model": "over25",
        "over35_model": "over35",
        "over45_model": "over45",
        "under25_model": "under25",
        "under35_model": "under35",

        # Team Goals / Clean Sheet
        "home_over05_model": "home_over05",
        "home_over15_model": "home_over15",
        "home_over25_model": "home_over25",
        "away_over05_model": "away_over05",
        "away_over15_model": "away_over15",
        "away_over25_model": "away_over25",
        "home_clean_sheet_model": "home_clean_sheet",
        "away_clean_sheet_model": "away_clean_sheet",

        # 1X2 / Double Chance
        "home_win_model": "home_win",
        "draw_model": "draw",
        "away_win_model": "away_win",
        "home_or_draw_model": "home_or_draw",
        "away_or_draw_model": "away_or_draw",
        "home_or_away_model": "home_or_away",

        # Combos
        "btts_over25_combo_model": "btts_over25",

        # Half Time — alles, was als Kanal aktiv ist: BTTS HT + Over 1.5 HT
        "btts_ht_model": "btts_ht",
        "over15_ht_model": "over15_ht",

        # Corners
        "corners_over65_model": "corners_over65",
        "corners_over75_model": "corners_over75",
        "corners_over85_model": "corners_over85",
        "corners_over95_model": "corners_over95",
        "corners_over105_model": "corners_over105",
        "corners_over115_model": "corners_over115",

        # Cards
        "cards_over15_model": "cards_over15",
        "cards_over25_model": "cards_over25",
        "cards_over35_model": "cards_over35",
        "cards_over45_model": "cards_over45",
        "cards_over55_model": "cards_over55",

        # Team Shots total
        "shots_over185_model": "shots_over185",
        "shots_over205_model": "shots_over205",
        "shots_over225_model": "shots_over225",
        "shots_over245_model": "shots_over245",
        "shots_over265_model": "shots_over265",
        "shots_over285_model": "shots_over285",
    }

    all_meta = {}
    for model_name, target_col in targets.items():
        try:
            model, meta = train_model(df, target_col, model_name)
            if model is None:
                print(f"   ⏭️  {model_name} übersprungen: {meta.get('reason', 'unbekannt')}")
                all_meta[model_name] = meta
                continue
            save_model_to_supabase(model, meta)
            all_meta[model_name] = meta
        except TrainingReadError:
            raise
        except Exception as e:
            print(f"   ⚠️ {model_name} Fehler, Training läuft weiter: {str(e)[:250]}")
            all_meta[model_name] = {
                "model_name": model_name,
                "target_col": target_col,
                "skipped": True,
                "reason": str(e)[:500],
                "trained_at": datetime.now(timezone.utc).isoformat(),
            }

    # Player Props trainieren wir ebenfalls: alles, was aus player_match_stats ableitbar ist.
    try:
        player_prop_meta = train_all_player_prop_models()
        all_meta.update(player_prop_meta)
    except TrainingReadError:
        raise
    except Exception as e:
        print(f"   ⚠️ Player-Prop Training Fehler, Match-Modelle bleiben gespeichert: {str(e)[:250]}")
        all_meta["player_props_training"] = {
            "model_name": "player_props_training",
            "skipped": True,
            "reason": str(e)[:500],
            "trained_at": datetime.now(timezone.utc).isoformat(),
        }

    try:
        from netrattler_model_registry_v37 import save_training_state
        save_training_state(
            "all_models", _TRAINING_FINGERPRINT, _TRAINING_STATE_SAMPLES,
            metadata={"models": len(all_meta), "completed_at": datetime.now(timezone.utc).isoformat()},
        )
        if _INPUT_STATE_FINGERPRINT:
            save_training_state(
                "input_probe", _INPUT_STATE_FINGERPRINT, _INPUT_STATE_SAMPLES,
                metadata={"models": len(all_meta), "completed_at": datetime.now(timezone.utc).isoformat()},
            )
    except Exception:
        pass

    print("\n" + "="*60)
    print("✅ Training abgeschlossen!")
    for name, meta in all_meta.items():
        if isinstance(meta, dict) and meta.get("skipped"):
            print(f"   {name}: ÜBERSPRUNGEN ({meta.get('reason')})")
        elif isinstance(meta, dict):
            print(f"   {name}: AUC={meta.get('roc_auc')}, Brier={meta.get('brier_score')}")
        else:
            print(f"   {name}: meta nicht lesbar")


if __name__ == "__main__":
    main()
