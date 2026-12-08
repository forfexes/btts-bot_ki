"""Read-only probe: what ESPN summary offers for minutes (starter/subs), tackles and other player stats."""
import json, requests
B = "https://site.api.espn.com/apis/site/v2/sports/soccer"
out = {}
for slug, day in (("eng.1", "20261205"), ("usa.1", "20261205"), ("arg.1", "20261206"), ("ger.2", "20261206"), ("bra.1", "20261203")):
    sb = requests.get(f"{B}/{slug}/scoreboard", params={"dates": day}, timeout=20)
    evs = [e for e in (sb.json().get("events") or []) if e["status"]["type"].get("completed")] if sb.ok else []
    entry = {"scoreboard_http": sb.status_code, "completed": len(evs)}
    if evs:
        s = requests.get(f"{B}/{slug}/summary", params={"event": evs[0]["id"]}, timeout=20)
        js = s.json() if s.ok else {}
        entry["summary_keys"] = sorted(js.keys())
        ros = js.get("rosters") or []
        if ros and ros[0].get("roster"):
            r0 = ros[0]["roster"]
            entry["roster_entry_keys"] = sorted(r0[0].keys())
            entry["roster_sample"] = {k: v for k, v in r0[0].items() if k not in ("athlete", "stats", "position")}
            names = set()
            for r in ros:
                for p in r.get("roster") or []:
                    for st in p.get("stats") or []:
                        names.add(st.get("name"))
            entry["all_stat_names"] = sorted(n for n in names if n)
            entry["starters"] = sum(1 for r in ros for p in r.get("roster") or [] if p.get("starter"))
            entry["subbed_in"] = sum(1 for r in ros for p in r.get("roster") or [] if p.get("subbedIn"))
            entry["with_plays"] = sum(1 for r in ros for p in r.get("roster") or [] if p.get("plays"))
        ke = js.get("keyEvents") or []
        entry["keyEvents_n"] = len(ke)
        subs = [k for k in ke if "sub" in str((k.get("type") or {}).get("text", "")).lower()]
        entry["subs_in_keyEvents"] = len(subs)
        if subs:
            entry["sub_sample"] = subs[0]
        pl = js.get("plays") or js.get("commentary") or []
        entry["plays_or_commentary_n"] = len(pl)
        bx = (js.get("boxscore") or {})
        entry["boxscore_keys"] = sorted(bx.keys())
        for t in (bx.get("players") or [])[:1]:
            entry["boxscore_players_keys"] = sorted(t.keys())
            for g in (t.get("statistics") or [])[:1]:
                entry["boxscore_stat_group"] = {k: g.get(k) for k in ("name", "keys", "labels")}
                entry["boxscore_athlete_sample"] = (g.get("athletes") or [None])[0]
    out[slug] = entry
print(json.dumps(out, indent=1)[:60000])
