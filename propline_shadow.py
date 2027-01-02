"""Offline PropLine -> NETRATTLER shadow receipt candidate schema.
No network, no activation, no production Builder gate changes. Requires same-event
confirmed soccer lineup; only ordinary full-time half-point Shots/SOT Over.
"""
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

MARKETS={'player_shots':'shots','player_shots_on_target':'sot'}
DIGIT_ID=re.compile(r'[1-9][0-9]*\Z')
NATIVE_TEAM=re.compile(r'espn\.soccer:[1-9][0-9]*\Z')
NATIVE_PLAYER=re.compile(r'espn:[1-9][0-9]*\Z')
BOOK=re.compile(r'[a-z][a-z0-9_]*\Z')
# Explicit allowlist is supplied by integration owner; never select models/DFS.
def token(v, pattern=None):
    if isinstance(v,bool) or not isinstance(v,(str,int)): return None
    s=str(v)
    if not s or len(s)>160 or s!=s.strip() or not re.fullmatch(r'[A-Za-z0-9._:-]+',s): return None
    return s if pattern is None or pattern.fullmatch(s) else None

def timestamp(v):
    if not isinstance(v,str): return None
    try:
        d=datetime.fromisoformat(v.replace('Z','+00:00'))
        return d.astimezone(timezone.utc) if d.utcoffset() is not None else None
    except (ValueError,OverflowError): return None

def numeric(v):
    if isinstance(v,bool) or not isinstance(v,(int,float)): return None
    return float(v) if math.isfinite(v) else None

def normal_label(v):
    return ' '.join(v.casefold().split()) if isinstance(v,str) else ''

def normalize_event(event,lineup,*,now,allowed_books,max_age_minutes=15):
    """Return unpromoted receipt-shaped rows, rejecting any identity or freshness ambiguity."""
    if not isinstance(event,dict) or not isinstance(lineup,dict) or not isinstance(now,datetime) or now.utcoffset() is None: return []
    eid=token(event.get('id'),DIGIT_ID); sport=event.get('sport_key')
    if not eid or not isinstance(sport,str) or not sport.startswith('soccer_'): return []
    if event.get('live') is not False or event.get('is_outright') is not False: return []
    start=timestamp(event.get('commence_time')); now=now.astimezone(timezone.utc)
    if not start or not now<start: return []
    home=token(event.get('home_team_id'),NATIVE_TEAM); away=token(event.get('away_team_id'),NATIVE_TEAM)
    hn=event.get('home_team'); an=event.get('away_team')
    if not home or not away or home==away or not normal_label(hn) or not normal_label(an) or normal_label(hn)==normal_label(an):return []
    # Same provider event; reject an ambiguous or contradictory result.
    if lineup.get('sport')!=sport or not isinstance(lineup.get('games'),list): return []
    games=[g for g in lineup['games'] if isinstance(g,dict) and token(g.get('event_id'),DIGIT_ID)==eid]
    if len(games)!=1: return []
    g=games[0]; official=token(g.get('source_game_id'),DIGIT_ID)
    if not official or (event.get('espn_event_id') is not None and token(event.get('espn_event_id'),DIGIT_ID)!=official): return []
    if g.get('game_date')!=start.date().isoformat(): return [] # conservative date confirmation
    teams=g.get('teams');
    if not isinstance(teams,list) or len(teams)!=2: return []
    by_side={}; player_sides=defaultdict(list)
    for t in teams:
        if not isinstance(t,dict) or type(t.get('home')) is not bool or t.get('status')!='confirmed':return []
        side=t['home']; t_stamp=timestamp(t.get('updated_at'))
        if side in by_side or not t_stamp or t_stamp>now or t_stamp>=start:return []
        expected=hn if side else an; tid=home if side else away
        if normal_label(t.get('team'))!=normal_label(expected):return []
        if t.get('team_id') is not None and token(t.get('team_id'),NATIVE_TEAM)!=tid:return []
        by_side[side]=tid
        if not isinstance(t.get('players'),list):return []
        for p in t['players']:
            if not isinstance(p,dict):continue
            pid=token(p.get('player_id'),NATIVE_PLAYER)
            if not pid:continue
            # Keep every occurrence to detect duplicates/conflicts even if not confirmed.
            player_sides[pid].append((tid,expected,p))
    if len(by_side)!=2: return []
    found=[]; conflicts=set(); outcomes=defaultdict(list); native=defaultdict(list)
    for b in event.get('bookmakers') or []:
        if not isinstance(b,dict):continue
        bk=token(b.get('key'),BOOK); be=token(b.get('book_event_id'))
        if not bk or bk not in allowed_books or not be or b.get('pregame_only') is not False:continue
        for m in b.get('markets') or []:
            if not isinstance(m,dict) or m.get('key') not in MARKETS:continue
            if 'period' not in m or m['period'] is not None or 'suspended_at' not in m or m['suspended_at'] is not None:continue
            if m.get('team') is not None or m.get('line_type') not in ('main','alternate'):continue
            seen_market=timestamp(m.get('last_update'))
            if not seen_market or seen_market>now or seen_market>=start or now-seen_market>timedelta(minutes=max_age_minutes):continue
            for o in m.get('outcomes') or []:
                if not isinstance(o,dict) or o.get('name')!='Over':continue
                pid=token(o.get('player_id'),NATIVE_PLAYER); oi=token(o.get('outcome_id')); bo=token(o.get('book_outcome_id'))
                if not pid or not oi or not bo:continue
                price=numeric(o.get('price')); line=numeric(o.get('point')); seen=timestamp(o.get('last_seen_at'))
                if not price or abs(price)<100 or line is None or not 0.5<=line<=30.5 or line%1!=0.5:continue
                if seen!=seen_market or seen>now or seen>=start:continue
                if any(o.get(k) is not None for k in ('payout_multiplier','dfs_odds_type','decided')):continue
                entries=player_sides.get(pid,[])
                if len(entries)!=1:continue
                tid,tname,p=entries[0]
                if p.get('status')!='confirmed' or p.get('role') not in ('starter','bench'):continue
                if not normal_label(p.get('player_name')):continue
                if o.get('player_team_id') is not None and token(o.get('player_team_id'),NATIVE_TEAM)!=tid:continue
                # Native IDs bind offer to confirmed player; do not fuzzy-match names.
                # Source IDs are mutable across price, so line+price+last_seen remain evidence.
                category=MARKETS[m['key']]; dec=1+price/100 if price>0 else 1+100/abs(price)
                if not 1.2<=dec<=15:continue
                q=f'propline:{eid}:{bk}:{be}:{bo}:{oi}'
                row={'fixture_provider':'propline','fixture_id':eid,'official_fixture_id':'espn.soccer:'+official,
                     'home_id':home,'away_id':away,'player_id':pid,'player_team_id':tid,
                     'player':p['player_name'],'team':tname,'match':f'{hn} vs {an}','kickoff':start.isoformat(),
                     'source':f'propline_{bk}','bookmaker':f'propline_{bk}','quote_id':q,
                     'book_event_id':be,'book_outcome_id':bo,'source_outcome_id':oi,
                     'quote_observed_at':seen.isoformat(),'quote_observed':True,'odds_observed':True,'price_estimated':False,
                     'provider_market_key':m['key'],'category':category,'market':f'{m["key"]} Over {line}',
                     'line':line+.5,'native_line':line,'native_price_american':price,'odds':round(dec,3),
                     'shadow_only':True}
                key=(oi,); nkey=(bk,be,bo,'Over'); idx=len(found)
                outcomes[key].append(idx);native[nkey].append(idx);found.append(row)
    for groupmap in (outcomes,native):
        for inds in groupmap.values():
            if any(found[i]!=found[inds[0]] for i in inds[1:]):conflicts.update(inds)
    result=[]; seen_keys=set()
    for i,row in enumerate(found):
        if i in conflicts:continue
        key=(row['source_outcome_id'],row['quote_id'],row['native_line'],row['native_price_american'],row['quote_observed_at'])
        if key in seen_keys:continue
        seen_keys.add(key);result.append(row)
    return result
