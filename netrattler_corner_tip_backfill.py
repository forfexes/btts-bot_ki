"""Holt fuer offene Ecken-Tipps die gemessenen Ecken bei API-Football (/fixtures/statistics)
und schreibt sie in netrattler_api_corner_history. Zuordnung nur eindeutig: beide Teams
per Vereinsidentitaet gleich, Datum +-1 Tag, genau ein Spiel. Nichts wird geschaetzt."""
import os, time, requests
from datetime import date, timedelta
from netrattler_crest_identity import identity
from netrattler_apif_history import corner_row

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CTB_MAX_CALLS", "1500"))
DRY = os.getenv("DRY_RUN", "false") == "true"


def split_match(m):
    for sep in (" vs ", " - ", " v "):
        if sep in (m or ""):
            h, a = m.split(sep, 1)
            return h.strip(), a.strip()
    return None, None


def _same(a, b):
    """Gleiche Vereinsidentitaet oder ein Name enthaelt alle Woerter des anderen (min. 4 Zeichen)."""
    if not a or not b:
        return False
    if a == b:
        return True
    ta, tb = set(a.split()), set(b.split())
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return sum(len(w) for w in small) >= 4 and small <= big


def pick_fixture(fixtures, home, away):
    ih, ia = identity(home), identity(away)
    if not ih or not ia:
        return None
    done = [f for f in fixtures if f["fixture"]["status"]["short"] in ("FT", "AET", "PEN")]
    for strict in (True, False):
        test = (lambda x, y: x == y) if strict else _same
        hits = {f["fixture"]["id"]: f for f in done
                if test(identity(f["teams"]["home"]["name"]), ih) and test(identity(f["teams"]["away"]["name"]), ia)}
        if len(hits) == 1:
            return next(iter(hits.values()))
        if len(hits) > 1:
            return None
    return None


def main():
    sb = os.environ["SUPABASE_URL"].rstrip("/")
    k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    h = {"apikey": k, "Authorization": "Bearer " + k}
    ak = next(x.strip() for x in os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",") if x.strip())
    calls = 0

    def api(path, params):
        nonlocal calls
        if calls >= MAX_CALLS:
            raise RuntimeError("budget")
        calls += 1
        r = requests.get(BASE + path, headers={"x-apisports-key": ak}, params=params, timeout=40)
        r.raise_for_status(); time.sleep(0.12)
        return r.json().get("response", [])

    tips = requests.get(sb + "/rest/v1/tips", headers=h, timeout=60, params={
        "select": "date,match", "status": "eq.pending", "market": "eq.corners", "limit": 3000}).json()
    day_cache, rows, nomatch = {}, {}, 0
    try:
        for t in tips:
            home, away = split_match(t.get("match"))
            if not home or not t.get("date"):
                nomatch += 1; continue
            base = date.fromisoformat(str(t["date"])[:10])
            pool = []
            for d in (base - timedelta(days=1), base, base + timedelta(days=1)):
                if d >= date.today():
                    continue
                if d not in day_cache:
                    day_cache[d] = api("/fixtures", {"date": d.isoformat()})
                pool += day_cache[d]
            fx = pick_fixture(pool, home, away)
            if not fx:
                nomatch += 1; continue
            fid = fx["fixture"]["id"]
            if fid in rows:
                continue
            row = corner_row(api("/fixtures/statistics", {"fixture": fid}), fx)
            if row:
                rows[fid] = row
    except RuntimeError:
        print("API-Budget erreicht")
    if rows and not DRY:
        r = requests.post(sb + "/rest/v1/netrattler_api_corner_history", params={"on_conflict": "fixture_id"},
                          headers={**h, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"},
                          json=list(rows.values()), timeout=120)
        r.raise_for_status()
    print(f"Offene Ecken-Tipps {len(tips)} | Spiele mit gemessenen Ecken {len(rows)} | ohne eindeutiges Spiel {nomatch} | API-Calls {calls} | dry_run={DRY}")


if __name__ == "__main__":
    main()
