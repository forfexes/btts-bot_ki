"""Probe: Correct-Score-Gruppe im 1xBet/22bet LineFeed finden (nur lesen)."""
import requests, json
UA = {"User-Agent": "Mozilla/5.0"}
for host in ("https://22bet.com", "https://melbet.com", "https://betwinner.com"):
    try:
        js = requests.get(f"{host}/service-api/LineFeed/Get1x2_VZip", params={"sports": "1", "count": "20", "lng": "en", "mode": "4", "country": "1", "getEmpty": "true"}, headers=UA, timeout=30).json()
    except Exception as e:
        print(host, "fehler", e); continue
    games = [g for g in js.get("Value") or [] if not g.get("SC")]
    print(host, "spiele", len(games))
    for g in games[:1]:
        gj = requests.get(f"{host}/service-api/LineFeed/GetGameZip", params={"id": str(g["I"]), "lng": "en", "isSubGames": "true", "GroupEvents": "true", "countevents": "250", "grMode": "2"}, headers=UA, timeout=30).json()
        v = gj.get("Value") or {}
        print("SPIEL", v.get("O1"), "-", v.get("O2"), v.get("L"))
        for grp in v.get("GE") or []:
            if grp.get("G") != 33: continue
            evs = [e for sub in grp.get("E") or [] for e in sub]
            print(" G33", sorted({e.get("T") for e in evs}), [(e.get("T"), e.get("P"), e.get("C")) for e in evs])
    break
