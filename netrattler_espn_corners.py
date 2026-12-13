"""ESPN -> netrattler_api_corner_history (corners + goals of finished matches). Read-only on ESPN.

Fills the measured corner history for leagues that API-Football no longer delivers.
fixture_id = ESPN_OFFSET + espn event id, so it can never collide with API-Football ids.
"""
import json, os, sys, time
from datetime import date, timedelta
import requests
from netrattler_espn_player_import import LEAGUES, BASE, get_json, Blocked

ESPN_OFFSET = 9_000_000_000
# ESPN slug -> API-Football league id (the id the corner-store reader filters on)
APIF_ID = {
    "eng.1": 39, "esp.1": 140, "ger.1": 78, "ita.1": 135, "fra.1": 61, "uefa.champions": 2, "uefa.europa": 3,
    "uefa.europa.conf": 848, "ned.1": 88, "por.1": 94, "tur.1": 203, "bel.1": 144, "sco.1": 179, "usa.1": 253,
    "mex.1": 262, "bra.1": 71, "bra.2": 72, "arg.1": 128, "aus.1": 188, "jpn.1": 98, "kor.1": 292,
    "sau.1": 307, "eng.2": 40, "ger.2": 79, "esp.2": 141, "ita.2": 136, "fra.2": 62, "eng.3": 41,
    "swe.1": 113, "nor.1": 103, "den.1": 119, "sui.1": 207, "aut.1": 218, "gre.1": 197, "chi.1": 265,
    "col.1": 239, "ecu.1": 242, "uru.1": 268, "par.1": 250, "per.1": 281, "chn.1": 169, "rsa.1": 288,
}
SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
PAUSE = float(os.getenv("ESPN_PAUSE_SEC", "0.4"))


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) and f >= 0 else None


def corner_row(summary, event, slug):
    """Row for netrattler_api_corner_history or None. Never invents zeros."""
    lid = APIF_ID.get(slug)
    if lid is None or not (((event.get("status") or {}).get("type") or {}).get("completed")):
        return None
    comp = ((summary.get("header") or {}).get("competitions") or [{}])[0]
    sides = {}
    for c in comp.get("competitors") or []:
        tid = str((c.get("team") or {}).get("id") or "")
        if c.get("homeAway") in ("home", "away") and tid:
            sides[c["homeAway"]] = dict(id=tid, name=(c.get("team") or {}).get("displayName"), goals=_num(c.get("score")))
    if set(sides) != {"home", "away"} or sides["home"]["id"] == sides["away"]["id"]:
        return None
    corners = {}
    for t in (summary.get("boxscore") or {}).get("teams") or []:
        tid = str((t.get("team") or {}).get("id") or "")
        for s in t.get("statistics") or []:
            if s.get("name") == "wonCorners":
                corners[tid] = _num(s.get("value", s.get("displayValue")))
    hc, ac = corners.get(sides["home"]["id"]), corners.get(sides["away"]["id"])
    gh, ga = sides["home"]["goals"], sides["away"]["goals"]
    if None in (hc, ac, gh, ga) or max(hc, ac) > 30 or not sides["home"]["name"] or not sides["away"]["name"]:
        return None
    day = str(event.get("date") or "")[:10]
    if len(day) != 10:
        return None
    return dict(fixture_id=ESPN_OFFSET + int(event["id"]), league_id=lid, match_date=day,
                home_team=sides["home"]["name"], away_team=sides["away"]["name"],
                home_corners=hc, away_corners=ac, home_goals=gh, away_goals=ga)


def upsert(rows):
    if not rows or not (SB and SK):
        return 0
    h = {"apikey": SK, "Authorization": "Bearer " + SK, "Content-Type": "application/json",
         "Prefer": "resolution=merge-duplicates,return=minimal"}
    n = 0
    for i in range(0, len(rows), 300):
        r = requests.post(SB + "/rest/v1/netrattler_api_corner_history?on_conflict=fixture_id", headers=h,
                          json=rows[i:i + 300], timeout=60)
        if r.status_code >= 300:
            print("upsert fehler", r.status_code, r.text[:200]); continue
        n += len(rows[i:i + 300])
    return n


def main():
    dry = "--dry" in sys.argv
    days = int(os.getenv("ESPN_DAYS", "3")); start = int(os.getenv("ESPN_START_OFFSET", "0"))
    events_n = skipped = written = 0
    blocked = None
    rows = []
    try:
        for back in range(start, start + days):
            d = (date.today() - timedelta(days=back)).strftime("%Y%m%d")
            day_rows = []
            for slug in APIF_ID:
                if slug not in LEAGUES:
                    continue
                sb = get_json("%s/%s/scoreboard" % (BASE, slug), {"dates": d})
                time.sleep(PAUSE)
                for ev in (sb or {}).get("events") or []:
                    if not ((ev.get("status") or {}).get("type") or {}).get("completed"):
                        continue
                    events_n += 1
                    js = get_json("%s/%s/summary" % (BASE, slug), {"event": ev.get("id")})
                    time.sleep(PAUSE)
                    row = corner_row(js or {}, ev, slug)
                    if row: day_rows.append(row)
                    else: skipped += 1
            rows.extend(day_rows)
            if not dry:
                written += upsert(day_rows)
    except Blocked as exc:
        blocked = str(exc)[:120]
        print("ESPN blockiert, Abbruch ohne Umgehung:", blocked)
    print(json.dumps(dict(probe="espn_corners", events=events_n, rows=len(rows), skipped_no_corners=skipped,
                          written=written, blocked=blocked)))


if __name__ == "__main__":
    main()
