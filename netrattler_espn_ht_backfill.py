"""Fill missing half-time scores of ESPN match_results rows from the ESPN public scoreboard (linescores),
falling back to the event summary when the scoreboard carries none.
Only real reported period-1 scores are written; nothing is estimated."""
import os, json, datetime as dt
import requests
_ESPN_LEAGUES = ("eng.1", "eng.2", "eng.3", "esp.1", "esp.2", "ger.1", "ger.2", "ita.1", "ita.2", "fra.1", "fra.2",
                 "ned.1", "por.1", "bel.1", "sco.1", "tur.1", "uefa.champions", "uefa.europa", "uefa.europa.conf",
                 "usa.1", "swe.1", "nor.1", "den.1", "aut.1", "sui.1", "gre.1")

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json"}


def _period_value(entry):
    for key in ("value", "displayValue"):
        v = (entry or {}).get(key)
        if isinstance(v, (int, float)):
            return int(v)
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
    return None


def ht_from_event(ev):
    """(home_ht, away_ht) from the first linescore period of a completed event, else None."""
    comp = (ev.get("competitions") or [{}])[0]
    if not (comp.get("status") or ev.get("status") or {}).get("type", {}).get("completed"):
        return None
    vals = {}
    for c in comp.get("competitors") or []:
        ls = c.get("linescores") or []
        if len(ls) < 2 or _period_value(ls[0]) is None:
            return None
        vals[c.get("homeAway")] = _period_value(ls[0])
    if "home" in vals and "away" in vals:
        return vals["home"], vals["away"]
    return None


def plausible_ht(ht, row):
    """A half-time score can never exceed the stored final score."""
    final = (row.get("home_score"), row.get("away_score"))
    return all(f is None or h <= int(f) for h, f in zip(ht, final))


def _report(stats):
    try:
        requests.post(f"{SB}/rest/v1/netrattler_card_diag", headers=H, timeout=20,
                      data=json.dumps({"info": {"probe": "espn_ht_backfill", **stats}}))
    except Exception:
        pass


def run(days=14, max_summaries=200):
    if not SB or not SK:
        return 0
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    rows = requests.get(f"{SB}/rest/v1/match_results", headers=H, timeout=30, params={
        "select": "id,event_id,match_date,home_score,away_score", "source": "eq.espn", "ht_home": "is.null",
        "match_date": f"gte.{since}", "order": "match_date.desc", "limit": "2000"}).json()
    if not isinstance(rows, list) or not rows:
        return 0
    wanted = {str(r["event_id"]): r for r in rows if r.get("event_id")}
    dates = sorted({str(r["match_date"])[:10] for r in rows}, reverse=True)
    stats = {"wanted": len(wanted), "on_scoreboard": 0, "from_scoreboard": 0, "from_summary": 0,
             "summary_calls": 0, "summary_without_ht": 0, "implausible": 0, "errors": 0}

    def write(event_id, ht, key):
        r = wanted[event_id]
        if not plausible_ht(ht, r):
            stats["implausible"] += 1
            return
        p = requests.patch(f"{SB}/rest/v1/match_results", headers=H, timeout=20,
                           params={"id": f"eq.{r['id']}"}, json={"ht_home": ht[0], "ht_away": ht[1]})
        if p.ok:
            stats[key] += 1
            wanted.pop(event_id, None)

    for d in dates:
        for slug in _ESPN_LEAGUES:
            if not wanted:
                break
            try:
                sb = requests.get(f"{BASE}/{slug}/scoreboard", params={"dates": d.replace("-", "")}, timeout=15)
                if not sb.ok:
                    continue
                for ev in sb.json().get("events", []):
                    eid = str(ev.get("id"))
                    if eid not in wanted:
                        continue
                    stats["on_scoreboard"] += 1
                    ht = ht_from_event(ev)
                    if ht:
                        write(eid, ht, "from_scoreboard")
                        continue
                    if stats["summary_calls"] >= max_summaries:
                        continue
                    stats["summary_calls"] += 1
                    summary = requests.get(f"{BASE}/{slug}/summary", params={"event": eid}, timeout=15)
                    ht = ht_from_event(summary.json().get("header") or {}) if summary.ok else None
                    if ht:
                        write(eid, ht, "from_summary")
                    else:
                        stats["summary_without_ht"] += 1
            except Exception as exc:
                stats["errors"] += 1
                print("espn ht", slug, str(exc)[:80])
    done = stats["from_scoreboard"] + stats["from_summary"]
    print(f"ESPN HT backfill: {done} rows {stats}")
    _report(stats)
    return done


if __name__ == "__main__":
    run()
