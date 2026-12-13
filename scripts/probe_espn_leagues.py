"""Read-only: which leagues does ESPN list, and do finished matches carry wonCorners?"""
import requests
H = {"User-Agent": "Mozilla/5.0 Chrome/131", "Accept": "application/json"}
B = "https://site.api.espn.com/apis/site/v2/sports/soccer"
def get(u):
    r = requests.get(u, headers=H, timeout=25); r.raise_for_status(); return r.json()
want = ("egypt","indones","thai","india","saudi","turk","greece","portug","brazil","argent","mexic","japan","korea","austral","scotl","denmark","swed","norw","swiss","austri","poland","czech","ukrain")
try:
    ls = get("https://sports.core.api.espn.com/v2/sports/soccer/leagues?limit=1000")
    refs = [i.get("$ref","") for i in ls.get("items",[])]
    print("core league refs:", len(refs))
    slugs = [r.split("/leagues/")[1].split("?")[0] for r in refs if "/leagues/" in r]
except Exception as e:
    print("core list ERR", type(e).__name__); slugs = []
print("slugs sample:", slugs[:15])
hits = [s for s in slugs if any(w in s for w in ("egy","idn","tha","ind.","sau","tur","gre","por","bra","arg","mex","jpn","kor","aus","sco","den","swe","nor","sui","aut","pol","cze","ukr","rsa","mar","tun","alg"))]
print("candidate slugs:", hits)
for slug in hits[:40]:
    try:
        sb = get("%s/%s/scoreboard" % (B, slug))
        name = (sb.get("leagues") or [{}])[0].get("name")
        evs = sb.get("events", [])
        done = [e for e in evs if e.get("status",{}).get("type",{}).get("state") == "post"]
        corners = None
        if done:
            s = get("%s/%s/summary?event=%s" % (B, slug, done[0]["id"]))
            names = {x["name"] for t in s.get("boxscore",{}).get("teams",[]) for x in t.get("statistics",[])}
            corners = "wonCorners" in names
        print("%-10s %-34s events=%d finished=%d corners=%s" % (slug, name, len(evs), len(done), corners))
    except Exception as e:
        print("%-10s ERR %s" % (slug, type(e).__name__))
for slug in ("ger.1","eng.1","esp.1","ita.1","fra.1","ned.1","eng.2","ger.2"):
    try:
        sb = get("%s/%s/scoreboard?dates=20261212" % (B, slug))
        done = [e for e in sb.get("events", []) if e.get("status",{}).get("type",{}).get("state") == "post"]
        if not done: print(slug, "no finished"); continue
        s = get("%s/%s/summary?event=%s" % (B, slug, done[0]["id"]))
        names = {x["name"] for t in s.get("boxscore",{}).get("teams",[]) for x in t.get("statistics",[])}
        print("TOP", slug, "wonCorners" in names, "stats=%d" % len(names))
    except Exception as e:
        print("TOP", slug, "ERR", type(e).__name__)
