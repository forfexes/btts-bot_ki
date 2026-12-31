"""Coverage watchdog (idea from Prop Hunter): detect silent loss of sources/markets.
Read-only. Writes diag probe 'coverage_watchdog'; Telegram alert only to TELEGRAM_GROUP_ALERTS and only
when something expected is missing."""
import os
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": KEY, "Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
EXPECTED_SOURCES = {"kambi": 6, "bwin": 6, "1xbet_platform": 6, "altenar_platform": 6, "matchbook": 12, "smarkets": 12}  # max age h
EXPECTED_MARKETS = ("1x2", "btts", "totals_2_5")


def stale_sources(latest: Dict[str, str], now: datetime) -> List[str]:
    bad = []
    for src, max_h in EXPECTED_SOURCES.items():
        ts = latest.get(src)
        if not ts:
            bad.append(f"{src}: no rows")
            continue
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            bad.append(f"{src}: bad timestamp")
            continue
        age = (now - dt).total_seconds() / 3600
        if age > max_h:
            bad.append(f"{src}: {age:.0f}h old (>{max_h}h)")
    return bad


def missing_markets(counts: Dict[str, Optional[int]]) -> List[str]:
    return [m for m in EXPECTED_MARKETS if counts.get(m) == 0]


def _get(path: str, **params) -> Tuple[Optional[Any], Optional[str]]:
    try:
        r = requests.get(f"{SB}/rest/v1/{path}", headers=H, params=params, timeout=40)
    except requests.exceptions.RequestException:
        return None, "request_failed"
    if not r.ok:
        return None, f"http_{r.status_code}"
    try:
        rows = r.json()
    except ValueError:
        return None, "invalid_json"
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return None, "invalid_rows"
    return rows, None


def _market_count(market: str, today: str) -> Tuple[Optional[int], Optional[str]]:
    try:
        r = requests.get(f"{SB}/rest/v1/odds_history", timeout=40,
                         headers={**H, "Prefer": "count=exact", "Range": "0-0"},
                         params={"select": "source", "market": f"eq.{market}", "captured_date": f"eq.{today}"})
    except requests.exceptions.RequestException:
        return None, "request_failed"
    if not r.ok:
        return None, f"http_{r.status_code}"
    content_range = r.headers.get("content-range", "")
    parts = content_range.rsplit("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1].isascii() or not parts[1].isdigit():
        return None, "count_unavailable"
    return int(parts[1]), None


def run() -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    latest = {}
    source_errors = {}
    for src in EXPECTED_SOURCES:
        rows, error = _get("odds_history", select="imported_at", source=f"eq.{src}", order="imported_at.desc", limit="1")
        if error:
            source_errors[src] = error
        elif rows:
            latest[src] = rows[0].get("imported_at")
            if not latest[src]:
                source_errors[src] = "missing_timestamp"
    today = now.date().isoformat()
    counts = {}
    market_errors = {}
    for m in EXPECTED_MARKETS:
        counts[m], error = _market_count(m, today)
        if error:
            market_errors[m] = error
    issues = [f"{src}: read unverified ({error})" for src, error in source_errors.items()]
    issues += [issue for issue in stale_sources(latest, now) if issue.split(":", 1)[0] not in source_errors]
    issues += [f"market {m}: count unverified ({error})" for m, error in market_errors.items()]
    issues += [f"market {m}: 0 rows today" for m in missing_markets(counts)]
    info = {"probe": "coverage_watchdog", "issues": issues, "market_rows_today": counts,
            "source_read_errors": source_errors, "market_read_errors": market_errors}
    if issues:
        tok, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_GROUP_ALERTS")
        if tok and chat:
            try:
                requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=15,
                              json={"chat_id": chat, "text": "⚠️ Datenabdeckung: " + "; ".join(issues)[:600]})
            except Exception:
                pass
    requests.post(f"{SB}/rest/v1/netrattler_card_diag", headers=H, json={"info": info}, timeout=20)
    print(json.dumps(info))
    return info


if __name__ == "__main__":
    run()
