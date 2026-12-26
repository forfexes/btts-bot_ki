"""Bounded API-Football settlement evidence in memory. No raw or player-table writes."""
import json
import os
import re
import time
from datetime import datetime,timedelta,timezone
import requests
from netrattler_apif_response import checked_response,number
from netrattler_apif_history import player_rows,corner_row
from netrattler_learning_receipts import native_apif_receipt

BASE='https://v3.football.api-sports.io'
# Markets that the full-time/half-time score already decides: no detail calls needed.
GOAL_ONLY={'btts','over25','over15','over05','over15ht','bttsht','1x2','h2h','bothteamstoscore'}


def detail_needs(row):
    """(player stats needed, corner stats needed). Unknown markets need both."""
    market=re.sub(r'[^a-z0-9]','',str(row.get('market') or row.get('category') or '').lower())
    if market in GOAL_ONLY:return False,False
    if 'corner' in market and not row.get('player'):return False,True
    return True,True


def collect(tips,match_parts,row_date,same,log=print):
    key=next((k.strip() for k in (os.getenv('API_FOOTBALL_KEYS') or '').replace('\n',',').split(',') if k.strip()),'')
    if not key:return [],[]
    today=datetime.now(timezone.utc).date()
    lookback=max(1,min(180,int(os.getenv('SETTLEMENT_APIF_LOOKBACK_DAYS','14'))))
    ceiling=max(1,min(5000,int(os.getenv('SETTLEMENT_APIF_MAX_CALLS','150'))))
    deadline=time.monotonic()+max(30,min(1800,int(os.getenv('SETTLEMENT_APIF_MAX_SECONDS','900'))))
    wanted={}
    needs={}
    for tip in tips:
        day=row_date(tip)
        candidates=[tip]
        for field in ('legs','builder_legs'):
            legs=tip.get(field) or []
            if isinstance(legs,str):
                try:legs=json.loads(legs)
                except ValueError:legs=[]
            if isinstance(legs,list):candidates.extend(l for l in legs if isinstance(l,dict))
        for row in candidates:
            d=str(row.get('match_date') or row.get('date') or day)[:10]
            try:date=datetime.fromisoformat(d).date()
            except (TypeError,ValueError):continue
            if not today-timedelta(days=lookback)<=date<=today:continue
            home,away,_=match_parts(row)
            if home and away:
                wanted.setdefault(d,set()).add((home,away))
                players_needed,corners_needed=detail_needs(row)
                old=needs.get((home,away),(False,False))
                needs[(home,away)]=(old[0] or players_needed,old[1] or corners_needed)
    # A bookmaker's local date can differ from the API's UTC calendar day.
    # Keep actual provider dates; settlement's strict adjacent-day matcher decides eligibility.
    adjacent=max(0,min(1,int(os.getenv('SETTLEMENT_APIF_ADJACENT_DAYS','1'))))
    original_days=set(wanted)
    for day,pairs in list(wanted.items()):
        for offset in range(-adjacent,adjacent+1):
            actual=datetime.fromisoformat(day).date()+timedelta(days=offset)
            if today-timedelta(days=lookback)<=actual<=today:
                wanted.setdefault(actual.isoformat(),set()).update(pairs)
    calls=0;results=[];players=[];seen=set()
    def api(path,params):
        nonlocal calls
        if calls>=ceiling or time.monotonic()>deadline:return []
        calls+=1
        if calls>250:time.sleep(0.12)  # stay below the per-minute limit on long backlog runs
        try:
            response=requests.get(BASE+path,params=params,headers={'x-apisports-key':key},timeout=8)
            return checked_response(response)
        except Exception as exc:
            # Never log request URLs or credentials from exception text.
            log('API settlement request unavailable: '+type(exc).__name__)
            return []
    for day in sorted(wanted,key=lambda d:(d in original_days,d),reverse=True):
        pairs=wanted[day]
        if calls>=ceiling or time.monotonic()>deadline:break
        for fx in api('/fixtures',{'date':day}):
            fixture=fx.get('fixture') or {};teams=fx.get('teams') or {}
            home=(teams.get('home') or {}).get('name');away=(teams.get('away') or {}).get('name')
            fid=fixture.get('id')
            if (not fid or fid in seen or fixture.get('date','')[:10]!=day
                or (fixture.get('status') or {}).get('short')!='FT'):continue
            hit=[(h,a) for h,a in pairs if same(h,home) and same(a,away)]
            if not hit:continue
            need_players=any(needs.get(p,(True,True))[0] for p in hit)
            need_corners=any(needs.get(p,(True,True))[1] for p in hit)
            hs=number((fx.get('goals') or {}).get('home'));aw=number((fx.get('goals') or {}).get('away'))
            if hs is None or aw is None:continue
            seen.add(fid)
            half=(fx.get('score') or {}).get('halftime') or {}
            row={'source':'apifootball_settlement','_result_table':'apifootball_settlement',
                 'event_id':str(fid),'match_date':day,'home_team':home,'away_team':away,
                 'home_score':hs,'away_score':aw,'home_score_ht':number(half.get('home')),
                 'away_score_ht':number(half.get('away'))}
            native_learning_result=native_apif_receipt(fx)
            if native_learning_result:
                row['_native_learning_result']=native_learning_result
            if need_players and calls<ceiling:
                try:
                    payload=api('/fixtures/players',{'fixture':fid})
                    from netrattler_scorer_result_receipt import measurements, TRANSIENT
                    observed=measurements(payload,fx)
                    if observed:
                        row[TRANSIENT]=observed
                    for p in player_rows(payload,fx):
                        p.update(source='apifootball_settlement',event_id=str(fid),home_team=home,away_team=away,
                                 sot=p.get('shots_on'),shots_on_target=p.get('shots_on'),
                                 fouls_won=p.get('fouls_drawn'),yellow_cards=p.get('yellow'),red_cards=p.get('red'))
                        players.append(p)
                except (KeyError,TypeError,ValueError):log('API settlement player payload incomplete')
            if need_corners and calls<ceiling:
                try:
                    corners=corner_row(api('/fixtures/statistics',{'fixture':fid}),fx)
                    if corners:row.update(home_corners=corners['home_corners'],away_corners=corners['away_corners'])
                except (KeyError,TypeError,ValueError):log('API settlement match statistics incomplete')
            results.append(row)
    log(f'API settlement evidence: fixtures={len(results)} player_rows={len(players)} calls={calls}/{ceiling} db_writes=0')
    return results,players
