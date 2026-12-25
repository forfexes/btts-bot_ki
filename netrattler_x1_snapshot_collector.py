#!/usr/bin/env python3
"""Standalone 1xBet-family player-market snapshot collector (evidence for the group decode).

The bot only snapshots a match when its own prop path happens to reach 1xBet, which gave
4 matches in 4 days. This job takes the public LineFeed list of upcoming football games from
a mirror, keeps major leagues whose player stats we later collect, skips matches already
snapshotted, and stores the "Players' stats" sub-game prices (g, t, line, odds, player).
Plain requests only; a blocked mirror is skipped, never evaded. Old snapshots are pruned.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

import netrattler_prop_sources as ps

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"}
MAX_NEW = int(os.getenv("X1_SNAP_MAX_NEW", "40"))
HOURS_AHEAD = int(os.getenv("X1_SNAP_HOURS_AHEAD", "10"))  # sub-games appear only on match day
KEEP_DAYS = int(os.getenv("X1_SNAP_KEEP_DAYS", "1"))
MAX_ROWS_PER_MATCH = int(os.getenv("X1_SNAP_MAX_ROWS_PER_MATCH", "1500"))  # Speicher: begrenzt Zeilen pro Spiel

# leagues for which FotMob/ESPN later deliver per-player stats (needed to prove a group)
_LEAGUE_KEYS = ("england. premier", "england. championship", "england. league one", "england. league two",
                "spain. laliga", "spain. la liga", "spain. segunda", "germany. bundesliga", "germany. 2. bundesliga",
                "italy. serie a", "italy. serie b", "france. ligue 1", "france. ligue 2", "netherlands. eredivisie",
                "portugal. primeira", "portugal. liga portugal", "belgium. jupiler", "belgium. pro league",
                "scotland. premiership", "turkey. super lig", "uefa champions league", "uefa europa league",
                "uefa conference league", "usa. mls", "austria. bundesliga", "switzerland. super league",
                "denmark. superliga", "sweden. allsvenskan", "norway. eliteserien", "greece. super league")


def wanted_league(name: Any) -> bool:
    low = str(name or "").lower()
    if any(w in low for w in ("women", "u19", "u21", "u23", "reserve", "youth", "amateur")):
        return False
    return any(k in low for k in _LEAGUE_KEYS)


def pick_games(items: List[Dict[str, Any]], done: set, now_ts: float, hours_ahead: int, limit: int,
               diagnostics: Optional[Dict[str, int]] = None):
    """Apply the existing window, recording aggregate rejection reasons only."""
    import math

    def count(name, n=1):
        if diagnostics is not None:
            diagnostics[name] = diagnostics.get(name, 0) + n

    out = []
    for g in items or []:
        count("scanned")
        if len(out) >= limit:
            count("limit_skipped")
            continue
        if not isinstance(g, dict):
            count("malformed_item")
            continue
        o1, o2 = str(g.get("O1") or "").strip(), str(g.get("O2") or "").strip()
        if not o1 or not o2:
            count("missing_teams")
            continue
        if not wanted_league(g.get("L")):
            count("outside_league_scope")
            continue
        name = f"{o1} vs {o2}"
        start = g.get("S")
        if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start):
            count("missing_or_invalid_start")
            continue
        if start <= now_ts:
            count("already_started")
            continue
        if start > now_ts + hours_ahead * 3600:
            count("beyond_window")
            continue
        if name in done:
            count("already_snapshotted")
            continue
        gid = g.get("I") or g.get("CI")
        if isinstance(gid, bool) or not isinstance(gid, (int, str)) or not str(gid).strip():
            count("missing_fixture_id")
            continue
        out.append((gid, name))
        count("eligible")
    return out


def already_snapshotted() -> set:
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, KEEP_DAYS))).isoformat()
    r = requests.get(f"{SB}/rest/v1/x1_player_snapshots", headers=H, timeout=30,
                     params={"select": "match_name", "captured_at": f"gte.{since}", "limit": "20000"})
    return {x["match_name"] for x in r.json()} if r.ok and isinstance(r.json(), list) else set()


STOP_MB = float(os.getenv("X1_SNAP_STOP_MB", "6000"))


def db_too_full() -> bool:
    """Backpressure: ab STOP_MB (Pro, 8 GB Platte) keine neuen Snapshots schreiben (regenerierbare Schattendaten)."""
    try:
        r = requests.post(f"{SB}/rest/v1/rpc/db_size_mb", headers=H, json={}, timeout=20)
        d = r.json() if r.ok else {}
        return isinstance(d, dict) and d.get("mb") is not None and float(d["mb"]) >= STOP_MB
    except Exception:
        return False


PRUNE_SLICE_HOURS = float(os.getenv("X1_SNAP_PRUNE_SLICE_HOURS", "3"))
PRUNE_MAX_SLICES = int(os.getenv("X1_SNAP_PRUNE_MAX_SLICES", "40"))


def _oldest_captured() -> Optional[datetime]:
    r = requests.get(f"{SB}/rest/v1/x1_player_snapshots", headers=H, timeout=30,
                     params={"select": "captured_at", "order": "captured_at.asc", "limit": "1"})
    rows = r.json() if r.ok else []
    if not isinstance(rows, list) or not rows or not rows[0].get("captured_at"):
        return None
    return datetime.fromisoformat(str(rows[0]["captured_at"]).replace("Z", "+00:00"))


def prune_windows(oldest: datetime, cut: datetime, hours: float, max_slices: int) -> List[Tuple[str, str]]:
    """Kleine [von, bis)-Zeitscheiben bis zum Cutoff: ein Delete ueber ~100k Zeilen in einem
    Request lief in den 60s-Timeout (2026-12-03) und brach den ganzen Collector ab."""
    out: List[Tuple[str, str]] = []
    step = timedelta(hours=max(0.25, hours))
    lo = oldest
    while lo < cut and len(out) < max_slices:
        hi = min(cut, lo + step)
        out.append((lo.isoformat(), hi.isoformat()))
        lo = hi
    return out


def prune() -> Dict[str, Any]:
    """Regenerierbare Schattendaten aelter als KEEP_DAYS entfernen. Nie run-kritisch:
    Timeout/Quota/5xx werden protokolliert, der Snapshot-Lauf geht weiter."""
    info: Dict[str, Any] = {"slices": 0, "failed": 0}
    cut = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    try:
        oldest = _oldest_captured()
    except requests.RequestException as exc:
        print(f"prune skipped: {type(exc).__name__}")
        info["skipped"] = type(exc).__name__
        return info
    if oldest is None or oldest >= cut:
        return info
    for lo, hi in prune_windows(oldest, cut, PRUNE_SLICE_HOURS, PRUNE_MAX_SLICES):
        try:
            r = requests.delete(f"{SB}/rest/v1/x1_player_snapshots", headers=H, timeout=60,
                                params={"and": f"(captured_at.gte.{lo},captured_at.lt.{hi})"})
        except requests.RequestException as exc:
            print(f"prune slice {lo[:16]} failed: {type(exc).__name__}")
            info["failed"] += 1
            break
        if r.status_code == 402:
            print("prune skipped: Supabase quota (HTTP 402)")
            info["skipped"] = "quota_402"
            break
        if not r.ok:
            print(f"prune slice {lo[:16]} HTTP {r.status_code}")
            info["failed"] += 1
            break
        info["slices"] += 1
    return info


def run() -> Dict[str, int]:
    stats = {"listed": 0, "picked": 0, "matches_saved": 0, "rows": 0}
    if not SB or not SK:
        print("no supabase env"); return stats
    # Free regenerable rows before adding a batch; database capacity trigger is the final guard.
    prune()
    done = already_snapshotted()
    now_ts = time.time()
    # The "Players' stats" sub-games were only ever seen on 22bet (mirrors return games without SG),
    # and game ids are brand-specific -> list AND detail from 22bet first, mirrors as fallback.
    hosts = list(ps._1X_HOSTS)
    items, seen = [], set()

    def _add(host, data):
        for g in (data or {}).get("Value") or []:
            key = (g.get("O1"), g.get("O2"))
            if key not in seen:
                seen.add(key); items.append((host, g))

    # The plain list only returns ~50 "top" games, so most fixtures were never found.
    # Walk the league list (GetChampsZip) and fetch the games per wanted league.
    stats["champs"] = 0
    for host in hosts:
        champs = ps._get_json(f"{host}/service-api/LineFeed/GetChampsZip",
                              params={"sport": 1, "lng": "en", "tf": 2200000, "tz": 0, "country": 1}, timeout=15)
        wanted = [c for c in (champs or {}).get("Value") or [] if wanted_league(c.get("L"))]
        if not wanted:
            continue
        stats["champs"] = len(wanted)
        for c in wanted[:40]:
            _add(host, ps._get_json(f"{host}/service-api/LineFeed/Get1x2_VZip",
                                    params={"sports": 1, "champs": c.get("LI"), "count": 100, "lng": "en",
                                            "mode": 4, "country": 1}, timeout=15))
            time.sleep(0.2)
        break
    for host in hosts:  # top list as an extra source
        _add(host, ps._get_json(f"{host}/service-api/LineFeed/Get1x2_VZip",
                                params={"sports": 1, "count": 1000, "lng": "en", "mode": 4, "country": 1}, timeout=15))
    stats["listed"] = len(items)
    picked = []
    pick_diagnostics: Dict[str, int] = {}
    stats["pick_window_hours"] = HOURS_AHEAD
    stats["pick_diagnostics"] = pick_diagnostics
    for host, g in items:
        if len(picked) >= MAX_NEW:
            pick_diagnostics["scanned"] = pick_diagnostics.get("scanned", 0) + 1
            pick_diagnostics["limit_skipped"] = pick_diagnostics.get("limit_skipped", 0) + 1
            continue
        for gid, name in pick_games([g], done | {n for _, _, n in picked}, now_ts, HOURS_AHEAD, 1, pick_diagnostics):
            picked.append((host, gid, name))
    stats["picked_before_storage_guard"] = len(picked)
    stats["not_selected"] = stats["listed"] - len(picked)
    if db_too_full():
        stats["storage_guard_skipped"] = len(picked)
        picked = []
        stats["skipped_db_full"] = 1
    stats["picked"] = len(picked)
    stats["with_player_subgames"] = 0
    detail_diag: Dict[str, int] = {}
    stats["detail_diagnostics"] = detail_diag

    def detail_count(key, n=1):
        detail_diag[key] = detail_diag.get(key, 0) + n
    for host, gid, name in picked:
        rows = []
        for h in [host]:
            detail_count("detail_attempted")
            game = ps._get_json(f"{h}/service-api/LineFeed/GetGameZip",
                                params={"id": gid, "lng": "en", "cfview": 0, "grMode": 4, "country": 1,
                                        "isSubGames": "true"}, timeout=15)
            if game is None:
                detail_count("detail_no_response")
                continue  # includes transport/blocked/no JSON; no further classification
            val = game.get("Value") if isinstance(game, dict) else None
            if not isinstance(val, dict) or not val:
                detail_count("detail_invalid_or_empty_payload")
                continue
            detail_count("detail_response_ok")
            if "SG" not in val:
                detail_count("detail_subgame_field_missing")
                continue
            subgames = val.get("SG")
            if not isinstance(subgames, list) or any(not isinstance(sg, dict) for sg in subgames):
                detail_count("detail_invalid_subgames")
                continue
            titles = [str(sg.get("TG") or sg.get("PN") or "") for sg in subgames]
            if len(stats.setdefault("sample_subgames", [])) < 3:
                stats["sample_subgames"].append({"match": name, "n_sg": len(titles), "titles": titles[:25]})
            if any("players' stats" in t.lower() for t in titles):
                stats["with_player_subgames"] += 1
                detail_count("detail_with_player_subgame")
            else:
                detail_count("detail_no_player_subgame")
            ps.X1_SNAPSHOT.clear()
            ps._snapshot_x1_player_markets(h, val, name, diagnostics=detail_diag)
            rows = list(ps.X1_SNAPSHOT)[:MAX_ROWS_PER_MATCH]
            if not rows:
                detail_count("detail_snapshot_zero")
            break
        if rows:
            ok = False
            for attempt in range(3):  # transient 503/timeouts from Supabase must not kill the whole run
                try:
                    p = requests.post(f"{SB}/rest/v1/x1_player_snapshots", headers={**H, "Prefer": "return=minimal"},
                                      json=rows, timeout=60)
                    if p.status_code < 400:
                        ok = True
                        break
                    stats["last_http"] = p.status_code
                except requests.RequestException as e:
                    stats["last_err"] = type(e).__name__
                time.sleep(3 * (attempt + 1))
            if ok:
                stats["matches_saved"] += 1; stats["rows"] += len(rows)
            else:
                stats["save_failed"] = stats.get("save_failed", 0) + 1
        time.sleep(0.4)
    stats["prune"] = prune()
    print(f"x1 snapshot collector: {stats}")
    try:
        requests.post(f"{SB}/rest/v1/netrattler_card_diag", headers=H, timeout=20,
                      json={"info": {"probe": "x1_snapshot_collector", **stats}})
    except Exception:
        pass
    return stats


if __name__ == "__main__":
    run()
