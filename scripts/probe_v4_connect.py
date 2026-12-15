"""Endstaende aller Ligen per API-Football /fixtures?date= nach V1 match_results (source=apifootball)."""
import os, time, datetime as dt, requests

KEY = os.environ["API_FOOTBALL_KEYS"].split(",")[0].strip()
SB, SK = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_KEY"]
H = {"apikey": SK, "Authorization": "Bearer " + SK, "Content-Type": "application/json",
     "Prefer": "resolution=merge-duplicates,return=minimal"}
DONE = {"FT", "AET", "PEN"}
start, end = dt.date(2025, 7, 1), dt.date(2026, 12, 14)
calls = rows = 0
d = end
while d >= start:
    r = requests.get("https://v3.football.api-sports.io/fixtures", params={"date": d.isoformat()},
                     headers={"x-apisports-key": KEY}, timeout=60)
    calls += 1
    out = []
    for f in (r.json().get("response") or []):
        st = f["fixture"]["status"]["short"]
        g, s = f["goals"], f["score"]["halftime"]
        if st not in DONE or g["home"] is None or g["away"] is None:
            continue
        out.append(dict(source="apifootball", event_id=str(f["fixture"]["id"]), match_date=d.isoformat(),
                        home_team=f["teams"]["home"]["name"], away_team=f["teams"]["away"]["name"],
                        home_score=g["home"], away_score=g["away"], ht_home=s["home"], ht_away=s["away"],
                        league=f["league"]["name"], country=f["league"]["country"], status=st))
    for i in range(0, len(out), 500):
        p = requests.post(SB + "/rest/v1/match_results?on_conflict=source,event_id", json=out[i:i+500], headers=H, timeout=120)
        if p.status_code >= 300:
            print("upsert", d, p.status_code, p.text[:200])
    rows += len(out)
    if calls % 25 == 0:
        print(d, "calls", calls, "rows", rows, flush=True)
    d -= dt.timedelta(days=1)
    time.sleep(0.15)
print("FERTIG calls", calls, "rows", rows)
