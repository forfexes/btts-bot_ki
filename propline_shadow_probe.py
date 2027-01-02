"""OPT-IN standalone keyed PropLine/ESPN SHADOW diagnostic, no writes/sends.
Never use the public shared demo in automation. Explicit tested league and event.
No network at import time; CLI output is aggregate only. No secret or raw payload log.
"""
import argparse
import collections
import json
import os
from datetime import datetime, timezone
from propline_shadow import normalize_event, timestamp, token, DIGIT_ID
from propline_espn_shadow_gate import verify_official_espn_shadow

PROP_BASE='https://api.prop-line.com/v1'
ESPN_BASE='https://site.api.espn.com/apis/site/v2/sports/soccer'
# Only the independently verified league schema. Add leagues only after tests.
LEAGUES={'soccer_la_liga':'esp.1'}
BOOKS=frozenset({'bovada','draftkings','fanduel','pinnacle','betmgm','betrivers','unibet','betway','hardrock','fanatics','betus','betonlineag','lowvig','rebet','fliff','courtside','sportzino','heritage','jazzsports','youwager','thrillzz','bet99','elabet','eplay24','sevenbet','superbet_ro'})
MAX_BYTES=5_000_000
TIMEOUT=(3,8)

class ProbeError(Exception):
    def __init__(self,status,http=None):self.status=status;self.http=http

def _get_json(get,url,params,headers):
    try:
        response=get(url,params=params,headers=headers,timeout=TIMEOUT,allow_redirects=False)
    except Exception:
        raise ProbeError('transport_error') from None
    code=getattr(response,'status_code',None)
    if type(code) is not int or code!=200:raise ProbeError('http_error',code if type(code) is int else None)
    try:
        if len(response.content)>MAX_BYTES:raise ProbeError('response_too_large')
        result=response.json()
    except ProbeError:raise
    except Exception:raise ProbeError('malformed_json') from None
    if not isinstance(result,dict) or result.get('error') or result.get('detail') or result.get('success') is False:
        raise ProbeError('invalid_response')
    return result

def probe(*, league, event_id, api_key, now, get, allowed_books=BOOKS, clock=None):
    """At most three GETs. Key passed only to PropLine host. Fixed aggregate report."""
    report={'status':'not_run','requests':0,'prop_odds_rows':0,'prop_shadow_rows':0,'espn_verified_shadow_rows':0,'unique_player_market_lines':0,'category_counts':{}}
    if not isinstance(api_key,str) or not api_key.strip():report['status']='missing_credentials';return report
    if league not in LEAGUES or token(event_id,DIGIT_ID) is None:report['status']='unsupported_or_invalid_selector';return report
    if not isinstance(now,datetime) or now.utcoffset() is None:report['status']='invalid_clock';return report
    api_key=api_key.strip();event_id=str(event_id)
    # A real invocation checks time after each response; test clock can be fixed.
    last_clock=now
    def fresh_clock():
        nonlocal last_clock
        value=clock() if clock is not None else now
        if not isinstance(value,datetime) or value.utcoffset() is None or value<last_clock:raise ProbeError('invalid_clock')
        last_clock=value
        return value
    provider_headers={'Accept':'application/json','X-API-Key':api_key}
    public_headers={'Accept':'application/json'}
    phase='odds'
    def request(url,params,headers):
        report['requests']+=1
        return _get_json(get,url,params,headers)
    try:
        ev=request(f'{PROP_BASE}/sports/{league}/events/{event_id}/odds',{'markets':'player_shots,player_shots_on_target','includeBookIds':'true','line_type':'main','max_age':'900'},provider_headers)
        if token(ev.get('id'),DIGIT_ID)!=event_id or ev.get('sport_key')!=league:raise ProbeError('event_identity_mismatch')
        kick=timestamp(ev.get('commence_time'))
        if not kick or not fresh_clock()<kick or ev.get('live') is not False or ev.get('is_outright') is not False:raise ProbeError('event_not_verified_pregame')
        for b in ev.get('bookmakers') or []:
            if not isinstance(b,dict):raise ProbeError('invalid_odds_shape')
            for m in b.get('markets') or []:
                if not isinstance(m,dict) or not isinstance(m.get('outcomes'),list):raise ProbeError('invalid_odds_shape')
                if m.get('key') in {'player_shots','player_shots_on_target'}:report['prop_odds_rows']+=len(m['outcomes'])
        if report['prop_odds_rows']==0:raise ProbeError('no_odds_rows')
        phase='lineups'
        lineup=request(f'{PROP_BASE}/sports/{league}/lineups',{'event_id':event_id},provider_headers)
        if lineup.get('sport')!=league or not isinstance(lineup.get('games'),list):raise ProbeError('invalid_lineup_shape')
        games=[g for g in lineup['games'] if isinstance(g,dict) and token(g.get('event_id'),DIGIT_ID)==event_id]
        if len(games)!=1:raise ProbeError('lineup_event_identity_mismatch')
        source_id=token(games[0].get('source_game_id'),DIGIT_ID)
        if not source_id or (ev.get('espn_event_id') is not None and token(ev.get('espn_event_id'),DIGIT_ID)!=source_id):raise ProbeError('official_crosswalk_missing_or_conflicting')
        candidates=normalize_event(ev,lineup,now=fresh_clock(),allowed_books=allowed_books)
        report['prop_shadow_rows']=len(candidates)
        if not candidates:raise ProbeError('no_source_qualified_shadow_rows')
        phase='official_espn'
        official=request(f'{ESPN_BASE}/{LEAGUES[league]}/summary',{'event':source_id},public_headers)
        # Re-run source freshness at final response time; kickoff may have passed.
        checked_at=fresh_clock()
        candidates=normalize_event(ev,lineup,now=checked_at,allowed_books=allowed_books)
        confirmed=verify_official_espn_shadow(candidates,official,now=checked_at)
        report['espn_verified_shadow_rows']=len(confirmed)
        report['unique_player_market_lines']=len({(r['player_id'],r['category'],r['native_line']) for r in confirmed})
        report['category_counts']=dict(collections.Counter(r['category'] for r in confirmed))
        if not confirmed:raise ProbeError('no_independent_fixture_roster_proof')
        report['status']='ok_shadow_only'
    except ProbeError as e:
        report['status']=e.status;report['phase']=phase
        if e.http is not None:report['http_status']=e.http
    except (TypeError,AttributeError,ValueError,KeyError,OverflowError):
        report['status']='invalid_payload';report['phase']=phase
    return report

def main():
    parser=argparse.ArgumentParser(description='Read-only, explicitly selected PropLine source audit. Never publish.')
    parser.add_argument('--league',choices=sorted(LEAGUES),required=True)
    parser.add_argument('--event-id',required=True)
    args=parser.parse_args()
    # Import lazily. No request at import, nor when the key is absent.
    import requests
    result=probe(league=args.league,event_id=args.event_id,api_key=os.getenv('PROPLINE_API_KEY',''),now=datetime.now(timezone.utc),get=requests.get,clock=lambda:datetime.now(timezone.utc))
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__': main()
