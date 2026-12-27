"""Echte Ecken-Over-Quoten (Bet365/Betano u.a.) aus API-Football als Ersatz fuer das blockierte Kambi."""
from __future__ import annotations
import os, re
import requests

from netrattler_clean_card_renderer import PREMATCH_MAX_AGE

_BASE = "https://v3.football.api-sports.io"
_FX_CACHE: dict = {}
_ODDS_CACHE: dict = {}
_PREF = ("bet365", "betano", "1xbet", "pinnacle", "marathonbet", "unibet")


def _key():
    for k in (os.getenv("API_FOOTBALL_KEYS") or "").replace("\n", ",").split(","):
        if k.strip():
            return k.strip()
    return ""


def _get(path, params):
    k = _key()
    if not k:
        return []
    try:
        r = requests.get(_BASE + path, params=params, headers={"x-apisports-key": k}, timeout=25)
        if r.ok:
            return r.json().get("response") or []
    except Exception:
        pass
    return []


def _fixtures(day):
    if day not in _FX_CACHE:
        _FX_CACHE[day] = _get("/fixtures", {"date": day})
    return _FX_CACHE[day]


def fetch_apif_corner_quotes(home, away, day):
    """-> {line: (odds, source)} fuer 'Over x.5' Gesamtecken, leer wenn nichts gefunden."""
    from netrattler_prop_sources import _team_pair_match
    fid = None
    for fx in _fixtures(str(day)):
        t = fx.get("teams") or {}
        if _team_pair_match((t.get("home") or {}).get("name"), (t.get("away") or {}).get("name"), home, away):
            fid = (fx.get("fixture") or {}).get("id")
            break
    if not fid:
        return {}
    if fid not in _ODDS_CACHE:
        _ODDS_CACHE[fid] = _get("/odds", {"fixture": fid})
    best = {}
    for item in _ODDS_CACHE[fid]:
        for bk in item.get("bookmakers") or []:
            name = str(bk.get("name") or "")
            rank = next((i for i, p in enumerate(_PREF) if p in name.lower()), len(_PREF))
            for bet in bk.get("bets") or []:
                if str(bet.get("name") or "").strip().lower() != "corners over under":
                    continue
                for v in bet.get("values") or []:
                    m = re.match(r"^over\s+(\d+(?:\.\d+)?)$", str(v.get("value") or "").strip(), re.I)
                    try:
                        odds = float(v.get("odd") or 0)
                    except Exception:
                        continue
                    if not m or odds <= 1.05:
                        continue
                    line = round(float(m.group(1)), 2)
                    prev = best.get(line)
                    if prev is None or rank < prev[2] or (rank == prev[2] and odds > prev[0]):
                        best[line] = (odds, f"apif_{name.lower()}", rank)
    return {ln: (o, s) for ln, (o, s, _) in best.items()}


def _native_competition_agrees(fx,league,league_id=None,league_identity=None,league_country=None):
    """Exact competition proof from the fixture's own API-Football league; never fuzzy.

    Mapped seed: same native id plus the existing expected (country, name)
    identity, or expected country for legacy IDs. Unmapped seed: the label
    must equal the native "Country - Name" exactly. Anything else fails closed.
    """
    native=fx.get("league") if isinstance(fx.get("league"),dict) else {}
    nid,name,country=native.get("id"),native.get("name"),native.get("country")
    if (type(nid) is not int or nid<=0 or not isinstance(name,str) or not name.strip()
            or not isinstance(country,str) or not country.strip()):
        return False
    if league_id not in (None,""):
        if str(nid)!=str(league_id):
            return False
        if league_identity is not None:
            return (country,name)==tuple(league_identity)
        return bool(league_country) and country==league_country
    return str(league or "").strip()==f"{country} - {name}"


def observed_corner_receipts(home,away,day,*,now=None,league=None,league_id=None,
                             league_identity=None,league_country=None):
    """Use exact fixture IDs, source update timestamps and offered half-lines.

    Return only current, unambiguous pre-match observations. Keep the
    legacy tuple API separate for historical/model use. When a seed league
    is supplied, the fixture must prove the same competition. A proven
    contradiction never falls back to feed-only receipts.
    """
    from datetime import datetime,timezone,timedelta
    from zoneinfo import ZoneInfo
    from math import isfinite
    from netrattler_crest_identity import same_club
    from netrattler_builder_engine import is_bookmaker_source
    clock=now or datetime.now(timezone.utc)
    def stamp(value):
        try:
            result=datetime.fromisoformat(str(value).replace("Z","+00:00"))
            return result if result.tzinfo is not None and result.utcoffset() is not None else None
        except (TypeError,ValueError):
            return None
    matches=[]
    contradicted=False
    invalid_ids=set()
    for fx in _fixtures(str(day)):
        f=fx.get("fixture") or {}
        teams=fx.get("teams") or {}
        ht,at=teams.get("home") or {},teams.get("away") or {}
        ko=stamp(f.get("date"))
        ordered=same_club(home,ht.get("name")) and same_club(away,at.get("name"))
        swapped=same_club(home,at.get("name")) and same_club(away,ht.get("name"))
        valid=(ordered and ko is not None and ko>clock
               and ko.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()==str(day)
               and bool(f.get("id")) and bool(ht.get("id")) and bool(at.get("id")) and ht["id"]!=at["id"]
               and (f.get("status") or {}).get("short") in ("NS","TBD"))
        if valid and league is not None:
            valid=_native_competition_agrees(fx,league,league_id,league_identity,league_country)
        if not valid:
            if league is not None:
                if f.get("id"):
                    invalid_ids.add(str(f["id"]))
                if ordered or swapped:
                    contradicted=True
            continue
        matches.append((f["id"],ht["id"],at["id"],ko))
    if len(set(matches))!=1:
        if contradicted:
            return {}
        # Free path: the 22bet/1xBet feed itself identifies the fixture (id, kickoff, observation time).
        return feed_corner_receipts(home,away,day,clock) if not matches else {}
    if str(matches[0][0]) in invalid_ids:
        return {}
    fid,hid,aid,ko=matches[0]
    if fid not in _ODDS_CACHE:
        _ODDS_CACHE[fid]=_get("/odds",{"fixture":fid})
    observations={}
    for item in _ODDS_CACHE[fid]:
        if str((item.get("fixture") or {}).get("id"))!=str(fid):
            continue
        seen=stamp(item.get("update"))
        if not seen or not timedelta(0)<=clock-seen<=PREMATCH_MAX_AGE:
            continue
        for book in item.get("bookmakers") or []:
            name=str(book.get("name") or "").strip()
            if not book.get("id") or not is_bookmaker_source(name):
                continue
            for market in book.get("bets") or []:
                if str(market.get("name") or "").strip().lower()!="corners over under" or not market.get("id"):
                    continue
                for value in market.get("values") or []:
                    if value.get("suspended") is True or value.get("available") is False:
                        continue
                    label=str(value.get("value") or "").strip()
                    m=re.fullmatch(r"Over\s+(\d+(?:\.\d+)?)",label,re.I)
                    if not m:
                        continue
                    try:
                        line=float(m.group(1));price=float(value.get("odd"))
                    except (TypeError,ValueError):
                        continue
                    if not (isfinite(price) and 1.05<price<=10 and 6.5<=line<=14.5 and line%1==.5):
                        continue
                    key=(line,str(book["id"]),str(market["id"]))
                    record={"fixture_id":str(fid),"fixture_provider":"api-football",
                        "home_id":str(hid),"away_id":str(aid),"kickoff":ko.isoformat(),
                        "quote_id":":".join(map(str,(fid,book["id"],market["id"],"over",line))),
                        "quote_observed_at":seen.isoformat(),"quote_observed":True,
                        "odds_observed":True,"price_estimated":False,
                        "bookmaker":name,"bookmaker_odds":price}
                    observations.setdefault(key,[]).append(record)
    best={}
    for (line,_,_),rows in observations.items():
        if len({r["bookmaker_odds"] for r in rows})!=1:
            continue
        record=max(rows,key=lambda r:r["quote_observed_at"])
        if line not in best or record["bookmaker_odds"]>best[line]["bookmaker_odds"]:
            best[line]=record
    if not best:
        # API-Football supplied the exact fixture and team IDs but no fresh corner
        # prices: use prices harvested from 22bet/1xBet mirrors or Kambi into odds_history.
        best=odds_history_corner_receipts(home,away,day,fid,hid,aid,ko,clock)
    return best


_OH_CACHE: dict = {}


def _run_rows(day):
    """Corner rows captured by the 1xBet/22bet collector in this very process (seconds old)."""
    try:
        from netrattler_keyless_odds import RUN_CORNER_ROWS
    except Exception:
        return []
    out=[]
    for r in list(RUN_CORNER_ROWS):
        if str(r.get("match_date") or "")<str(day) or not str(r.get("selection") or "").startswith("over_"):
            continue
        out.append(dict(r,imported_at=(r.get("raw") or {}).get("captured_at")))
    return out


def _oh_rows(day):
    """Corner over-rows for one match day: this run's own capture first, then the database copy."""
    live=_run_rows(day)
    if live:
        return live+_oh_db_rows(day)
    return _oh_db_rows(day)


def _oh_db_rows(day):
    """Corner over-rows harvested for one match day (read-only REST call, cached)."""
    if day in _OH_CACHE:
        return _OH_CACHE[day]
    rows=[]
    url=(os.getenv("SUPABASE_URL") or "").rstrip("/")
    key=os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    if url and key:
        try:
            r=requests.get(url+"/rest/v1/odds_history",timeout=25,
                headers={"apikey":key,"Authorization":"Bearer "+key},
                params={"select":"bookmaker,home_team,away_team,market,selection,odds,imported_at,match_date,match_id,raw",
                        "market":"like.corners_*","selection":"like.over_*",
                        "match_date":"gte."+str(day),"limit":"5000"})
            if r.ok:
                rows=r.json() or []
        except Exception:
            rows=[]
    _OH_CACHE[day]=rows
    return rows


def odds_history_corner_receipts(home,away,day,fid,hid,aid,ko,clock,*,rows=None,provider="api-football"):
    """Receipts from odds_history rows (22bet/1xBet mirrors, Kambi).

    Identity (fixture_id, team IDs, kickoff) still comes from the exact API-Football
    fixture; only the price comes from the harvested row. Rows must be recent
    (NETRATTLER_CORNER_OH_MAX_AGE_MIN, default 15 min, same as the card gate) and are stamped with their
    real import time, never with the current time.
    """
    from datetime import datetime,timedelta
    from math import isfinite
    from netrattler_crest_identity import same_club
    from netrattler_builder_engine import is_bookmaker_source
    try:
        max_age=timedelta(minutes=float(os.getenv("NETRATTLER_CORNER_OH_MAX_AGE_MIN","15")))
    except ValueError:
        max_age=timedelta(minutes=15)
    def stamp(value):
        try:
            result=datetime.fromisoformat(str(value).replace("Z","+00:00"))
            return result if result.tzinfo is not None and result.utcoffset() is not None else None
        except (TypeError,ValueError):
            return None
    found={}
    for row in (_oh_rows(str(day)) if rows is None else rows):
        name=str(row.get("bookmaker") or "").strip()
        if not is_bookmaker_source(name):
            continue
        if not (same_club(home,row.get("home_team")) and same_club(away,row.get("away_team"))):
            continue
        seen=stamp(row.get("imported_at"))
        if not seen or not timedelta(0)<=clock-seen<=max_age:
            continue
        m=re.fullmatch(r"corners_(\d+)_(\d+)",str(row.get("market") or ""))
        if not m or not re.fullmatch(r"over_\d+_\d+",str(row.get("selection") or "")):
            continue
        try:
            line=float(m.group(1)+"."+m.group(2));price=float(row.get("odds"))
        except (TypeError,ValueError):
            continue
        if not (isfinite(price) and 1.05<price<=10 and 6.5<=line<=14.5 and line%1==.5):
            continue
        found.setdefault((line,name),[]).append((seen,price))
    best={}
    for (line,name),obs in found.items():
        latest=max(o[0] for o in obs)
        prices={p for t,p in obs if t==latest}
        if len(prices)!=1:
            continue
        price=prices.pop()
        record={"fixture_id":str(fid),"fixture_provider":provider,
            "home_id":str(hid),"away_id":str(aid),"kickoff":ko.isoformat(),
            "quote_id":":".join(map(str,(fid,name,"corners","over",line))),
            "quote_observed_at":latest.isoformat(),"quote_observed":True,
            "odds_observed":True,"price_estimated":False,
            "bookmaker":name,"bookmaker_odds":price}
        if line not in best or price>best[line]["bookmaker_odds"]:
            best[line]=record
    return best


def feed_corner_receipts(home,away,day,clock,*,rows=None):
    """Receipts identified by the bookmaker feed alone (no API-Football, no ESPN).

    One unique match per day (same_club on both names, kickoff in the future and on `day`
    in Zurich time) with its own feed match_id. The observation time is the feed's captured_at,
    never the import or current time. Team ids are normalized club names: usable for corners only.
    """
    import json
    from datetime import datetime,timedelta
    from zoneinfo import ZoneInfo
    from netrattler_crest_identity import same_club,identity
    def stamp(v):
        try:
            r=datetime.fromisoformat(str(v).replace("Z","+00:00"))
            return r if r.tzinfo is not None and r.utcoffset() is not None else None
        except (TypeError,ValueError):
            return None
    src=_oh_rows(str(day)) if rows is None else rows
    hit={}
    for row in src:
        if not (same_club(home,row.get("home_team")) and same_club(away,row.get("away_team"))):
            continue
        raw=row.get("raw")
        if isinstance(raw,str):
            try: raw=json.loads(raw)
            except ValueError: raw={}
        raw=raw or {}
        ko=stamp(raw.get("commence_time"))
        mid=str(row.get("match_id") or "").strip()
        if not mid or not ko or ko<=clock or ko.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()!=str(day):
            continue
        hit.setdefault((mid,ko),[]).append(dict(row,imported_at=raw.get("captured_at") or row.get("imported_at")))
    if len(hit)!=1:
        return {}
    (mid,ko),mine=next(iter(hit.items()))
    hid,aid="name:"+identity(home),"name:"+identity(away)
    if not identity(home) or hid==aid:
        return {}
    return odds_history_corner_receipts(home,away,day,mid,hid,aid,ko,clock,rows=mine,provider="1xbet-feed")
