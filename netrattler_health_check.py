#!/usr/bin/env python3
"""NETRATTLER täglicher Health-Check: GitHub-Runs + Supabase-Frische + Quellen-Gesundheit.

Schickt eine kurze Telegram-Meldung (OK oder Problemliste) und beendet sich mit
Exit-Code 0 (Alarm ist die Telegram-Nachricht, nicht ein roter Workflow).
"""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN") or ""
GITHUB_REPO = os.getenv("GITHUB_REPOSITORY") or "forfexes/btts-bot_ki"
TG_TOKEN = os.getenv("TELEGRAM_TOKEN") or ""
TG_CHAT = os.getenv("TELEGRAM_GROUP_STATS") or os.getenv("TELEGRAM_CHAT_ID") or ""
DB_WARN_MB = float(os.getenv("DB_WARN_MB", "520"))


def _sb(path: str, params: Optional[dict] = None, method: str = "GET", json_body: Any = None):
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}"}
    r = requests.request(method, f"{SUPABASE_URL}/rest/v1/{path}", headers=headers,
                         params=params or {}, json=json_body, timeout=30)
    return r


def _newest(table: str, column: str) -> Optional[str]:
    r = _sb(table, {"select": column, "order": f"{column}.desc.nullslast", "limit": "1"})
    if r.ok and r.json():
        return str(r.json()[0].get(column) or "") or None
    return None


def _count(table: str, extra: Optional[dict] = None) -> Optional[int]:
    params = {"select": "*", "limit": "1"}
    params.update(extra or {})
    headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}", "Prefer": "count=exact"}
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=headers, params=params, timeout=30)
    cr = r.headers.get("Content-Range", "")
    if r.ok and "/" in cr:
        try:
            return int(cr.rsplit("/", 1)[1])
        except ValueError:
            return None
    return None


def _age_hours(ts: Optional[str]) -> Optional[float]:
    if not ts:
        return None
    try:
        t = ts.replace(" ", "T").replace("Z", "+00:00")
        dt = datetime.fromisoformat(t)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    except Exception:
        return None



# UTC, exactly mirrored from .github/workflows/btts_tips.yml. A regression test
# checks the configured schedules so winter/summer comment changes are irrelevant.
TIPS_WORKFLOW_ID = 274027329
TIPS_DAILY_UTC = ((8, 17), (9, 47), (19, 0), (10, 23), (12, 13),
                  (14, 44), (17, 23), (15, 37), (17, 7), (18, 37))
TIPS_WEEKEND_UTC = ((13, 0), (16, 0), (12, 53), (16, 37))
TIPS_GRACE_MINUTES = 60
TIPS_ACTIVE_MAX_MINUTES = 90
TIPS_RUN_LIMIT = 20


def expected_tips_slot(now: datetime) -> datetime:
    """Latest expected UTC slot after one hour's allowance for GitHub delay."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    limit = now.astimezone(timezone.utc) - timedelta(minutes=TIPS_GRACE_MINUTES)
    slots = []
    for days_ago in (0, 1):
        day = (limit - timedelta(days=days_ago)).date()
        clocks = TIPS_DAILY_UTC + (TIPS_WEEKEND_UTC if day.weekday() in (5, 6) else ())
        for hour, minute in clocks:
            dt = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
            if dt <= limit:
                slots.append(dt)
    return max(slots)


def classify_tips_schedule(payload: dict, now: datetime) -> tuple[List[str], str]:
    """Observe scheduled Main runs; their timestamps prove neither cron identity nor delivery."""
    due = expected_tips_slot(now)
    if not isinstance(payload, dict) or not isinstance(payload.get("workflow_runs"), list):
        raise ValueError("missing run list")
    rows = payload["workflow_runs"]
    if len(rows) > TIPS_RUN_LIMIT:
        raise ValueError("run page exceeds requested maximum")
    seen = set()
    latest = None
    for row in rows:
        if (not isinstance(row, dict) or row.get("workflow_id") != TIPS_WORKFLOW_ID
                or row.get("event") != "schedule" or row.get("head_branch") != "main"
                or type(row.get("id")) is not int or row["id"] <= 0 or row["id"] in seen):
            raise ValueError("unexpected or duplicated scheduled workflow identity")
        seen.add(row["id"])
        ts = row.get("created_at")
        if not isinstance(ts, str):
            raise ValueError("run timestamp missing")
        stamp = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None or stamp > now:
            raise ValueError("invalid run timestamp")
        stamp = stamp.astimezone(timezone.utc)
        if latest is None or (stamp, row["id"]) > (latest[0], latest[1]["id"]):
            latest = (stamp, row)
    prefix = "Tips-Zeitplan"
    due_text = due.strftime("%d.%m. %H:%M UTC")
    if latest is None:
        msg = f"{prefix}: kein geplanter Main-Lauf sichtbar; fälliger Slot {due_text}"
        return [msg], msg
    stamp, row = latest
    running = row.get("status") in ("queued", "in_progress", "waiting", "pending", "requested")
    created_text = stamp.strftime("%d.%m. %H:%M UTC")
    slot_unverified = f"fälliger Slot {due_text} nicht verifiziert (Cron-Zuordnung fehlt)"
    if stamp < due:
        if running:
            msg = (f"{prefix}: fälliger Slot {due_text} noch nicht erfasst; "
                   f"älterer Lauf {created_text} ist noch {row['status']} (kein Versandbeleg)")
        else:
            msg = (f"{prefix}: fälliger Slot {due_text} fehlt; letzter geplanter Main-Lauf "
                   f"{created_text} (Versand nicht belegt)")
        return [msg], msg
    if running:
        msg = (f"{prefix}: geplanter Main-Lauf {created_text} ist {row['status']}; "
               f"{slot_unverified}; Telegram-Versand noch nicht belegt")
        old = (now - stamp).total_seconds() > 60 * TIPS_ACTIVE_MAX_MINUTES
        return ([msg] if old else []), msg
    if row.get("status") != "completed":
        raise ValueError("unknown run status")
    conclusion = row.get("conclusion")
    if conclusion == "success":
        # A successful workflow can be just the owner preflight, with run-bot
        # skipped. This one-request watchdog cannot inspect job/Telegram receipts.
        return [], (f"{prefix}: geplanter Main-Lauf {created_text} abgeschlossen; "
                    f"{slot_unverified}; Produktionsjob und Telegram-Versand separat zu prüfen")
    if conclusion not in ("failure", "timed_out", "startup_failure", "cancelled",
                           "skipped", "action_required", "neutral", "stale"):
        raise ValueError("unknown run conclusion")
    msg = (f"{prefix}: geplanter Main-Lauf {created_text} nicht als erfolgreicher "
           f"Produktionslauf belegt ({conclusion}); {slot_unverified}; Telegram-Versand nicht belegt")
    return [msg], msg


def check_tips_schedule(now: Optional[datetime] = None) -> List[str]:
    """One extra bounded GitHub GET on the existing Health Check, no dispatch."""
    if not GITHUB_TOKEN:
        return ["Tips-Zeitplan: GitHub-Token fehlt (nicht prüfbar)"]
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        r = requests.get(
            f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{TIPS_WORKFLOW_ID}/runs",
            headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"},
            params={"branch": "main", "event": "schedule", "per_page": TIPS_RUN_LIMIT},
            timeout=10, allow_redirects=False,
        )
        if r.status_code != 200:
            return [f"Tips-Zeitplan: nicht prüfbar (GitHub HTTP {r.status_code})"]
        issues, status = classify_tips_schedule(r.json(), now)
        print(status, flush=True)
        return issues
    except (requests.RequestException, ValueError, TypeError, OverflowError) as e:
        return [f"Tips-Zeitplan: nicht prüfbar ({type(e).__name__})"]


def check_github() -> List[str]:
    issues: List[str] = []
    if not GITHUB_TOKEN:
        return ["GitHub-Token fehlt (Runs nicht geprüft)"]
    issues.extend(check_tips_schedule())
    since = (datetime.now(timezone.utc) - timedelta(hours=26)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = requests.get(
        f"https://api.github.com/repos/{GITHUB_REPO}/actions/runs",
        headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"},
        params={"created": f">={since}", "per_page": 100}, timeout=30)
    if not r.ok:
        return issues + [f"GitHub Runs HTTP {r.status_code}"]
    by_wf: Dict[str, Dict[str, int]] = {}
    latest_by_wf: Dict[str, Dict[str, Any]] = {}
    for run in r.json().get("workflow_runs", []):
        name = run.get("name") or "?"
        if "Health" in name:
            continue
        d = by_wf.setdefault(name, {"ok": 0, "fail": 0, "other": 0})
        c = run.get("conclusion")
        if c == "success":
            d["ok"] += 1
        elif c in ("failure", "timed_out", "startup_failure"):
            d["fail"] += 1
        else:
            d["other"] += 1
        # API results may include retries and unordered runs: compare timestamps.
        stamp = str(run.get("created_at") or "")
        previous = latest_by_wf.get(name)
        if previous is None or stamp > str(previous.get("created_at") or ""):
            latest_by_wf[name] = run
    for name, d in sorted(by_wf.items()):
        latest = latest_by_wf.get(name, {})
        conclusion = latest.get("conclusion")
        status = latest.get("status")
        if status == "completed" and conclusion in ("failure", "timed_out", "startup_failure"):
            issues.append(f"Workflow '{name}': letzter Lauf fehlgeschlagen ({conclusion}); {d['fail']} Fehler in 26h")
        elif d["fail"] and not d["ok"]:
            issues.append(f"Workflow '{name}': {d['fail']} Fehlschläge, kein Erfolg in 26h")
        elif d["fail"] > 2:
            issues.append(f"Workflow '{name}': {d['fail']} Fehlschläge (+{d['ok']} ok)")
    return issues


def check_supabase() -> tuple[List[str], Optional[float], Optional[int], int]:
    issues: List[str] = []
    if not SUPABASE_URL or not SUPABASE_KEY:
        return ["Supabase-Zugang fehlt"], None, None, 0

    # Frische
    for table, col, max_h, label in (
        ("match_results", "created_at", 36, "match_results"),
        ("odds_history", "imported_at", 14, "odds_history"),
        ("player_game_log", "updated_at", 36, "player_game_log"),
    ):
        age = _age_hours(_newest(table, col))
        if age is None:
            issues.append(f"{label}: keine Daten / nicht lesbar")
        elif age > max_h:
            issues.append(f"{label}: letzte Daten vor {age:.0f}h (Limit {max_h}h)")

    # Datenqualität player_game_log
    total = _count("player_game_log")
    cards = _count("player_game_log", {"yellow_cards": "not.is.null"})
    if total is not None and total > 0 and cards is not None and cards == 0:
        issues.append("player_game_log: keine Karten-Daten")

    # Größe
    r = _sb("rpc/netrattler_db_size_mb", method="POST", json_body={})
    size = None
    if r.ok:
        try:
            size = float(r.json())
        except Exception:
            size = None
    if size is not None and size > DB_WARN_MB:
        issues.append(f"DB-Größe {size:.0f} MB (Warnschwelle {DB_WARN_MB:.0f} MB)")

    # Quellen-Gesundheit der letzten 26h: pro Quelle letzter Eintrag
    since = (datetime.now(timezone.utc) - timedelta(hours=26)).isoformat()
    r = _sb("source_health", {"select": "workflow,source,rows_found,ok,note,run_at",
                              "run_at": f"gte.{since}", "order": "run_at.desc", "limit": "300"})
    latest: Dict[str, Dict[str, Any]] = {}
    if r.ok:
        for row in r.json():
            latest.setdefault(f"{row['workflow']}/{row['source']}", row)
    else:
        issues.append(f"source_health: HTTP {r.status_code} (Quellen nicht prüfbar)")
    for key, row in sorted(latest.items()):
        if not row.get("ok"):
            note = str(row.get("note") or "")[:110]
            issues.append(f"Quelle {key}: 0 Zeilen — {note}")
    return issues, size, total, len(latest)



def check_clv() -> str:
    """Benchmark NETRATTLER tip value vs. the de-vigged multi-bookmaker closing consensus
    (netrattler_closing_consensus, imported from open CC-BY Hugging Face datasets).
    Informational only — never changes what gets tipped, never a published quote."""
    since = (date.today() - timedelta(days=30)).isoformat()
    r = _sb("tips", {"select": "market,tip,odds,status,match,date", "date": f"gte.{since}",
                      "market": "in.(over25,btts)", "order": "date.desc", "limit": "1000"})
    if not r.ok:
        return ""
    tips = [t for t in r.json() if t.get("odds") and float(t["odds"] or 0) > 1]
    if not tips:
        return ""
    dates = sorted({t["date"][:10] for t in tips if t.get("date")})
    if not dates:
        return ""
    r2 = _sb("netrattler_closing_consensus", {
        "select": "match_date,home_team,away_team,close_over25_prob,close_btts_prob",
        "match_date": f"gte.{dates[0]}", "limit": "4000"})
    consensus = r2.json() if r2.ok else []
    by_date: Dict[str, List[Dict[str, Any]]] = {}
    for c in consensus:
        by_date.setdefault(str(c.get("match_date") or ""), []).append(c)

    def _tok(m: str) -> set:
        return set(w.lower() for w in str(m or "").replace("-", " ").split() if len(w) > 2)

    n = 0
    clv_sum = 0.0
    beat = 0
    for t in tips:
        d = str(t.get("date") or "")[:10]
        rows = by_date.get(d, [])
        match_tok = _tok(t.get("match"))
        best = None
        for c in rows:
            home_tok, away_tok = _tok(c.get("home_team")), _tok(c.get("away_team"))
            if home_tok & match_tok and away_tok & match_tok:
                best = c
                break
        if not best:
            continue
        p = best.get("close_over25_prob") if t["market"] == "over25" else best.get("close_btts_prob")
        if not p:
            continue
        clv = float(t["odds"]) * float(p) - 1.0
        clv_sum += clv
        n += 1
        if clv > 0:
            beat += 1
    if n < 5:
        return ""
    return f"CLV (30d, {n} Tipps gg. Closing-Konsens): {clv_sum / n * 100:+.1f}% · {beat}/{n} besser als Schluss"


def send(text: str) -> None:
    print(text)
    if TG_TOKEN and TG_CHAT and os.getenv("NETRATTLER_HEALTH_TELEGRAM","0")=="1":
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          json={"chat_id": TG_CHAT, "text": text[:3900], "parse_mode": "HTML"}, timeout=15)
        except Exception as exc:
            print("Telegram Fehler:", str(exc)[:100])


def main() -> int:
    issues = check_github()
    sb = check_supabase()
    size = total = n_sources = None
    if isinstance(sb, tuple):
        sb_issues, size, total, n_sources = sb
    else:
        sb_issues = sb
    issues += sb_issues
    head = f"🩺 <b>NETRATTLER Health {date.today().isoformat()}</b>"
    stats = f"DB {size:.0f} MB · player_game_log {total} Zeilen · {n_sources} Quellen geprüft" if size is not None and total is not None else ""
    try:
        clv_line = check_clv()
    except Exception as exc:
        clv_line = ""
        print("CLV Fehler:", str(exc)[:120])
    if clv_line:
        stats = f"{stats}\n{clv_line}" if stats else clv_line
    if issues:
        body = "\n".join(f"• {i}" for i in issues[:15])
        send(f"{head}\n⚠️ {len(issues)} Auffälligkeiten\n{body}\n{stats}")
    else:
        send(f"{head}\nℹ️ Keine erkannten Auffälligkeiten\n"
             f"Tips-Slot und Telegram-Versand nicht bestätigt\n{stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
