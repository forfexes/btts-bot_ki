"""Holt fuer offene Ecken-Tipps die gemessenen Ecken bei API-Football (/fixtures/statistics)
und schreibt sie in netrattler_api_corner_history. Zuordnung nur eindeutig: beide Teams
per Vereinsidentitaet gleich, Datum +-1 Tag, genau ein Spiel. Nichts wird geschaetzt."""
import os, time, requests
from datetime import date, timedelta
from netrattler_crest_identity import identity
from netrattler_apif_history import corner_row, _record_fixture_copy, _native_fixture_id, HistoryQuotaPaused
from netrattler_apif_result_transport import ResultTransport

BASE = "https://v3.football.api-sports.io"
MAX_CALLS = int(os.getenv("CTB_MAX_CALLS", "1500"))
# A bounded rotating measurement window avoids spending every run on the
# same empty fixtures before a provider-counter pause. The quota guard is unchanged.
MEASUREMENT_BATCH = 40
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


CORNER_FIELDS = ("fixture_id","league_id","match_date","home_team","away_team",
                 "home_corners","away_corners","home_goals","away_goals")


def competition_matches(tip_league, fx):
    league = fx.get("league")
    if not isinstance(league, dict) or type(league.get("id")) is not int or league["id"] <= 0:
        return False
    country, name = league.get("country"), league.get("name")
    if not all(isinstance(x, str) and x.strip() for x in (country,name,tip_league)):
        return False
    clean = lambda x: " ".join(x.split()).casefold()
    return clean(tip_league) == clean(country + " - " + name)


def retained_exact(row, fx):
    if not isinstance(row, dict) or set(row) != set(CORNER_FIELDS):
        return False
    if any(type(row[k]) is not int or row[k] < 0 for k in ("home_corners","away_corners","home_goals","away_goals")):
        return False
    if any(type(row[k]) is not int or row[k] <= 0 for k in ("fixture_id","league_id")):
        return False
    try:
        h,a=fx["teams"]["home"]["id"],fx["teams"]["away"]["id"]
        payload=[{"team":{"id":tid},"statistics":[{"type":"Corner Kicks","value":value}]}
                 for tid,value in ((h,row["home_corners"]),(a,row["away_corners"]))]
        return corner_row(payload,fx)==row
    except (KeyError,TypeError):
        return False


def measurement_window(fids, batch, slot):
    """One deterministic, non-overlapping window per run on a stable ID set."""
    ordered = sorted(set(fids))
    if batch <= 0:
        raise ValueError("measurement batch must be positive")
    if len(ordered) <= batch:
        return ordered
    windows = (len(ordered) + batch - 1) // batch
    start = (slot % windows) * batch
    return ordered[start:start + batch]


def measurement_slot():
    # GitHub run_number increments on each new run; re-runs retain their slot.
    raw = os.getenv("GITHUB_RUN_NUMBER", "")
    if raw.isascii() and raw.isdecimal():
        return int(raw)
    # Local/manual fallback: two slots per UTC day, no persisted state.
    return int(time.time() // 43200)


def main():
    sb = os.environ["SUPABASE_URL"].rstrip("/")
    k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
    h = {"apikey": k, "Authorization": "Bearer " + k}
    ak = next(x.strip() for x in os.environ["API_FOOTBALL_KEYS"].replace("\n", ",").split(",") if x.strip())
    transport = ResultTransport(ak, MAX_CALLS, timeout=40)
    calls = 0
    date_calls = stats_calls = stats_empty = stats_rejected = stats_measured = 0

    def api(path, params):
        nonlocal calls, date_calls, stats_calls
        try:
            r = transport.fetch_response(path, params)
        except HistoryQuotaPaused:
            if transport.guard.stopped == 'local_request_cap':
                raise _BudgetReached("budget") from None
            raise
        finally:
            calls = transport.calls
        if path == "/fixtures":
            date_calls += 1
        elif path == "/fixtures/statistics":
            stats_calls += 1
        r.raise_for_status(); time.sleep(0.12)
        body = r.json()
        if (not isinstance(body, dict) or body.get("errors") not in ([], {})
                or not isinstance(body.get("response"), list)
                or not all(isinstance(row, dict) for row in body["response"])):
            raise ValueError("API-Football response not verified")
        return body["response"]

    response = requests.get(sb + "/rest/v1/tips", headers=h, timeout=60, params={
        "select": "date,match,league", "status": "eq.pending", "market": "eq.corners", "limit": 3000})
    response.raise_for_status()
    tips = response.json()
    if not isinstance(tips, list) or not all(isinstance(t, dict) for t in tips):
        raise ValueError("Pending corner tips response not verified")
    day_cache, rows, nomatch = {}, {}, 0
    selected, league_mismatch = {}, 0
    retained_hits, retained_conflicts = 0, 0
    seen_fixtures, fixture_conflicts = {}, set()
    phase = "inventory"
    measurement_processed = 0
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
                            selected.pop(fid, None)
                pool += day_cache[d]
            fx = pick_fixture(pool, home, away, known_conflicts=fixture_conflicts)
            if not fx:
                nomatch += 1; continue
            if not competition_matches(t.get("league"), fx):
                # Diagnostic only: store native fixture measurements independently,
                # never assert that they prove the original mislabeled tip.
                league_mismatch += 1
            fid = fx["fixture"]["id"]
            if fid not in fixture_conflicts:
                selected[fid] = fx

        # Inventory the unique native IDs first, then batch-read compact proof.
        phase = "retained"
        retained = {}
        fids = sorted(selected)
        for pos in range(0, len(fids), 100):
            chunk = fids[pos:pos+100]
            r = requests.get(sb + "/rest/v1/netrattler_api_corner_history",
                             headers=h, timeout=60, params={
                                 "select": ",".join(CORNER_FIELDS),
                                 "fixture_id": "in.(" + ",".join(map(str,chunk)) + ")",
                                 "limit": 2*len(chunk)})
            r.raise_for_status()
            batch = r.json()
            if (not isinstance(batch,list) or len(batch)>=2*len(chunk)
                    or not all(isinstance(row,dict) and type(row.get("fixture_id")) is int
                               and row["fixture_id"] in chunk for row in batch)):
                raise ValueError("Retained corner proof response not verified")
            for row in batch:
                retained.setdefault(row["fixture_id"],[]).append(row)

        phase = "measurement"
        missing = [fid for fid in fids if fid not in retained]
        slot = measurement_slot()
        window = measurement_window(missing, MEASUREMENT_BATCH, slot)
        print(f"CTB_WINDOW slot={slot} missing_native={len(missing)} "
              f"selected_for_measurement={len(window)} deferred={len(missing)-len(window)}")
        # Check every retained receipt, then request only the rotating subset
        # of native IDs still lacking retained evidence. All inventory and
        # conflict checks have completed before any measurement.
        for fid in [fid for fid in fids if fid in retained] + window:
            fx = selected[fid]
            if fid in retained:
                if len(retained[fid])==1 and retained_exact(retained[fid][0], fx):
                    retained_hits += 1
                else:
                    retained_conflicts += 1
                measurement_processed += 1
                continue
            stats = api("/fixtures/statistics", {"fixture": fid})
            row = corner_row(stats, fx)
            if not stats:
                stats_empty += 1
            elif row:
                stats_measured += 1
            else:
                stats_rejected += 1
            if row:
                rows[fid] = row
            measurement_processed += 1
    except _BudgetReached:
        print("API-Budget erreicht")
    except HistoryQuotaPaused:
        # The existing fail-closed contract discards all staged rows on a
        # provider quota pause. Report their count without changing it.
        try:
            remaining = len(fids) - measurement_processed if phase == "measurement" else "unknown"
            print(f"CTB_QUOTA_PAUSE phase={phase} local_attempts={calls} "
                  f"accepted_date_calls={date_calls} accepted_stats_calls={stats_calls} "
                  f"staged_rows_discarded={len(rows)} writes_attempted=0 "
                  f"unique_selected={len(selected)} measurement_remaining={remaining} "
                  f"stats_empty={stats_empty} stats_rejected={stats_rejected}")
        except Exception:
            pass  # The diagnostic must not replace the original failure.
        raise
    if rows and not DRY:
        r = requests.post(sb + "/rest/v1/netrattler_api_corner_history", params={"on_conflict": "fixture_id"},
                          headers={**h, "Content-Type": "application/json", "Prefer": "resolution=ignore-duplicates,return=minimal"},
                          json=list(rows.values()), timeout=120)
        r.raise_for_status()
    print(f"CTB_DIAG date_calls={date_calls} stats_calls={stats_calls} "
          f"unique_selected={len(selected)} stats_empty={stats_empty} "
          f"stats_rejected={stats_rejected} stats_measured={stats_measured}")
    print(f"Offene Ecken-Tipps {len(tips)} | Spiele mit gemessenen Ecken {len(rows)} | ohne eindeutiges Spiel {nomatch} | Wettbewerb unklar {league_mismatch} | retained_exact={retained_hits} | retained_conflict={retained_conflicts} | API-Calls {calls} | dry_run={DRY} | Konflikt-IDs {len(fixture_conflicts)}")


if __name__ == "__main__":
    main()

