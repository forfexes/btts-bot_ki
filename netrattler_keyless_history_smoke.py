"""Keyless source smoke test: read-only, no raw data persisted, no paid APIs."""
import json
from datetime import date
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor

SOURCES = {
    "openfootball": ("https://raw.githubusercontent.com/openfootball/football.json/master/2025-26/en.1.json", "CC0"),
    "openligadb": ("https://api.openligadb.de/getmatchdata/bl1/2025", "ODbL-1.0"),
    "statsbomb_catalog": ("https://raw.githubusercontent.com/statsbomb/open-data/master/data/competitions.json", "terms-review-only"),
}
MAX_BYTES = 4 * 1024 * 1024

def score(v):
    return isinstance(v, list) and len(v)==2 and all(type(x) is int and x>=0 for x in v)

def parse(name, data):
    if name=="openfootball":
        if not isinstance(data,dict) or not isinstance(data.get("matches"),list):
            raise ValueError("unexpected shape")
        keys={}
        for r in data["matches"]:
            if not isinstance(r,dict):
                continue
            value=r.get("score")
            final=value.get("ft") if isinstance(value,dict) else value
            if not score(final):
                continue
            d=date.fromisoformat(r["date"])
            a,b=r["team1"],r["team2"]
            if d>date.today() or not all(isinstance(x,str) and x.strip() for x in (a,b)) or a==b:
                continue
            k=(d,a,b)
            v=tuple(final)
            if k in keys and keys[k]!=v:
                raise ValueError("conflicting result")
            keys[k]=v
        return len(keys)
    if name=="openligadb":
        if not isinstance(data,list): raise ValueError("unexpected shape")
        keys={}
        for r in data:
            if not isinstance(r,dict) or r.get("matchIsFinished") is not True: continue
            finals=[x for x in r.get("matchResults",[]) if x.get("resultTypeID")==2]
            if len(finals)!=1: continue
            x=finals[0]
            v=[x.get("pointsTeam1"),x.get("pointsTeam2")]
            if not score(v): continue
            k=r.get("matchID")
            if type(k) is not int: continue
            if k in keys and keys[k]!=v: raise ValueError("conflicting result")
            keys[k]=v
        return len(keys)
    if name=="statsbomb_catalog":
        if not isinstance(data,list): raise ValueError("unexpected shape")
        return len({(x["competition_id"],x["season_id"]) for x in data if isinstance(x,dict) and type(x.get("competition_id")) is int and type(x.get("season_id")) is int})
    raise ValueError("unknown source")

def check(name):
    url,licence=SOURCES[name]
    try:
        with urlopen(Request(url,headers={"User-Agent":"NETRATTLER-source-smoke/1.0"}),timeout=20) as r:
            if urlparse(r.url).hostname!=urlparse(url).hostname:
                raise ValueError("unexpected redirect")
            raw=r.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES: raise ValueError("response too large")
        n=parse(name,json.loads(raw))
        return {"source":name,"status":"ok" if n else "empty","unique_records":n,"license":licence}
    except Exception as e:
        return {"source":name,"status":"unverified","error":type(e).__name__,"license":licence}

if __name__=="__main__":
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(check,SOURCES))
    print(json.dumps(results,indent=2))
    raise SystemExit(0 if all(x["status"]=="ok" for x in results) else 1)
