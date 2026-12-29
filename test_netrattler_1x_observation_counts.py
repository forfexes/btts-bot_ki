from collections import Counter
from copy import deepcopy
import time
from netrattler_1x_verified_props import decode_player_props, player_prop_observation_counts
import netrattler_prop_sources as sources


def sample():
    p=dict(I=100,S=int(time.time())+7200,O1='Example A',O2='Example B',
           SG=[dict(I=101,CI=99,TG="Players' stats")])
    s=dict(I=101,S=p['S'],O1=p['O1'],O2=p['O2'],TG="Players' stats",
           GE=[dict(G=775,E=[[dict(G=775,T=1515,C=2.2,I=102,PL=dict(N='Example Player',T=1,I=42))]])])
    return {k:v for k,v in p.items() if k!='SG'},p,s


def audit(l,p,s,limit=2000):
    return player_prop_observation_counts(l,p,p['SG'][0],s,decode_player_props(p,s),limit=limit)


def test_exact_and_missing_context_counts():
    l,p,s=sample()
    c=audit(l,p,s)
    for label in ('parent_id','parent_kickoff','subgame_id','subgame_kickoff','parent_teams','subgame_teams'):
        assert c[label+'_agrees']==1
    for label in ('group','outcome_type','player_id','price','line','event_id'):
        assert c['decoded_'+label+'_present']==1
    assert all(type(v) is int for v in c.values())
    assert 'Example' not in repr(c) and '102' not in repr(c)
    for field,label in [('I','id'),('S','kickoff')]:
        bad=deepcopy(s);del bad[field]
        assert audit(l,p,bad)['subgame_'+label+'_missing_or_invalid']==1
        bad=deepcopy(s);bad[field]+=10000
        assert audit(l,p,bad)['subgame_'+label+'_conflict']==1
    bad=deepcopy(s);bad['S']=str(p['S'])+'.00000001'
    assert audit(l,p,bad)['subgame_kickoff_missing_or_invalid']==1
    bad=deepcopy(p);bad['I']=999;bad['S']+=3600
    c=audit(l,bad,s)
    assert c['parent_id_conflict']==c['parent_kickoff_conflict']==c['subgame_kickoff_conflict']==1


def test_outcome_presence_conflict_and_cap():
    l,p,s=sample()
    bad=deepcopy(s);del bad['GE'][0]['E'][0][0]['I']
    assert audit(l,p,bad)['decoded_event_id_missing_or_invalid']==1
    bad=deepcopy(s);bad['GE'][0]['E'][0].append({**bad['GE'][0]['E'][0][0],'I':999})
    assert audit(l,p,bad)['decoded_event_id_conflict']==1
    bad=deepcopy(s);del bad['GE'][0]['E'][0][0]['PL']['I']
    c=audit(l,p,bad)
    assert c['decoded_player_id_missing_or_invalid']==c['decoded_event_id_unverifiable']==1
    bad=deepcopy(s);bad['GE'][0]['E'][0][0]['C']=True
    assert audit(l,p,bad).get('decoded_rows',0)==0
    bad=deepcopy(s);bad['GE'][0]['E'][0][0]['T']=1516
    assert audit(l,p,bad).get('decoded_rows',0)==0
    c=audit(l,p,s,limit=1)
    assert c['raw_event_cap_reached']==c['decoded_event_id_unverifiable']==1


def test_fetch_audit_is_noninterfering(monkeypatch):
    import netrattler_1x_verified_props as verified
    l,p,s=sample();host='https://example.test'
    monkeypatch.setattr(sources,'_1X_HOSTS',[host])
    monkeypatch.setattr(sources,'_1X_LIST_CACHE',{host:{'Value':[l]}})
    monkeypatch.setattr(sources,'_x1_all_events',lambda h,d:d['Value'])
    monkeypatch.setattr(sources,'_valid_player_candidate',lambda *a:True)
    monkeypatch.setattr(sources,'_team_pair_match',lambda a,b,c,d:(a,b)==(c,d))
    calls=[]
    def get(url,params):
        calls.append((url,deepcopy(params)))
        assert params['id'] in (100,101)
        return {'Value':deepcopy(p if params['id']==100 else s)}
    monkeypatch.setattr(sources,'_get_json',get)
    monkeypatch.setattr(sources,'_snapshot_x1_player_markets',lambda *args:calls.append(('snapshot',args[0])))
    def run(counter=None):
        monkeypatch.setattr(sources,'_1X_GAME_CACHE',{})
        calls.clear();rows=sources.fetch_1xbet_player_props('Example A','Example B',counter)
        return rows,list(calls)
    before=run();counter=Counter()
    assert run(counter)==before and counter['decoded_event_id_present']==1
    def no(*a):raise RuntimeError('DO NOT LOG ME')
    monkeypatch.setattr(verified,'player_prop_observation_counts',no)
    counter={}
    assert run(counter)==before and counter=={'unavailable':1}


def test_actual_collector_adds_only_aggregate_log(monkeypatch):
    import netrattler_1x_verified_props as verified
    import netrattler_prop_routing as routing
    import netrattler_transfermarkt_props as transfermarkt
    from unittest.mock import patch
    import os
    import requests
    l,p,s=sample();host='https://example.test'
    class Order:
        def ordered(self, values, **kwargs): return values
        def record(self, *args): pass
        def report(self): return {}
    monkeypatch.setattr(routing,'SourceOrder',Order)
    monkeypatch.setattr(routing,'validate_prop',lambda row,*args:(row,None))
    monkeypatch.setattr(transfermarkt,'is_international_match',lambda league:False)
    def blocked(*args, **kwargs): raise AssertionError('unexpected call')
    monkeypatch.setattr(requests,'post',blocked)
    monkeypatch.setattr(transfermarkt,'fetch_transfermarkt_nt_props',blocked)
    monkeypatch.setattr(sources,'_1X_HOSTS',[host])
    monkeypatch.setattr(sources,'_1X_LIST_CACHE',{host:{'Value':[l]}})
    monkeypatch.setattr(sources,'_x1_all_events',lambda h,d:d['Value'])
    monkeypatch.setattr(sources,'_valid_player_candidate',lambda *a:True)
    monkeypatch.setattr(sources,'_team_pair_match',lambda a,b,c,d:(a,b)==(c,d))
    monkeypatch.setattr(sources,'_KAMBI_BRANDS',[])
    monkeypatch.setattr(sources,'fetch_oddspedia_player_props',lambda *a,**k:[])
    monkeypatch.setattr(sources,'fetch_footymetrics_player_props',lambda *a,**k:[])
    monkeypatch.setattr(sources,'X1_SNAPSHOT',[])
    calls=[]; logs=[]
    def get(url,params):
        calls.append((url,deepcopy(params)))
        assert params['id'] in (100,101)
        return {'Value':deepcopy(p if params['id']==100 else s)}
    monkeypatch.setattr(sources,'_get_json',get)
    monkeypatch.setattr(sources,'_snapshot_x1_player_markets',lambda *args:calls.append(('snapshot',args[0])))
    def run():
        monkeypatch.setattr(sources,'_1X_GAME_CACHE',{})
        calls.clear();logs.clear()
        with patch.dict(os.environ,{'NETRATTLER_PROP_WORKERS':'1'},clear=True):
            rows=sources.collect_extra_player_props([dict(home='Example A',away='Example B',league='Example League')],log=logs.append)
        return rows,list(calls),list(logs)
    actual=run()
    monkeypatch.setattr(verified,'player_prop_observation_counts',lambda *a:{})
    no_log=run()
    assert actual[:2]==no_log[:2] and len(actual[0])==1
    diag=[l for l in actual[2] if 'source-observation audit' in l]
    assert len(diag)==1 and 'decoded_event_id_present=1' in diag[0]
    assert all(x not in diag[0] for x in ('Example','example.test','102'))
    assert [l for l in actual[2] if 'source-observation audit' not in l]==no_log[2]
