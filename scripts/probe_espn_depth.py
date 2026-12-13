"""Read-only: what does ESPN deliver per finished match? No writes, no secrets."""
import json, requests
H = {"User-Agent": "Mozilla/5.0 Chrome/131", "Accept": "application/json"}
B = "https://site.api.espn.com/apis/site/v2/sports/soccer"
def get(u):
    r = requests.get(u, headers=H, timeout=25); r.raise_for_status(); return r.json()
for slug, day in (("ger.1","20261212"),("eng.1","20261212"),("egy.1","20261212"),("idn.1","20261212"),
                  ("tha.1","20261212"),("ind.1","20261212"),("bel.1","20261212"),("eng.2","20261212"),("ned.1","20261212")):
    try:
        evs = get("%s/%s/scoreboard?dates=%s" % (B, slug, day)).get("events", [])
    except Exception as e:
        print(slug, "ERR", type(e).__name__, str(e)[:60]); continue
    done = [e for e in evs if e.get("status",{}).get("type",{}).get("state") == "post"]
    print("== %s events=%d finished=%d" % (slug, len(evs), len(done)))
    if not done: continue
    s = get("%s/%s/summary?event=%s" % (B, slug, done[0]["id"]))
    print("  keys:", sorted(s.keys()))
    teams = s.get("boxscore",{}).get("teams",[])
    print("  team stats:", sorted({x["name"] for t in teams for x in t.get("statistics",[])}))
    ros = s.get("rosters",[])
    print("  rosters:", len(ros), "players:", sum(len(r.get("roster",[])) for r in ros))
    if ros and ros[0].get("roster"):
        p = ros[0]["roster"][0]
        print("  player keys:", sorted(p.keys()), "stats:", sorted(x["name"] for x in p.get("stats",[])))
    print("  officials:", [o.get("displayName") for o in s.get("gameInfo",{}).get("officials",[])])
    print("  commentary/keyEvents:", len(s.get("keyEvents",[])), "odds:", bool(s.get("odds") or s.get("pickcenter")))
    print("  headToHead/standings:", "standings" in s, "format:", bool(s.get("format")))
