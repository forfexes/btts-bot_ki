"""Sammelt echte Exact-Score-Quoten (API-Football, bet=10) als Snapshots in netrattler_cs_odds
und traegt spaeter die Endstaende nach. Erzeugt keine Tipps und sendet nichts."""
import os, time, requests
import re
from datetime import datetime, timedelta, timezone
from netrattler_apif_history import HistoryQuotaGuard, HistoryQuotaPaused

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CS_MAX_CALLS", "250"))
DAYS = int(os.getenv("CS_DAYS", "2"))
BACK = int(os.getenv("CS_BACK_DAYS", "0"))  # vergangene Tage: letzte Vorspiel-Quoten + Endstand
X1_HOSTS = [h.strip() for h in os.getenv("ONEX_HOSTS", "https://22bet.com,https://melbet.com,https://betwinner.com").split(",") if h.strip()]
X1_UA = {"User-Agent": "Mozilla/5.0"}
X1_DENIAL_STATUSES = frozenset({401, 402, 403, 406, 429})
X1_STATE = {"denied": None}


def _x1_denied(response):
    status = getattr(response, "status_code", None)
    if type(status) is int and status in X1_DENIAL_STATUSES:
        X1_STATE["denied"] = status
        print(f"CS_OPTIONAL_SOURCE_STOP: HTTP {status}", flush=True)
        return True
    return False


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
        if X1_STATE["denied"] is not None:
            return None, []
        try:
            base = {"sports": "1", "lng": "en", "mode": "4", "country": "1", "getEmpty": "true"}
            resp = requests.get(f"{host}/service-api/LineFeed/Get1x2_VZip", params={**base, "count": os.getenv("CS_X1_COUNT", "20")},
                                headers=X1_UA, timeout=30)
            if _x1_denied(resp):
                return None, []
            games = (resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}).get("Value") or []
            if not games:
                print("22bet Antwort", host, resp.status_code, resp.text[:150].replace("\n", " "), flush=True)
            if not games:
                print("22bet leer", host, flush=True)
                continue
            seen = {g.get("I") for g in games}
            try:
                champs_response = requests.get(f"{host}/service-api/LineFeed/GetChampsZip", params={"sport": "1", "lng": "en", "country": "1"},
                                               headers=X1_UA, timeout=30)
                if _x1_denied(champs_response):
                    return None, []
                champs = champs_response.json().get("Value") or []
            except Exception as e:
                print("22bet Ligenliste", host, type(e).__name__, flush=True); champs = []
            for ch in sorted(champs, key=lambda c: -(c.get("GC") or 0))[:int(os.getenv("CS_X1_CHAMPS", "150"))]:
                try:
                    more_response = requests.get(f"{host}/service-api/LineFeed/Get1x2_VZip", params={**base, "champs": str(ch.get("LI")), "count": "20"},
                                                 headers=X1_UA, timeout=30)
                    if _x1_denied(more_response):
                        return None, []
                    more = more_response.json().get("Value") or []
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


def _positive_id(value):
    return type(value) is int and value > 0


def _cs_identity(kickoff, league_id, home, away):
    """Exactly the identity written by snapshot(), with timezone-normalized kickoff."""
    if (not isinstance(kickoff, str) or not _positive_id(league_id)
            or not isinstance(home, str) or not home.strip()
            or not isinstance(away, str) or not away.strip() or home == away):
        return None
    try:
        dt = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc), league_id, home, away


class Collector:
    def __init__(self):
        self.sb = os.environ["SUPABASE_URL"].rstrip("/")
        k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
        self.h = {"apikey": k, "Authorization": "Bearer " + k}
        keys = os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",")
        self.ak = next(x.strip() for x in keys if x.strip())
        self.calls = 0
        self.quota_guard = HistoryQuotaGuard()

    def _quota_get(self, path, params):
        guard = self.quota_guard
        if guard.stopped:
            guard.stop(guard.stopped)
        if self.calls >= MAX_CALLS:
            guard.stop("local_request_cap")
        self.calls += 1
        started = guard.clock()
        try:
            r = requests.get(BASE + path, headers={"x-apisports-key": self.ak},
                             params=params, timeout=guard.TIMEOUT, allow_redirects=False)
        except requests.RequestException:
            guard.stop("provider_transport_error")
        guard.observe(r, started, status=path == "/status")
        return r

    def api(self, path, params):
        if path not in ("/fixtures", "/odds"):
            raise ValueError("Unsupported Correct Score endpoint")
        guard = self.quota_guard
        if guard.stopped:
            guard.stop(guard.stopped)
        # This secondary collector shares the paid account. Verify the actual
        # provider subscription and daily headroom before spending any data call.
        if guard.snapshot is None:
            self._quota_get("/status", {})
        if self.calls + 1 < MAX_CALLS:
            guard.wait_for_refresh_window()
        if guard.refresh_needed():
            if self.calls + 1 >= MAX_CALLS:
                guard.stop("local_request_cap")
            guard.before_refresh()
            self._quota_get("/status", {})
        guard.before_data()
        r = self._quota_get(path, params)
        try:
            body = r.json()
        except ValueError:
            guard.stop("invalid_json")
        if (not isinstance(body, dict) or body.get("errors")
                or not isinstance(body.get("response"), list)):
            guard.stop("provider_response_error")
        return body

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
        print("22bet Spiele", host, len(games), [(g.get("O1"), g.get("O2"), g.get("S")) for g in games[:3]],
              [(r["home"], r["away"], r["kickoff"]) for r in rows[:3]], flush=True)
        added = 0
        for r, g in x1_match(rows, games, identity):
            if X1_STATE["denied"] is not None:
                break
            try:
                response = requests.get(f"{host}/service-api/LineFeed/GetGameZip", headers=X1_UA, timeout=30,
                                        params={"id": str(g["I"]), "lng": "en", "isSubGames": "true", "GroupEvents": "true",
                                                "countevents": "250", "grMode": "2"})
                if _x1_denied(response):
                    break
                v = response.json().get("Value") or {}
            except Exception:
                continue
            sc = x1_scores(v)
            if len(sc) >= 10:
                r["books"]["22bet"] = sc
                r["best"] = best_prices(r["books"])
                added += 1
            time.sleep(0.15)
        print("22bet Exact-Score ergaenzt:", added, "von", len(rows), flush=True)
        return added

    def _pending_snapshots(self, cutoff):
        """Finish the ordered read before any provider calls or writes.

        PostgREST can return fewer than the requested 2000 rows. A fixture
        with incompatible identities on different pages must stay blocked.
        """
        rows = []
        total = None
        for _ in range(50):
            r = requests.get(self.sb + "/rest/v1/netrattler_cs_odds",
                             headers={**self.h, "Prefer": "count=exact"}, timeout=60,
                             params={"select": "fixture_id,kickoff,league_id,home,away",
                                     "ft_home": "is.null", "ft_away": "is.null",
                                     "kickoff": f"lt.{cutoff.isoformat()}", "limit": 2000,
                                     "order": "fixture_id.asc,captured_at.asc", "offset": len(rows)})
            r.raise_for_status()
            page = r.json()
            span = r.headers.get("Content-Range", "")
            if not rows and page == [] and span == "*/0":
                return []
            match = re.fullmatch(r"([0-9]+)-([0-9]+)/([0-9]+)", span)
            if not match or not isinstance(page, list) or not page:
                break
            first, last, count = map(int, match.groups())
            if (first != len(rows) or last != first + len(page) - 1 or last >= count
                    or (total is not None and total != count)):
                break
            total = count
            rows.extend(page)
            if len(rows) == total:
                return rows
        print("CS_RESULT_READ_INCOMPLETE: skipped provider requests and updates", flush=True)
        return None

    def results(self):
        cutoff = datetime.now(timezone.utc) - timedelta(hours=3)
        rows = self._pending_snapshots(cutoff)
        if rows is None:
            return 0
        expected = {}
        for row in rows:
            if not isinstance(row, dict) or not _positive_id(row.get("fixture_id")):
                continue
            fid = row["fixture_id"]
            identity = _cs_identity(row.get("kickoff"), row.get("league_id"),
                                    row.get("home"), row.get("away"))
            # Duplicate snapshots with the same identity are expected. Conflicting or
            # incomplete identities poison this fixture for the current batch.
            if identity is None or identity[0] >= cutoff or (fid in expected and expected[fid] != identity):
                expected[fid] = None
            else:
                expected[fid] = identity
        ids = sorted(fid for fid, identity in expected.items() if identity is not None)
        print(f"CS_RESULT_INPUT snapshots={len(rows)} fixtures={len(expected)} "
              f"eligible={len(ids)} blocked={len(expected) - len(ids)}", flush=True)
        done = 0
        for i in range(0, len(ids), 20):
            batch = ids[i:i + 20]
            try:
                js = self.api("/fixtures", {"ids": "-".join(map(str, batch))})
            except HistoryQuotaPaused as exc:
                print(f"CS_APIF_PAUSED: {exc}", flush=True)
                break
            if not isinstance(js, dict) or js.get("errors") or not isinstance(js.get("response"), list):
                # Provider-declared failures (including quota) and invalid envelopes
                # halt this result pass. Preserve earlier successful PATCHes; no retry.
                break
            matches = {fid: [] for fid in batch}
            for f in js["response"]:
                if not isinstance(f, dict) or not isinstance(f.get("fixture"), dict):
                    continue
                fid = f["fixture"].get("id")
                if _positive_id(fid) and fid in matches:
                    matches[fid].append(f)
            for fid in batch:
                if len(matches[fid]) != 1:
                    continue
                f = matches[fid][0]
                try:
                    if f["fixture"]["status"]["short"] not in ("FT", "AET", "PEN"):
                        continue
                    identity = _cs_identity(f["fixture"]["date"], f["league"]["id"],
                                            f["teams"]["home"]["name"], f["teams"]["away"]["name"])
                    g = f["score"]["fulltime"]
                    home_score, away_score = g["home"], g["away"]
                except (KeyError, TypeError):
                    continue
                if identity != expected[fid] or any(type(g) is not int or g < 0 for g in (home_score, away_score)):
                    continue
                kickoff, league_id, home, away = identity
                # Exact identity filters also protect unselected snapshots and
                # concurrent settlements. Never overwrite a complete or partial score.
                w = requests.patch(self.sb + "/rest/v1/netrattler_cs_odds", headers={**self.h, "Content-Type": "application/json",
                                   "Prefer": "return=minimal"}, params={
                                       "fixture_id": f"eq.{fid}", "kickoff": f"eq.{kickoff.isoformat()}",
                                       "league_id": f"eq.{league_id}", "home": f"eq.{home}", "away": f"eq.{away}",
                                       "ft_home": "is.null", "ft_away": "is.null"},
                                   json={"ft_home": home_score, "ft_away": away_score}, timeout=60)
                w.raise_for_status()
                done += 1  # acknowledged fixture PATCH, not a database row count
        return done


if __name__ == "__main__":
    c = Collector()
    try:
        n = c.snapshot()
    except HistoryQuotaPaused as exc:
        print(f"CS_APIF_PAUSED: {exc}", flush=True)
        n = "paused"
    except RuntimeError:
        n = "budget"
    if c.quota_guard.stopped:
        m = "paused"
    else:
        try:
            m = c.results()
        except RuntimeError:
            m = "budget"
    print(f"CS-Snapshot: {n} Spiele mit Quoten | Endstaende nachgetragen: {m} (PATCH-Bestaetigungen, keine Zeilenzahl) | API-Calls {c.calls}")
