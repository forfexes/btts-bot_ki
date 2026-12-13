"""Read-only probe: public TotalCorner pages (robots.txt allows /league/view/). No login, no writes."""
import re, time, requests
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36", "Accept": "text/html"}
def get(u):
    r = requests.get(u, headers=UA, timeout=25); print("GET", u, r.status_code, len(r.text)); return r
r = get("https://www.totalcorner.com/league/view/59")
if r.ok:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S)
    print("tr rows:", len(rows))
    for row in rows[3:7]:
        print("ROW:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", row))[:220])
    print("page links:", sorted(set(re.findall(r'href="([^"]*league/view/59[^"]*)"', r.text)))[:12])
time.sleep(3)
h = get("https://www.totalcorner.com/")
if h.ok:
    links = re.findall(r'href="([^"]*/league/(?:view|country)[^"]*)"[^>]*>([^<]{2,60})<', h.text)
    for href, name in links:
        if re.search(r"egypt|indonesia|thailand|india|saudi|iran|qatar", (href + name).lower()):
            print("LEAGUE:", name.strip(), href)
    print("total league links:", len(links))
