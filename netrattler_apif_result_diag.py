"""One-off read-only NETRATTLER fixture gap audit; no Supabase writes."""
import json
import os
import re
import requests

IDS = [1624733,1582967,1646494,1620767,1620769,1631022,1657011,1650028,1649743,1607894,1641247,1641248,1646495,1620764,1631026,1631031,1578179,1582962,1653283,1653285,1654591,1649742,1653282,1654589,1619781,1650026,1653279,1649740]
url = "https://v3.football.api-sports.io/fixtures"
keys = [k.strip() for k in re.split(r"[,\n]+", os.getenv("API_FOOTBALL_KEYS", "")) if k.strip()]
if not keys:
    raise SystemExit("API-Football credential not configured")
for start in range(0, len(IDS), 20):
    batch = IDS[start:start+20]
    r = requests.get(url, params={"ids":"-".join(map(str,batch)),"timezone":"Europe/Zurich"},
                     headers={"x-apisports-key": keys[0]}, timeout=30, allow_redirects=False)
    if r.status_code != 200:
        print("API_GAP_HTTP", r.status_code, flush=True)
        continue
    body = r.json()
    if body.get("errors"):
        print("API_GAP_REJECTED", sorted(body["errors"]) if isinstance(body["errors"],dict) else "provider_error", flush=True)
        continue
    for f in body.get("response") or []:
        fixture = f["fixture"]
        if fixture["id"] not in batch:
            continue
        teams, league = f["teams"], f["league"]
        evs = [[e["time"]["elapsed"],e["time"].get("extra"),e["team"]["id"],e["detail"]]
               for e in f.get("events") or [] if e.get("type") == "Goal"]
        stat = {s["team"]["id"]:next((v["value"] for v in s.get("statistics",[]) if v["type"]=="Corner Kicks"), None) for s in f.get("statistics") or []}
        print("NET_API_GAP", json.dumps([fixture["id"],fixture["date"],fixture["status"]["short"],
              teams["home"],teams["away"],league["id"],league["name"],league["country"],
              f["goals"],f["score"]["halftime"],evs,stat], ensure_ascii=True), flush=True)
