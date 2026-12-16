"""Probe: Correct Score bei Kambi, Matchbook, Smarkets finden (nur lesen)."""
import requests, json
UA = {"User-Agent": "Mozilla/5.0"}
# Kambi
try:
    lv = requests.get("https://eu-offering-api.kambicdn.com/offering/v2018/ub/listView/football/all/all/all/matches.json",
                      params={"lang": "en_GB", "market": "GB"}, headers=UA, timeout=30).json()
    evs = [e["event"] for e in lv.get("events", []) if e.get("event", {}).get("state") == "NOT_STARTED"][:2]
    for ev in evs:
        bo = requests.get(f"https://eu-offering-api.kambicdn.com/offering/v2018/ub/betoffer/event/{ev['id']}.json",
                          params={"lang": "en_GB", "market": "GB"}, headers=UA, timeout=30).json()
        crits = sorted({b["criterion"]["label"] for b in bo.get("betOffers", [])})
        print("KAMBI", ev["name"], len(crits), [c for c in crits if "core" in c.lower()][:8])
        for b in bo.get("betOffers", []):
            if b["criterion"]["label"].lower() in ("correct score", "exact score"):
                print("KAMBI CS", [(o.get("label"), o.get("homeScore"), o.get("awayScore"), o.get("odds")) for o in b["outcomes"][:6]])
                break
except Exception as e:
    print("KAMBI fehler", e)
# Matchbook
try:
    js = requests.get("https://api.matchbook.com/edge/rest/events", params={"sport-ids": "15", "per-page": "3", "include-prices": "true",
                      "odds-type": "DECIMAL", "price-depth": "1", "states": "open", "include-event-participants": "false"}, headers=UA, timeout=30).json()
    for ev in js.get("events", [])[:2]:
        names = [m.get("name") for m in ev.get("markets", [])]
        print("MATCHBOOK", ev.get("name"), names[:15])
        for m in ev.get("markets", []):
            if "score" in str(m.get("name")).lower():
                print("MB CS", m.get("name"), [(r.get("name"), [p.get("decimal-odds") for p in r.get("prices", []) if p.get("side") == "back"]) for r in m.get("runners", [])[:6]])
except Exception as e:
    print("MATCHBOOK fehler", e)
# Smarkets
try:
    ev = requests.get("https://api.smarkets.com/v3/events/", params={"type": "football_match", "state": "upcoming", "limit": 2}, headers=UA, timeout=30).json()
    for e in ev.get("events", []):
        mk = requests.get(f"https://api.smarkets.com/v3/events/{e['id']}/markets/", headers=UA, timeout=30).json()
        print("SMARKETS", e.get("name"), [m.get("name") for m in mk.get("markets", [])][:15])
except Exception as e:
    print("SMARKETS fehler", e)
