"""Sammelt echte Exact-Score-Quoten (API-Football, bet=10) als Snapshots in netrattler_cs_odds
und traegt spaeter die Endstaende nach. Erzeugt keine Tipps und sendet nichts."""
import os, time, requests
from datetime import datetime, timedelta, timezone

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CS_MAX_CALLS", "250"))
DAYS = int(os.getenv("CS_DAYS", "2"))
BACK = int(os.getenv("CS_BACK_DAYS", "0"))  # vergangene Tage: letzte Vorspiel-Quoten + Endstand


def best_prices(books):
    """{book:{score:odd}} -> {score:[best_odd, book]} (nur Quoten > 1)."""
    best = {}
    for book, scores in books.items():
        for score, odd in scores.items():
            if odd > 1 and (score not in best or odd > best[score][0]):
                best[score] = [odd, book]
    return best


def parse_books(item):
    books = {}
    for bm in item.get("bookmakers") or []:
        for bet in bm.get("bets") or []:
            if bet.get("id") != 10:
                continue
            vals = {}
            for v in bet.get("values") or []:
                s = str(v.get("value") or "").strip()
                try:
                    o = float(v.get("odd"))
                except (TypeError, ValueError):
                    continue
                if ":" in s and o > 1:
                    vals[s] = o
            if vals:
                books[bm.get("name") or str(bm.get("id"))] = vals
    return books


class Collector:
    def __init__(self):
        self.sb = os.environ["SUPABASE_URL"].rstrip("/")
        k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
        self.h = {"apikey": k, "Authorization": "Bearer " + k}
        keys = os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",")
        self.ak = next(x.strip() for x in keys if x.strip())
        self.calls = 0

    def api(self, path, params):
        if self.calls >= MAX_CALLS:
            raise RuntimeError("budget")
        self.calls += 1
        r = requests.get(BASE + path, headers={"x-apisports-key": self.ak}, params=params, timeout=40)
        r.raise_for_status()
        time.sleep(0.15)
        return r.json()

    def upsert(self, rows):
        # API-Seiten koennen dasselbe Spiel doppelt liefern; Postgres bricht den ganzen
        # Upsert ab, wenn ein Konfliktschluessel zweimal im selben Statement steht.
        rows = list({(x["fixture_id"], x["captured_at"]): x for x in rows}.values())
        for i in range(0, len(rows), 200):
            for attempt in range(4):  # Supabase 5xx ist meist kurzfristig: erneut versuchen
                r = requests.post(self.sb + "/rest/v1/netrattler_cs_odds", params={"on_conflict": "fixture_id,captured_at"},
                                  headers={**self.h, "Content-Type": "application/json",
                                           "Prefer": "resolution=merge-duplicates,return=minimal"},
                                  json=rows[i:i + 200], timeout=60)
                if r.status_code < 500:
                    break
                time.sleep(10 * (attempt + 1))
            r.raise_for_status()

    def snapshot(self):
        now = datetime.now(timezone.utc)
        stamp = now.replace(second=0, microsecond=0).isoformat()
        rows = []
        for d in range(-BACK, DAYS):
            past = d < 0
            day = (now + timedelta(days=d)).date().isoformat()
            ok = ("FT", "AET", "PEN") if past else ("NS",)
            fx = {f["fixture"]["id"]: f for f in self.api("/fixtures", {"date": day}).get("response", [])
                  if f["fixture"]["status"]["short"] in ok}
            page, total = 1, 1
            while page <= total:
                js = self.api("/odds", {"date": day, "bet": 10, "page": page})
                total = int((js.get("paging") or {}).get("total") or 1)
                for item in js.get("response", []):
                    fid = item["fixture"]["id"]
                    f = fx.get(fid)
                    if not f:
                        continue
                    ko = datetime.fromisoformat(f["fixture"]["date"].replace("Z", "+00:00"))
                    if not past and ko <= now:
                        continue
                    g = (f.get("score") or {}).get("fulltime") or {}
                    if past and (g.get("home") is None or g.get("away") is None):
                        continue
                    books = parse_books(item)
                    if not books:
                        continue
                    rows.append(dict(fixture_id=fid, captured_at=stamp, kickoff=ko.isoformat(),
                                     league_id=f["league"]["id"], league=f["league"]["name"],
                                     country=f["league"]["country"], home=f["teams"]["home"]["name"],
                                     away=f["teams"]["away"]["name"], books=books, best=best_prices(books),
                                     ft_home=g.get("home") if past else None, ft_away=g.get("away") if past else None))
                page += 1
        self.upsert(rows)
        return len(rows)

    def results(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        r = requests.get(self.sb + "/rest/v1/netrattler_cs_odds", headers=self.h, timeout=60,
                         params={"select": "fixture_id", "ft_home": "is.null", "kickoff": f"lt.{cutoff}", "limit": 2000})
        r.raise_for_status()
        ids = sorted({x["fixture_id"] for x in r.json()})
        done = 0
        for i in range(0, len(ids), 20):
            js = self.api("/fixtures", {"ids": "-".join(map(str, ids[i:i + 20]))})
            for f in js.get("response", []):
                if f["fixture"]["status"]["short"] not in ("FT", "AET", "PEN"):
                    continue
                g = f.get("score", {}).get("fulltime") or {}
                if g.get("home") is None or g.get("away") is None:
                    continue
                w = requests.patch(self.sb + "/rest/v1/netrattler_cs_odds", headers={**self.h, "Content-Type": "application/json",
                                   "Prefer": "return=minimal"}, params={"fixture_id": f"eq.{f['fixture']['id']}"},
                                   json={"ft_home": g["home"], "ft_away": g["away"]}, timeout=60)
                w.raise_for_status()
                done += 1
        return done


if __name__ == "__main__":
    c = Collector()
    try:
        n = c.snapshot()
    except RuntimeError:
        n = "budget"
    try:
        m = c.results()
    except RuntimeError:
        m = "budget"
    print(f"CS-Snapshot: {n} Spiele mit Quoten | Endstaende nachgetragen: {m} | API-Calls {c.calls}")
