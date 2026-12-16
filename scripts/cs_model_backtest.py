"""Probe: Correct Score bei bwin und Pinnacle (nur lesen)."""
import re, sys, os, requests
sys.path.insert(0, os.getcwd())
from netrattler_source_discovery_v3 import BWIN, UA
H = UA if isinstance(UA, dict) else {"User-Agent": "Mozilla/5.0"}
try:
    fx = requests.get("https://sports.bwin.com/cds-api/bettingoffer/fixtures", headers=H, timeout=20,
                      params={**BWIN, "fixtureTypes": "Standard", "state": "Latest", "offerMapping": "Filtered", "sportIds": "4", "skip": "0", "take": "20"}).json().get("fixtures") or []
    fx = [f for f in fx if f.get("stage") == "PreMatch"] or fx
    f = requests.get("https://sports.bwin.com/cds-api/bettingoffer/fixture-view", headers=H, timeout=20,
                     params={**BWIN, "offerMapping": "All", "fixtureIds": fx[0]["id"], "state": "Latest"}).json().get("fixture") or {}
    ms = (f.get("games") or []) + (f.get("optionMarkets") or [])
    names = sorted({str((g.get("name") or {}).get("value") or "") for g in ms})
    print("BWIN", (f.get("name") or {}).get("value"), len(ms), [n for n in names if "score" in n.lower()][:10])
    for g in ms:
        if str((g.get("name") or {}).get("value") or "").lower() in ("correct score", "exact score"):
            res = g.get("results") or g.get("options") or []
            print("BWIN CS", [((r.get("name") or {}).get("value"), r.get("odds") or (r.get("price") or {}).get("odds")) for r in res[:8]])
            break
except Exception as e:
    print("BWIN fehler", type(e).__name__, e)
try:
    key = re.search(r'X-API-Key":"([^"]+)"', open("netrattler_source_probe.py").read()).group(1)
    PH = {"User-Agent": "Mozilla/5.0", "x-api-key": key, "Referer": "https://www.pinnacle.com/", "Origin": "https://www.pinnacle.com"}
    mu = requests.get("https://guest.api.arcadia.pinnacle.com/0.1/sports/29/matchups", headers=PH, params={"withSpecials": "true", "brandId": "0"}, timeout=30).json()
    sp = [m for m in mu if m.get("type") == "special"]
    cats = sorted({str((m.get("special") or {}).get("category")) + "|" + str((m.get("special") or {}).get("description"))[:40] for m in sp})
    cs = [m for m in sp if str((m.get("special") or {}).get("description")) == "Correct Score"][:1]
    for m in cs:
        print("PIN CS", (m.get("parent") or {}).get("participants"), (m.get("parent") or {}).get("startTime"), m.get("id"),
              [(p.get("id"), p.get("name")) for p in m.get("participants", [])[:6]])
        pr = requests.get(f"https://guest.api.arcadia.pinnacle.com/0.1/matchups/{m['id']}/markets/straight", headers=PH, timeout=30).json()
        print("PIN PREIS", [(x.get("participantId"), x.get("price")) for mk in pr for x in mk.get("prices", [])][:6])
    print("PIN kategorien", sorted({c.split("|")[0] for c in cats}), [c for c in cats if "correct" in c.lower() or "exact" in c.lower()][:10])
except Exception as e:
    print("PIN fehler", type(e).__name__, e)
