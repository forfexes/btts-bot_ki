"""Fuellt fehlende home_team/away_team in player_game_log aus API-Football (/fixtures?date=), nur bei exaktem Teamnamen-Treffer."""
import os, time, requests
from collections import defaultdict
BASE = "https://v3.football.api-sports.io"
SINCE = os.getenv("SINCE", "2026-10-01")
DRY = os.getenv("DRY_RUN", "true") == "true"
MAX_CALLS = int(os.getenv("MAX_CALLS", "300"))

def main():
    sb = os.environ["SUPABASE_URL"].rstrip("/"); key = os.environ["SUPABASE_KEY"]
    h = {"apikey": key, "Authorization": "Bearer " + key}
    ak = next(k.strip() for k in (os.environ["API_FOOTBALL_KEYS"].replace("\n", ",")).split(",") if k.strip())
    pairs = defaultdict(set); off = 0
    while True:
        r = requests.get(f"{sb}/rest/v1/player_game_log", headers=h, timeout=60, params={
            "select": "match_date,team", "match_date": f"gte.{SINCE}", "or": "(home_team.is.null,away_team.is.null)",
            "team": "not.is.null", "order": "match_date", "limit": 1000, "offset": off})
        r.raise_for_status(); rows = r.json()
        if not rows: break
        off += len(rows)
        for x in rows: pairs[x["match_date"]].add(x["team"])
    print("Tage:", len(pairs), "Teams/Tag-Paare:", sum(len(v) for v in pairs.values()))
    calls = patched = nomatch = 0
    for day in sorted(pairs):
        if calls >= MAX_CALLS: print("Call-Limit erreicht"); break
        calls += 1
        r = requests.get(BASE + "/fixtures", headers={"x-apisports-key": ak}, params={"date": day}, timeout=40)
        if not r.ok: print("API", day, r.status_code); continue
        side = {}
        for f in r.json().get("response", []):
            hn, an = f["teams"]["home"]["name"], f["teams"]["away"]["name"]
            for n in (hn, an): side[n] = None if n in side else (hn, an)   # doppelt am Tag -> mehrdeutig
        for team in pairs[day]:
            ha = side.get(team)
            if not ha: nomatch += 1; continue
            if not DRY:
                w = requests.patch(f"{sb}/rest/v1/player_game_log", headers={**h, "Content-Type": "application/json", "Prefer": "return=minimal"},
                    params={"match_date": f"eq.{day}", "team": f"eq.{team}", "or": "(home_team.is.null,away_team.is.null)"},
                    json={"home_team": ha[0], "away_team": ha[1]}, timeout=60)
                w.raise_for_status()
            patched += 1
        time.sleep(0.2)
    print(f"API-Calls {calls} | Team-Tage gefuellt {patched} | ohne Treffer {nomatch} | dry_run={DRY}")
main()
