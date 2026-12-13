"""Read-only reachability probe from a GitHub runner. No Supabase, no Telegram, no secrets."""
import sys
import requests
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
      "Accept": "application/json"}
DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-12-12"
def probe(name, url, check):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        info = ""
        if r.ok:
            try: info = check(r.json())
            except Exception as e: info = "parse-error " + type(e).__name__
        print("%-22s HTTP %s %s" % (name, r.status_code, info))
    except Exception as e:
        print("%-22s ERR %s" % (name, type(e).__name__))
probe("sofascore", "https://api.sofascore.com/api/v1/sport/football/scheduled-events/" + DAY,
      lambda j: "events=%d" % len(j.get("events", [])))
probe("fotmob", "https://www.fotmob.com/api/matches?date=" + DAY.replace("-", ""),
      lambda j: "leagues=%d" % len(j.get("leagues", [])))
probe("espn", "https://site.api.espn.com/apis/site/v2/sports/soccer/ger.1/scoreboard?dates=" + DAY.replace("-", ""),
      lambda j: "events=%d" % len(j.get("events", [])))
probe("thesportsdb", "https://www.thesportsdb.com/api/v1/json/3/eventsday.php?d=%s&s=Soccer" % DAY,
      lambda j: "events=%d" % len(j.get("events") or []))
probe("wikidata", "https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en&search=West+Ham+United",
      lambda j: "hits=%d" % len(j.get("search", [])))
