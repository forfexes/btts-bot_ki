from copy import deepcopy
from netrattler_1x_verified_props import decode_player_props


def sample(g=775, t=1515, **extra):
    parent = {'O1': 'Home', 'O2': 'Away'}
    event = {'G': g, 'T': t, 'PL': {'N': 'Test Player', 'T': 1, 'I': 42}, 'C': 3.2, **extra}
    sub = {**parent, 'TG': "Players' stats", 'GE': [{'G': g, 'E': [[event]]}]}
    return parent, sub


def test_yellow_yes_real_price():
    row, = decode_player_props(*sample())
    assert (row['category'], row['line'], row['odds'], row['team']) == ('yellow_cards', .5, 3.2, 'Home')


def test_only_verified_over_and_yes():
    for g, t in [(775,1516),(1093,2206),(117,833),(118,834),(11569,16652),(3201,4366),(3217,4417)]:
        assert not decode_player_props(*sample(g,t,P=.5))
    for g,t,cat in [(3201,4365,'yellow_cards'),(3217,4416,'sot'),(3085,4197,'fouls_won'),(3305,4544,'fouls')]:
        assert decode_player_props(*sample(g,t,P=1.5))[0]['category'] == cat
        assert not decode_player_props(*sample(g,t))


def test_invalid_identity_period_lines_and_prices():
    p,s = sample()
    for field,value in [('PN','1st half'),('O1','Other'),('TG','Yellow cards')]:
        bad=deepcopy(s); bad[field]=value
        assert not decode_player_props(p,bad)
    for value in [float('nan'),float('inf'),1,0]:
        assert not decode_player_props(*sample(C=value))
    for value in [True,0,-.5,1,float('nan')]:
        assert not decode_player_props(*sample(3201,4365,P=value))
    bad=deepcopy(s);bad['GE'][0]['E'][0][0]['PL']['T']=0
    assert not decode_player_props(p,bad)


def test_collector_fetches_player_event_id_and_reuses_cache(monkeypatch):
    import time
    import netrattler_prop_sources as sources
    p,s=sample();p.update(I=10,S=time.time()+3600,SG=[{'I':11,'CI':999,'TG':"Players' stats",'PN':''}])
    monkeypatch.setattr(sources,'_1X_HOSTS',['https://22bet.com'])
    monkeypatch.setattr(sources,'_1X_LIST_CACHE',{'https://22bet.com':{'Value':[p]}})
    monkeypatch.setattr(sources,'_1X_GAME_CACHE',{('https://22bet.com','10'):{'Value':p}})
    monkeypatch.setattr(sources,'_snapshot_x1_player_markets',lambda *a:None)
    calls=[]
    def get(url,params):
        calls.append(params['id']);return {'Value':s}
    monkeypatch.setattr(sources,'_get_json',get)
    monkeypatch.setattr(sources,'_valid_player_candidate',lambda *a:True)
    assert sources.fetch_1xbet_player_props('Home','Away')[0]['category']=='yellow_cards'
    assert sources.fetch_1xbet_player_props('Home','Away')[0]['odds']==3.2
    assert sources.fetch_1xbet_player_props('Home','Away')[0]['bookmaker_host'] == 'https://22bet.com'
    assert calls==[11]


def test_observed_22bet_group_ids_use_exact_dictionary_types():
    # Compact observations from the successful 2026-11-05 player probe.
    observations = [(1175,4197,1.5,4.1,'fouls_won'),
                    (1236,4365,.5,3.0,'yellow_cards'),
                    (1250,4416,.5,1.95,'sot')]
    for group,typ,line,price,category in observations:
        row, = decode_player_props(*sample(group,typ,P=line,C=price))
        assert (row['category'],row['line'],row['odds'])==(category,line,price)
        assert not decode_player_props(*sample(group,typ+1,P=line,C=price))
    # Observed scorer groups remain excluded: first/last are not anytime.
    assert not decode_player_props(*sample(157,833,P=.5))
    assert not decode_player_props(*sample(158,834,P=.5))


def test_regular_and_including_substitution_contracts_never_share_category():
    p,s = sample(2907,9290,P=1.5)
    [normal] = decode_player_props(p,s)
    assert normal["category"]=="tackles_committed"
    assert normal["provider_contract"]=="regular_count_over"
    for g,typ in [(5564,16699),(5562,16695),(5563,16697),(5267,15988)]:
        assert not decode_player_props(*sample(g,typ,P=1.5))
        _, sub = sample(g,typ,P=1.5)
        mixed = deepcopy(s)
        mixed["GE"] += sub["GE"]
        assert decode_player_props(p,mixed)==[normal]
        mixed["GE"].reverse()
        assert decode_player_props(p,mixed)==[normal]


def test_binary_yellow_and_count_contract_conflict_is_not_deduplicated_by_price():
    p, yes = sample()
    _, over = sample(3201,4365,P=.5,C=4.5)
    [binary] = decode_player_props(p,yes)
    [count] = decode_player_props(p,over)
    assert binary["provider_contract"]=="regular_binary_yes"
    assert count["provider_contract"]=="regular_count_over"
    mixed=deepcopy(yes)
    mixed["GE"] += over["GE"]
    assert decode_player_props(p,mixed)==[]
    mixed["GE"].reverse()
    assert decode_player_props(p,mixed)==[]
    # Separate thresholds are not conflated; binary at .5 and count over 1.5.
    _, high=sample(3201,4365,P=1.5)
    mixed=deepcopy(yes); mixed["GE"] += high["GE"]
    assert {r["line"] for r in decode_player_props(p,mixed)}=={.5,1.5}


def test_conflicting_duplicates_reject_regardless_of_order_and_aliases_are_stable():
    p,regular=sample(3201,4365,P=1.5,C=2.5)
    _, duplicate=sample(1236,4365,P=1.5,C=2.5)
    mixed=deepcopy(regular); mixed["GE"]+=duplicate["GE"]
    [one]=decode_player_props(p,mixed)
    assert one["provider_group"]==1236
    mixed["GE"].reverse()
    assert decode_player_props(p,mixed)==[one]
    _, changed_price=sample(1236,4365,P=1.5,C=3.5)
    mixed["GE"]+=changed_price["GE"]
    assert decode_player_props(p,mixed)==[]
    mixed["GE"].reverse()
    assert decode_player_props(p,mixed)==[]
    assert not decode_player_props(*sample(P=1.5))  # malformed binary payload


def test_existing_parent_text_fallback_cannot_bypass_substitution_or_yellow_contracts(monkeypatch):
    import time
    import netrattler_prop_sources as sources
    p,s=sample();p.update(I=10,S=time.time()+3600,SG=[{'I':11,'CI':999,'TG':"Players' stats",'PN':''}])
    def group(g,typ,label,outcome="Over"):
        return {"G":g,"GS":label,"E":[[{"T":typ,"label":outcome,"PN":"Test Player","P":.5,"C":3.0}]]}
    p["GE"]=[
        group(9000,9001,"Total Shots Including Substitutions"),
        group(5267,15988,"Total Shots On Target"),
        group(9002,9003,"Total Yellow Cards"),
        group(9004,9005,"Player to be Booked","Yes"),
        group(9006,9007,"Total Fouls Committed On Test Player"),
        group(9008,9009,"Total Shots"),
    ]
    host="https://example.test"
    monkeypatch.setattr(sources,"_1X_HOSTS",[host])
    monkeypatch.setattr(sources,"_1X_LIST_CACHE",{host:{"Value":[p]}})
    monkeypatch.setattr(sources,"_1X_GAME_CACHE",{(host,"10"):{"Value":p},(host,"11"):{"Value":s}})
    monkeypatch.setattr(sources,"_snapshot_x1_player_markets",lambda *a:None)
    monkeypatch.setattr(sources,"_get_json",lambda *a,**kw: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(sources,"_valid_player_candidate",lambda *a:True)
    result=sources.fetch_1xbet_player_props("Home","Away")
    assert {(r["category"],r.get("provider_contract")) for r in result}=={
        ("yellow_cards","regular_binary_yes"),("shots",None)}
