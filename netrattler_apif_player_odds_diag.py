#!/usr/bin/env python3
"""Read-only: which player/card/foul/tackle markets does API-Football actually quote for upcoming fixtures? Writes probe 'apif_player_odds'."""
import os, json, math, requests
from datetime import date, timedelta
U=(os.getenv("SUPABASE_URL") or "").rstrip("/"); K=os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H={"apikey":K,"Authorization":f"Bearer {K}","Content-Type":"application/json"}
AK=next((k.strip() for k in (os.getenv("API_FOOTBALL_KEYS") or "").replace("\n",",").split(",") if k.strip()),"")
AH={"x-apisports-key":AK}
WORDS=("player","card","foul","tackle","shot","booked","assist","scorer","save","offside","corner")
# Bounded schema-only samples from the same fixture responses already read
# by this job. No extra provider calls; no fabricated player or quote IDs.
SAMPLE_MARKETS = frozenset({
    "home player shots", "away player shots",
    "home player shots on target total", "away player shots on target total",
    "player cards (booked)", "player fouls committed",
})
SAMPLE_FIELDS = ("value", "odd", "id", "player_id", "line", "handicap", "side",
                 "available", "suspended")


def add_player_odds_sample(samples, fixture_id, item, bookmaker, bet):
    if not all(isinstance(x, dict) for x in (item, bookmaker, bet)):
        return
    market_name = bet.get("name")
    key = market_name.strip().casefold() if isinstance(market_name, str) else ""
    if key not in SAMPLE_MARKETS:
        return
    identity = item.get("fixture")
    if not isinstance(identity, dict) or type(fixture_id) is not int or fixture_id <= 0:
        return
    if type(identity.get("id")) is not int or identity["id"] != fixture_id:
        return
    if any(type(x) is not int or x <= 0 for x in (bookmaker.get("id"), bet.get("id"))):
        return
    rows = samples.setdefault(key, [])
    if len(rows) >= 2 or any(row["fixture_id"] == fixture_id for row in rows):
        return
    values = bet.get("values")
    if not isinstance(values, list):
        return
    selections = []
    for value in values:
        if not isinstance(value, dict):
            continue
        record = {}
        for field in SAMPLE_FIELDS:
            raw = value.get(field)
            if type(raw) is bool or (type(raw) is int and abs(raw) <= 10**12):
                record[field] = raw
            elif type(raw) is float and math.isfinite(raw):
                record[field] = raw
            elif isinstance(raw, str):
                # Keep original selection syntax, but bound even malformed text.
                record[field] = raw[:160]
        if "value" not in record:
            continue
        selections.append(record)
        if len(selections) >= 2:
            break
    if selections:
        rows.append({
            "fixture_id": fixture_id, "bookmaker_id": bookmaker["id"],
            "market_id": bet["id"], "market_name": market_name[:100],
            "provider_update": item["update"][:80] if isinstance(item.get("update"), str) else "",
            "values": selections,
        })



def log_compact_diagnostics(out):
    """Independently parseable records; presence is shape, not verified identity."""
    probe = out["probe"]
    print(json.dumps({"probe": probe, "record": "summary",
                      **{key: out[key] for key in ("fixtures_ns", "checked", "age_min", "module")},
                      "market_count": len(out["markets"]),
                      "catalogue_count": len(out["catalogue"])}))
    for market in out["markets"]:
        print(json.dumps({"probe": probe, "record": "market",
                          "name": market["name"][:100], "fixtures": market["fixtures"],
                          "books_sample_count": len(market["books"]), "values": market["values"]}))
    for name in sorted(SAMPLE_MARKETS):
        samples = out["player_market_samples"].get(name, [])
        shapes = [{"fields": [field for field in SAMPLE_FIELDS if field in value],
                   "home_away_placeholder": isinstance(value.get("value"), str)
                       and value["value"].strip().casefold() in ("home", "away")}
                  for sample in samples for value in sample["values"]]
        print(json.dumps({"probe": probe, "record": "player_market_sample_shape",
                          "name": name, "sample_fixtures": len(samples),
                          "sample_values": len(shapes), "shapes": shapes}))


def get(path,params):
    r=requests.get("https://v3.football.api-sports.io"+path,params=params,headers=AH,timeout=30); return r.json()
out={"probe":"apif_player_odds","key":bool(AK)}
cat=get("/odds/bets",{}).get("response") or []
out["catalogue"]=[ [b.get("id"),b.get("name")] for b in cat if any(w in str(b.get("name","")).lower() for w in WORDS)][:60]
fx=[]
for i in (0,1):
    fx+= (get("/fixtures",{"date":str(date.today()+timedelta(days=i))}).get("response") or [])
from netrattler_apifootball_players import PRIORITY
fx=[f for f in fx if f["fixture"]["status"]["short"]=="NS"]
fx=[f for f in fx if (f.get("league") or {}).get("id") in PRIORITY]+[f for f in fx if (f.get("league") or {}).get("id") not in PRIORITY][:10]
seen={}; checked=0; ages=[]; sample=None; player_market_samples={}
from datetime import datetime,timezone
for f in fx[:70]:
    js=get("/odds",{"fixture":f["fixture"]["id"]}); checked+=1
    for it in js.get("response") or []:
        try:
            ages.append(round((datetime.now(timezone.utc)-datetime.fromisoformat(str(it.get("update")).replace("Z","+00:00"))).total_seconds()/60))
        except (TypeError,ValueError):
            pass
        for bk in it.get("bookmakers") or []:
            for bet in bk.get("bets") or []:
                nm=str(bet.get("name",""))
                add_player_odds_sample(player_market_samples, f["fixture"]["id"], it, bk, bet)
                if sample is None and nm=="Home Anytime Goal Scorer":
                    sample={"bet_id":bet.get("id"),"book_id":bk.get("id"),"values":(bet.get("values") or [])[:3]}
                if any(w in nm.lower() for w in WORDS):
                    s=seen.setdefault(nm,{"fixtures":set(),"books":set(),"n":0})
                    s["fixtures"].add(f["fixture"]["id"]); s["books"].add(bk.get("name")); s["n"]+=len(bet.get("values") or [])
ages.sort(); out["age_min"]={"n":len(ages),"min":ages[0] if ages else None,"median":ages[len(ages)//2] if ages else None,"max":ages[-1] if ages else None,"le15":sum(a<=15 for a in ages),"le180":sum(a<=180 for a in ages)}; out["sample"]=sample
out["fixtures_ns"]=len(fx); out["checked"]=checked
out["player_market_samples"]=player_market_samples
out["markets"]=[{"name":k,"fixtures":len(v["fixtures"]),"books":sorted(x for x in v["books"] if x)[:5],"values":v["n"]} for k,v in sorted(seen.items(),key=lambda kv:-len(kv[1]["fixtures"]))][:40]
from netrattler_apif_scorer_quotes import observed_scorer_quotes
day=str(date.today()); n=rows=0
for f in fx[:70]:
    got=observed_scorer_quotes(f["teams"]["home"]["name"],f["teams"]["away"]["name"],day)
    n+=bool(got); rows+=len(got)
out["module"]={"fixtures_with_fresh_scorer_quotes":n,"rows":rows}
print(json.dumps(out)[:3000])  # legacy diagnostic line
log_compact_diagnostics(out)
requests.post(f"{U}/rest/v1/netrattler_card_diag",headers=H,json={"info":out},timeout=20)
