"""Ecken aller Ligen: /fixtures?date= + /fixtures/statistics -> V1 netrattler_api_corner_history.
Tagesbudget = verbleibende API-Football-Aufrufe minus Reserve (10.000 + geplante Jobs)."""
import os, sys, time, datetime as dt, requests
sys.path.insert(0, os.getcwd())
from netrattler_apif_history import corner_row

KEY = os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",")[0].strip()
AH = {"x-apisports-key": KEY}
SB, SK = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_KEY"]
H = {"apikey": SK, "Authorization": "Bearer " + SK, "Content-Type": "application/json",
     "Prefer": "resolution=merge-duplicates,return=minimal"}
RESERVE = 25000  # 10.000 Reserve + ~15.000 fuer geplante Jobs heute


def sb_get(table, params):
    for k in range(5):
        try:
            r = requests.get(SB + "/rest/v1/" + table, headers=H, params=params, timeout=180)
            if r.status_code < 300:
                return r.json()
            print("supabase", r.status_code, flush=True)
        except requests.RequestException as e:
            print("supabase", type(e).__name__, flush=True)
        time.sleep(15 * (k + 1))
    raise SystemExit("Supabase nicht erreichbar")


def api(path, params):
    time.sleep(0.16)
    for _ in range(3):
        try:
            r = requests.get("https://v3.football.api-sports.io" + path, params=params, headers=AH, timeout=60)
            if r.status_code == 200:
                return r.json()
        except requests.RequestException as e:
            print("Netzfehler", path, type(e).__name__, flush=True)
        time.sleep(5)
    return {}


st = api("/status", {})["response"]["requests"]
budget = st["limit_day"] - st["current"] - RESERVE
print("limit", st["limit_day"], "used", st["current"], "budget", budget, flush=True)

have = set()  # wird je Tag aus Supabase geladen (kleine Abfragen statt Gesamtliste)

# Zuerst die Tage offener Ecken-Tipps (+-1 Tag), danach rueckwaerts ab dem letzten Stand
tips = sb_get("tips", {"select": "date", "status": "eq.pending", "market": "eq.corners", "limit": 5000})
prio = sorted({dt.date.fromisoformat(t["date"]) + dt.timedelta(days=k) for t in tips for k in (-1, 0, 1)}, reverse=True)
rest, x = [], dt.date(2026, 11, 21)
while x >= dt.date(2025, 7, 1):
    if x not in prio:
        rest.append(x)
    x -= dt.timedelta(days=1)
order = prio + rest
print("Prioritaetstage", len(prio), flush=True)
calls, saved = 1, 0
for d in order:
    if calls >= budget:
        break
    try:
        have = {x["fixture_id"] for x in sb_get("netrattler_api_corner_history", {"select": "fixture_id", "match_date": f"eq.{d.isoformat()}", "limit": 5000})}
    except SystemExit:
        have = set()
    fxs = (api("/fixtures", {"date": d.isoformat()}) or {}).get("response") or []
    calls += 1
    buf = []
    for fx in fxs:
        if calls >= budget:
            break
        fid = fx["fixture"]["id"]
        if fid in have or fx["fixture"]["status"]["short"] not in ("FT", "AET", "PEN"):
            continue
        row = corner_row((api("/fixtures/statistics", {"fixture": fid}) or {}).get("response") or [], fx)
        calls += 1
        if row:
            buf.append(row)
        if len(buf) >= 200:
            requests.post(SB + "/rest/v1/netrattler_api_corner_history?on_conflict=fixture_id", json=buf, headers=H, timeout=120)
            saved += len(buf); buf = []
    if buf:
        requests.post(SB + "/rest/v1/netrattler_api_corner_history?on_conflict=fixture_id", json=buf, headers=H, timeout=120)
        saved += len(buf)
    print(d, "calls", calls, "gespeichert", saved, flush=True)
print("FERTIG calls", calls, "gespeichert", saved, "bis", d)
