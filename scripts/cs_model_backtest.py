"""Probe: CS-Preise Smarkets + Kambi echte Spiele (nur lesen)."""
import requests
UA = {"User-Agent": "Mozilla/5.0"}
ev = requests.get("https://api.smarkets.com/v3/events/", params={"type": "football_match", "state": "upcoming", "limit": 1}, headers=UA, timeout=30).json()["events"][0]
mk = [m for m in requests.get(f"https://api.smarkets.com/v3/events/{ev['id']}/markets/", headers=UA, timeout=30).json()["markets"] if m["name"] == "Correct score"][0]
ct = requests.get(f"https://api.smarkets.com/v3/markets/{mk['id']}/contracts/", headers=UA, timeout=30).json()["contracts"]
qt = requests.get(f"https://api.smarkets.com/v3/markets/{mk['id']}/quotes/", headers=UA, timeout=30).json()
print("SM", ev["name"], ev.get("start_datetime"), len(ct))
for c in ct[:8]:
    q = qt.get(str(c["id"])) or {}
    print("SM", c.get("name"), c.get("slug"), (q.get("offers") or [])[:1], (q.get("bids") or [])[:1])
lv = requests.get("https://eu-offering-api.kambicdn.com/offering/v2018/ub/listView/football/england/all/all/matches.json",
                  params={"lang": "en_GB", "market": "GB"}, headers=UA, timeout=30).json()
for e in [x["event"] for x in lv.get("events", []) if x["event"].get("state") == "NOT_STARTED"][:1]:
    bo = requests.get(f"https://eu-offering-api.kambicdn.com/offering/v2018/ub/betoffer/event/{e['id']}.json", params={"lang": "en_GB", "market": "GB"}, headers=UA, timeout=30).json()
    print("KAMBI", e["name"], sorted({b["criterion"]["label"] for b in bo.get("betOffers", [])})[:40])
    for b in bo.get("betOffers", []):
        if "correct score" in b["criterion"]["label"].lower():
            print("KCS", b["criterion"]["label"], [(o.get("label"), o.get("homeScore"), o.get("awayScore"), o.get("odds")) for o in b["outcomes"][:6]])
