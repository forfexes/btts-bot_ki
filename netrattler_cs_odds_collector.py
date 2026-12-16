import re
"""Sammelt echte Exact-Score-Quoten (API-Football, bet=10) als Snapshots in netrattler_cs_odds
und traegt spaeter die Endstaende nach. Erzeugt keine Tipps und sendet nichts."""
import os, time, requests
from datetime import datetime, timedelta, timezone

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CS_MAX_CALLS", "250"))
DAYS = int(os.getenv("CS_DAYS", "2"))
BACK = int(os.getenv("CS_BACK_DAYS", "0"))  # vergangene Tage: letzte Vorspiel-Quoten + Endstand
X1_HOSTS = [h.strip() for h in os.getenv("ONEX_HOSTS", "https://22bet.com,https://melbet.com,https://betwinner.com").split(",") if h.strip()]
X1_UA = {"User-Agent": "Mozilla/5.0"}


def x1_scores(game):
    """1xBet/22bet LineFeed: Gruppe G=33, Typ T=731, P = Heim + Gast/1000 (P fehlt = 0:0)."""
    out = {}
    for grp in game.get("GE") or []:
        if grp.get("G") != 33:
            continue
        for sub in grp.get("E") or []:
            for e in sub:
                if e.get("T") != 731 or not e.get("C") or e["C"] <= 1:
                    continue
                p = round(float(e.get("P") or 0), 3)
                h = int(p); a = int(round((p - h) * 1000))
                out[f"{h}:{a}"] = float(e["C"])
    return out


def x1_games():
    """Kommende Fussballspiele der 1xBet-Plattform (erster erreichbarer Spiegel)."""
    for host in X1_HOSTS:
        try:
            base = {"sports": "1", "lng": "en", "mode": "4", "country": "1", "getEmpty": "true"}
            resp = requests.get(f"{host}/service-api/LineFeed/Get1x2_VZip", params={**base, "count": os.getenv("CS_X1_COUNT", "20")},
                                headers=X1_UA, timeout=30)
            games = (resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}).get("Value") or []
            if not games:
                print("22bet Antwort", host, resp.status_code, resp.text[:150].replace("\n", " "), flush=True)
            if not games:
                print("22bet leer", host, flush=True)
                continue
            seen = {g.get("I") for g in games}
            try:
                champs = requests.get(f"{host}/service-api/LineFeed/GetChampsZip", params={"sport": "1", "lng": "en", "country": "1"},
                                      headers=X1_UA, timeout=30).json().get("Value") or []
            except Exception as e:
                print("22bet Ligenliste", host, type(e).__name__, flush=True); champs = []
            for ch in sorted(champs, key=lambda c: -(c.get("GC") or 0))[:int(os.getenv("CS_X1_CHAMPS", "150"))]:
                try:
                    more = requests.get(f"{host}/service-api/LineFeed/Get1x2_VZip", params={**base, "champs": str(ch.get("LI")), "count": "20"},
                                        headers=X1_UA, timeout=30).json().get("Value") or []
                except Exception:
                    continue
                for g in more:
                    if g.get("I") not in seen:
                        seen.add(g.get("I")); games.append(g)
                time.sleep(0.1)
            return host, [g for g in games if not g.get("SC") and g.get("S")]
        except Exception as e:
            print("22bet", host, type(e).__name__, str(e)[:120], flush=True)
            continue
    return None, []


SM = "https://api.smarkets.com/v3"


def sm_events(limit_pages=10):
    """Kommende Smarkets-Fussballspiele (oeffentliche API, ohne Schluessel)."""
    out, params = [], {"type": "football_match", "state": "upcoming", "limit": 300, "sort": "start_datetime,id"}
    url = SM + "/events/"
    for _ in range(limit_pages):
        try:
            js = requests.get(url, params=params, headers=X1_UA, timeout=30).json()
        except Exception as e:
            print("smarkets Ereignisse", type(e).__name__, flush=True); break
        for e in js.get("events") or []:
            name = str(e.get("name") or "")
            if " vs " in name and e.get("start_datetime"):
                h, a = [x.strip() for x in name.split(" vs ", 1)]
                ts = datetime.fromisoformat(e["start_datetime"].replace("Z", "+00:00")).timestamp()
                out.append({"I": e["id"], "O1": h, "O2": a, "S": ts})
        nxt = (js.get("pagination") or {}).get("next_page")
        if not nxt:
            break
        url, params = SM + "/events/" + nxt if nxt.startswith("?") else nxt, None
    return out


def sm_scores(event_id):
    """Correct score: Kaufpreis (offers) in Basispunkten Wahrscheinlichkeit -> Dezimalquote 10000/Preis."""
    mk = requests.get(f"{SM}/events/{event_id}/markets/", headers=X1_UA, timeout=30).json().get("markets") or []
    cs = [m for m in mk if str(m.get("name")).lower() == "correct score"]
    if not cs:
        return {}
    mid = cs[0]["id"]
    ct = requests.get(f"{SM}/markets/{mid}/contracts/", headers=X1_UA, timeout=30).json().get("contracts") or []
    qt = requests.get(f"{SM}/markets/{mid}/quotes/", headers=X1_UA, timeout=30).json() or {}
    out = {}
    for c in ct:
        slug = str(c.get("slug") or "")
        if "-" not in slug:
            continue
        h, a = slug.split("-", 1)
        if not (h.isdigit() and a.isdigit()):
            continue
        offers = (qt.get(str(c.get("id"))) or {}).get("offers") or []
        if offers and offers[0].get("price"):
            out[f"{int(h)}:{int(a)}"] = round(10000 / float(offers[0]["price"]), 2)
    return out


PIN = "https://guest.api.arcadia.pinnacle.com/0.1"


def _pin_headers():
    return {"User-Agent": "Mozilla/5.0", "x-api-key": os.getenv("PINNACLE_GUEST_KEY", ""),
            "Referer": "https://www.pinnacle.com/", "Origin": "https://www.pinnacle.com"}


def american_to_decimal(a):
    a = float(a)
    return round(1 + a / 100, 3) if a > 0 else round(1 + 100 / abs(a), 3)


def pin_events():
    """Pinnacle-Sonderwetten 'Correct Score' (Vollzeit) mit Heim/Gast aus dem Hauptspiel."""
    if not os.getenv("PINNACLE_GUEST_KEY"):
        print("pinnacle: kein PINNACLE_GUEST_KEY", flush=True)
        return []
    try:
        mu = requests.get(PIN + "/sports/29/matchups", headers=_pin_headers(), timeout=40,
                          params={"withSpecials": "true", "brandId": "0"}).json()
    except Exception as e:
        print("pinnacle", type(e).__name__, flush=True)
        return []
    out = []
    for m in mu if isinstance(mu, list) else []:
        sp = m.get("special") or {}
        if m.get("type") != "special" or sp.get("description") != "Correct Score":
            continue
        par = m.get("parent") or {}
        side = {p.get("alignment"): p.get("name") for p in par.get("participants") or []}
        start = par.get("startTime") or m.get("startTime")
        if not (side.get("home") and side.get("away") and start):
            continue
        ts = datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()
        names = {p["id"]: p.get("name") for p in m.get("participants") or [] if p.get("id")}
        out.append({"I": m["id"], "O1": side["home"], "O2": side["away"], "S": ts, "names": names})
    return out


def pin_scores(ev):
    """Teilnehmer 'Heim X, Gast Y' + amerikanische Preise -> {'X:Y': Dezimalquote}."""
    pr = requests.get(f"{PIN}/matchups/{ev['I']}/markets/straight", headers=_pin_headers(), timeout=30).json()
    out = {}
    for mk in pr if isinstance(pr, list) else []:
        for x in mk.get("prices") or []:
            label = ev["names"].get(x.get("participantId")) or ""
            sc = re.findall(r"(\d+)\s*(?:,|$)", label)
            if len(sc) == 2 and x.get("price") is not None:
                out[f"{int(sc[0])}:{int(sc[1])}"] = american_to_decimal(x["price"])
    return out


def x1_match(rows, games, ident):
    """Ordnet 1xBet-Spiele eindeutig zu: gleiche Teamnamen (normalisiert) und Anstoss +-3 h."""
    idx = {}
    for g in games:
        idx.setdefault((ident(g.get("O1")), ident(g.get("O2"))), []).append(g)
    pairs = []
    for r in rows:
        ko = datetime.fromisoformat(r["kickoff"]).timestamp()
        cand = [g for g in idx.get((ident(r["home"]), ident(r["away"])), []) if abs(g["S"] - ko) <= 3 * 3600]
        if len(cand) == 1:
            pairs.append((r, cand[0]))
    return pairs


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
                if getattr(r, "status_code", 200) < 500:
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
        self.add_x1([r for r in rows if r["ft_home"] is None])
        self.upsert(rows)
        return len(rows)

    def add_x1(self, rows):
        """Ergaenzt kommende Spiele um 22bet/1xBet-Exact-Score-Quoten (kostenlos, ohne Schluessel)."""
        if not rows or os.getenv("CS_X1", "1") != "1":
            return 0
        try:
            from netrattler_crest_identity import identity
        except Exception:
            identity = lambda n: " ".join(str(n or "").lower().split())
        host, games = x1_games()
        print("22bet Spiele", host, len(games), flush=True)
        added = 0
        for r, g in x1_match(rows, games, identity):
            try:
                v = requests.get(f"{host}/service-api/LineFeed/GetGameZip", headers=X1_UA, timeout=30,
                                 params={"id": str(g["I"]), "lng": "en", "isSubGames": "true", "GroupEvents": "true",
                                         "countevents": "250", "grMode": "2"}).json().get("Value") or {}
            except Exception:
                continue
            sc = x1_scores(v)
            if len(sc) >= 10:
                r["books"]["22bet"] = sc
                r["best"] = best_prices(r["books"])
                added += 1
            time.sleep(0.15)
        print("22bet Exact-Score ergaenzt:", added, "von", len(rows), flush=True)
        self.add_sm(rows, identity)
        return added

    def add_sm(self, rows, identity):
        """Ergaenzt kommende Spiele um Smarkets-Correct-Score (Boersenpreise, kostenlos)."""
        if os.getenv("CS_SMARKETS", "1") != "1":
            return 0
        added = 0
        for r, g in x1_match(rows, sm_events(), identity):
            try:
                sc = sm_scores(g["I"])
            except Exception:
                continue
            if len(sc) >= 10:
                r["books"]["smarkets"] = sc
                r["best"] = best_prices(r["books"])
                added += 1
            time.sleep(0.2)
        print("Smarkets Exact-Score ergaenzt:", added, "von", len(rows), flush=True)
        self.add_pin(rows, identity)
        return added

    def add_pin(self, rows, identity):
        """Ergaenzt kommende Spiele um Pinnacle-Correct-Score (oeffentliche Gast-Schnittstelle)."""
        added = 0
        for r, g in x1_match(rows, pin_events(), identity):
            try:
                sc = pin_scores(g)
            except Exception:
                continue
            if len(sc) >= 10:
                r["books"]["pinnacle"] = sc
                r["best"] = best_prices(r["books"])
                added += 1
            time.sleep(0.2)
        print("Pinnacle Exact-Score ergaenzt:", added, "von", len(rows), flush=True)
        return added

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
