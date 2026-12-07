#!/usr/bin/env python3
"""READ-ONLY report: which old pending simple-market tips can be settled from API-Football.

No database writes and no Telegram. Only exact (normalized) home/away name matches within one
calendar day of the tip date are used; ambiguous or unknown cases are listed as skipped.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import requests

BASE = "https://v3.football.api-sports.io"
MARKETS = ("over25", "btts", "1x2", "over15_ht", "btts_ht")
FINISHED = {"FT", "AET", "PEN"}


def norm(name: str) -> str:
    text = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return " ".join(text.split())


def split_match(match: str):
    parts = re.split(r"\s+(?:vs\.?|v|-)\s+", str(match or ""), maxsplit=1)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else ("", "")


def evaluate(market: str, tip: str, ft, ht):
    """Return ('won'|'lost', label) or (None, reason). ft/ht are (home, away) goals or None."""
    t = norm(tip)
    if market == "1x2":
        if ft is None:
            return None, "no full-time score"
        outcome = "1" if ft[0] > ft[1] else "2" if ft[1] > ft[0] else "x"
        if t in ("1", "x", "2"):
            return ("won" if t == outcome else "lost"), f"{ft[0]}:{ft[1]}"
        return None, f"unknown 1x2 tip '{tip}'"
    if market == "over25":
        if ft is None or t not in ("yes", "no", "over 2 5", "under 2 5"):
            return None, "no score or unknown tip"
        over = ft[0] + ft[1] >= 3
        want = t in ("yes", "over 2 5")
        return ("won" if over == want else "lost"), f"{ft[0]}:{ft[1]}"
    if market == "btts":
        if ft is None or t not in ("yes", "no"):
            return None, "no score or unknown tip"
        both = ft[0] > 0 and ft[1] > 0
        return ("won" if both == (t == "yes") else "lost"), f"{ft[0]}:{ft[1]}"
    if market == "over15_ht":
        if ht is None or "over 1 5" not in t:
            return None, "no half-time score or unknown tip"
        return ("won" if ht[0] + ht[1] >= 2 else "lost"), f"HT {ht[0]}:{ht[1]}"
    if market == "btts_ht":
        if ht is None:
            return None, "no half-time score"
        both = ht[0] > 0 and ht[1] > 0
        want = t == "yes" or "beide teams treffen" in t or "btts ht" in t
        return ("won" if both == want else "lost"), f"HT {ht[0]}:{ht[1]}"
    return None, "market not supported"


def build_index(fixtures):
    """fixtures: API-Football 'response' items -> {(home,away): [(date, ft, ht)]}"""
    index = defaultdict(list)
    for item in fixtures:
        status = ((item.get("fixture") or {}).get("status") or {}).get("short")
        if status not in FINISHED:
            continue
        day = str((item.get("fixture") or {}).get("date") or "")[:10]
        teams = item.get("teams") or {}
        h, a = norm((teams.get("home") or {}).get("name")), norm((teams.get("away") or {}).get("name"))
        score = item.get("score") or {}
        full, half = score.get("fulltime") or {}, score.get("halftime") or {}
        ft = (full["home"], full["away"]) if full.get("home") is not None and full.get("away") is not None else None
        ht = (half["home"], half["away"]) if half.get("home") is not None and half.get("away") is not None else None
        if h and a and day:
            index[(h, a)].append((day, ft, ht))
    return index


def resolve(tip, index):
    home, away = split_match(tip.get("match"))
    if not home or not away:
        return None, "match not parseable"
    try:
        tip_day = date.fromisoformat(str(tip.get("date"))[:10])
    except ValueError:
        return None, "bad date"
    hits = [h for h in index.get((norm(home), norm(away)), [])
            if abs((date.fromisoformat(h[0]) - tip_day).days) <= 1]
    if not hits:
        return None, "no exact fixture match"
    if len(hits) > 1:
        return None, "ambiguous fixture match"
    return hits[0], ""


def supabase_rows():
    url, key = os.environ["SUPABASE_URL"].rstrip("/"), os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
    rows, start = [], 0
    while True:
        r = requests.get(f"{url}/rest/v1/tips", timeout=60, headers={"apikey": key, "Authorization": f"Bearer {key}", "Range": f"{start}-{start + 999}"},
                         params={"select": "id,tip_id,date,match,league,market,tip,odds,status", "status": "eq.pending", "settled_at": "is.null",
                                 "date": f"lt.{cutoff}", "market": "in.(" + ",".join(MARKETS) + ")", "order": "id"})
        r.raise_for_status()
        batch = r.json()
        rows += batch
        if len(batch) < 1000:
            return rows
        start += 1000


SOFA = "https://api.sofascore.com/api/v1/sport/football/scheduled-events/{day}"


def sofascore_fixtures(day):
    """Keyless fallback: scheduled events of one day converted to API-Football's fixture shape."""
    r = requests.get(SOFA.format(day=day), timeout=60, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    r.raise_for_status()
    out = []
    for ev in r.json().get("events") or []:
        if ((ev.get("status") or {}).get("type") or "") != "finished":
            continue
        hs, as_ = ev.get("homeScore") or {}, ev.get("awayScore") or {}
        if hs.get("normal") is None or as_.get("normal") is None:
            continue
        stamp = datetime.fromtimestamp(int(ev.get("startTimestamp") or 0), timezone.utc).isoformat()
        half = {"home": hs.get("period1"), "away": as_.get("period1")}
        out.append({"fixture": {"date": stamp, "status": {"short": "FT"}},
                    "teams": {"home": {"name": (ev.get("homeTeam") or {}).get("name")}, "away": {"name": (ev.get("awayTeam") or {}).get("name")}},
                    "score": {"fulltime": {"home": hs["normal"], "away": as_["normal"]}, "halftime": half}})
    return out


def fetch_days(days, keys):
    """Try every configured key per day (a key on the free plan cannot read old dates)."""
    out, calls, errors = [], 0, defaultdict(int)
    for day in sorted(days):
        for key in keys:
            r = requests.get(f"{BASE}/fixtures", headers={"x-apisports-key": key}, params={"date": day}, timeout=60)
            calls += 1
            r.raise_for_status()
            body = r.json()
            err = body.get("errors")
            if err:
                errors[json.dumps(err, sort_keys=True)[:200]] += 1
                continue
            out += body.get("response") or []
            break
        else:
            try:
                out += sofascore_fixtures(day)
                errors["fallback: sofascore used"] += 1
            except (requests.RequestException, ValueError) as exc:
                errors[f"sofascore failed: {type(exc).__name__} {str(exc)[:80]}"] += 1
    for message, count in errors.items():
        print(f"API-Football error x{count}: {message}")
    return out, calls


def main():
    keys = [k.strip() for k in (os.getenv("API_FOOTBALL_KEYS") or "").replace("\n", ",").split(",") if k.strip()]
    if not keys:
        sys.exit("API_FOOTBALL_KEYS missing")
    tips = supabase_rows()
    days = set()
    for t in tips:
        d = date.fromisoformat(str(t["date"])[:10])
        days.update((d + timedelta(days=o)).isoformat() for o in (-1, 0, 1))
    max_calls = int(os.getenv("BACKLOG_MAX_CALLS", "260"))
    if len(days) > max_calls:
        sys.exit(f"{len(days)} days exceed BACKLOG_MAX_CALLS={max_calls}")
    fixtures, calls = fetch_days(days, keys)
    index = build_index(fixtures)
    report, stats = [], defaultdict(int)
    for t in tips:
        hit, why = resolve(t, index)
        if hit:
            status, info = evaluate(t["market"], t["tip"], hit[1], hit[2])
            if status:
                stats[f"{t['market']}:{status}"] += 1
                report.append({**t, "proposed": status, "result": info})
                continue
            why = info
        stats[f"skipped:{why}"] += 1
        report.append({**t, "proposed": "", "result": why})
    path = os.getenv("BACKLOG_REPORT", "backlog_report.csv")
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["id", "tip_id", "date", "match", "league", "market", "tip", "odds", "status", "proposed", "result"])
        w.writeheader()
        w.writerows(report)
    print(json.dumps({"tips": len(tips), "api_calls": calls, "fixtures": len(fixtures), "summary": dict(sorted(stats.items()))}, indent=1))


if __name__ == "__main__":
    main()
