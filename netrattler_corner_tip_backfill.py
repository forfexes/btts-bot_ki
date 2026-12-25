"""Holt fuer offene Ecken-Tipps die gemessenen Ecken bei API-Football (/fixtures/statistics)
und schreibt sie in netrattler_api_corner_history. Zuordnung nur eindeutig: beide Teams
per Vereinsidentitaet gleich, Datum +-1 Tag, genau ein Spiel. Nichts wird geschaetzt."""
import os, time, requests
from datetime import date, timedelta
from netrattler_crest_identity import identity
from netrattler_apif_history import corner_row, _record_fixture_copy, _native_fixture_id

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CTB_MAX_CALLS", "1500"))
DRY = os.getenv("DRY_RUN", "false") == "true"


class _BudgetReached(RuntimeError):
    pass


def split_match(m):
    for sep in (" vs ", " - ", " v "):
        if sep in (m or ""):
            h, a = m.split(sep, 1)
            return h.strip(), a.strip()
    return None, None


def pick_fixture(fixtures, home, away, *, known_conflicts=()):
    ih, ia = identity(home), identity(away)
    if not ih or not ia or ih == ia:
        return None

    # Inventory every native copy before filtering status/team labels. Two
    # different payloads for the same ID cannot prove one exact fixture.
    seen, conflicts = {}, set(known_conflicts)
    for fx in fixtures:
        _record_fixture_copy(fx, seen, conflicts)

    hits = {}
    for fx in fixtures:
        fid = _native_fixture_id(fx)
        if fid is None:
            continue
        try:
            status = fx["fixture"]["status"]["short"]
            ordered = (identity(fx["teams"]["home"]["name"]), identity(fx["teams"]["away"]["name"]))
        except (KeyError, TypeError, AttributeError):
            continue
        # AET/PEN competitors still make the ordered fixture ambiguous;
        # the shared measurement parser supports regulation FT only.
        if status in ("FT", "AET", "PEN") and ordered == (ih, ia):
            hits[fid] = fx
    if len(hits) != 1:
        return None
    fid, fx = next(iter(hits.items()))
    if fid in conflicts or fx["fixture"]["status"]["short"] != "FT":
        return None
    return fx


def main():
    sb = os.environ["SUPABASE_URL"].rstrip("/")
    k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    h = {"apikey": k, "Authorization": "Bearer " + k}
    ak = next(x.strip() for x in os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",") if x.strip())
    calls = 0

    def api(path, params):
        nonlocal calls
        if calls >= MAX_CALLS:
            raise _BudgetReached("budget")
        calls += 1
        r = requests.get(BASE + path, headers={"x-apisports-key": ak}, params=params, timeout=40)
        r.raise_for_status(); time.sleep(0.12)
        body = r.json()
        if (not isinstance(body, dict) or body.get("errors") not in ([], {})
                or not isinstance(body.get("response"), list)
                or not all(isinstance(row, dict) for row in body["response"])):
            raise ValueError("API-Football response not verified")
        return body["response"]

    response = requests.get(sb + "/rest/v1/tips", headers=h, timeout=60, params={
        "select": "date,match", "status": "eq.pending", "market": "eq.corners", "limit": 3000})
    response.raise_for_status()
    tips = response.json()
    if not isinstance(tips, list) or not all(isinstance(t, dict) for t in tips):
        raise ValueError("Pending corner tips response not verified")
    day_cache, rows, nomatch = {}, {}, 0
    seen_fixtures, fixture_conflicts, attempted = {}, set(), set()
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
                    for item in day_cache[d]:
                        fid = _record_fixture_copy(item, seen_fixtures, fixture_conflicts)
                        if fid in fixture_conflicts:
                            # A later cached day can invalidate an earlier row.
                            rows.pop(fid, None)
                pool += day_cache[d]
            fx = pick_fixture(pool, home, away, known_conflicts=fixture_conflicts)
            if not fx:
                nomatch += 1; continue
            fid = fx["fixture"]["id"]
            if fid in attempted:
                continue
            attempted.add(fid)
            row = corner_row(api("/fixtures/statistics", {"fixture": fid}), fx)
            if row:
                rows[fid] = row
    except _BudgetReached:
        print("API-Budget erreicht")
    if rows and not DRY:
        r = requests.post(sb + "/rest/v1/netrattler_api_corner_history", params={"on_conflict": "fixture_id"},
                          headers={**h, "Content-Type": "application/json", "Prefer": "resolution=ignore-duplicates,return=minimal"},
                          json=list(rows.values()), timeout=120)
        r.raise_for_status()
    print(f"Offene Ecken-Tipps {len(tips)} | Spiele mit gemessenen Ecken {len(rows)} | ohne eindeutiges Spiel {nomatch} | API-Calls {calls} | dry_run={DRY} | Konflikt-IDs {len(fixture_conflicts)}")


if __name__ == "__main__":
    main()
