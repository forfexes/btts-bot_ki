from datetime import date,datetime,timezone
import os
from unittest.mock import Mock, patch
import pytest
from netrattler_apif_history import number, completed, player_rows, corner_row, Importer

FX = {'fixture':{'id':1,'date':'2026-10-20T18:00:00Z','status':{'short':'FT'}},
      'league':{'id':39,'name':'Premier League'}, 'goals':{'home':2,'away':1},
      'teams':{'home':{'id':10,'name':'Home'},'away':{'id':20,'name':'Away'}}}


def test_missing_is_not_zero():
    assert number(None) is None
    assert number(True) is None
    assert number('nan') is None
    assert number('inf') is None
    assert number(-1) is None
    assert number(0) == 0
    rows = player_rows([{'team':{'id':10},'players':[{'player':{'id':7,'name':'Player'},
        'statistics':[{'games':{'minutes':90},'shots':{'total':0}}]}]}], FX)
    assert rows[0]['shots'] == 0
    assert rows[0]['shots_on'] is None
    assert rows[0]['fouls_drawn'] is None
    assert rows[0]['opponent'] == 'Away'


def test_unknown_team_or_no_appearance_excluded():
    assert player_rows([{'team':{'id':99},'players':[]}], FX) == []
    assert player_rows([{'team':{'id':10},'players':[{'player':{'id':1,'name':'P'},
        'statistics':[{'games':{'minutes':0}}]}]}], FX) == []


def test_corner_pair_requires_both_observed_values():
    def stats(a,b):
        return [{'team':{'id':10},'statistics':[{'type':'Corner Kicks','value':a}]},
                {'team':{'id':20},'statistics':[{'type':'Corner Kicks','value':b}]}]
    assert corner_row(stats(0,4), FX)['home_corners'] == 0
    assert corner_row(stats(None,4), FX) is None
    assert corner_row(stats(4,31), FX) is None


def test_future_and_today_not_used_as_history():
    assert not completed(FX, '2026-10-20')
    assert completed(FX, '2026-10-21')


def test_capacity_blocks_before_write():
    imp = Importer.__new__(Importer)
    imp.quota_guard = _parser_test_guard()
    imp.sb='https://example.invalid'; imp.h={}; imp.ceiling=430
    response = Mock(); response.json.return_value={'mb':430}
    with patch('netrattler_apif_history.requests.post', return_value=response) as post:
        with pytest.raises(RuntimeError, match='capacity'):
            imp.save('table', [{'x':1}], 'x')
        assert post.call_count == 1  # only the size RPC, never an INSERT


def test_same_corner_match_from_two_sources_is_one_game():
    from netrattler_corner_history import team_corner_profile
    row={'Date':'2026-10-20','HomeTeam':'Home','AwayTeam':'Away','HC':0,'AC':4,'FTHG':2,'FTAG':1}
    result=team_corner_profile([dict(row,_source='api-football'),row], 'Home', '2026-10-21', min_games=1)
    assert result['games'] == 1
    assert result['avg_corners_for'] == 0


def test_full_player_batch_budget_stops_player_calls_but_keeps_corners():
    from copy import deepcopy
    imp=Importer.__new__(Importer)
    imp.calls=0; imp.max_calls=400; imp.initial_mb=425
    history=[]
    for fid in range(1,4):
        fx=deepcopy(FX); fx['fixture']['id']=fid; history.append(fx)
    upcoming=deepcopy(FX); upcoming['fixture']['status']['short']='NS'; upcoming['fixture']['date']=datetime.now(timezone.utc).isoformat(); upcoming['league']['season']=2026
    def api(path, params):
        imp.calls += 1
        if path == '/fixtures':
            return history if 'team' in params else [upcoming]
        return []
    imp.api=Mock(side_effect=api)
    imp.rest=Mock(return_value=[])
    imp.save=Mock(side_effect=lambda table,rows,conflict: len(rows))
    imp.capacity=Mock(return_value=425)
    with patch.dict('os.environ', {'APIF_HISTORY_MAX_PLAYER_ROWS':'31'}), \
         patch('netrattler_apif_history.verified_fixture_player_rows', return_value=[{} for _ in range(30)]):
        result=imp.run()
    assert result['player_calls'] == 2
    assert result['corner_calls'] == 3
    assert result['inserted_players'] == 30


def test_corner_store_does_not_modify_elo_or_ml_csv_loader():
    from types import SimpleNamespace
    import netrattler_api_corner_store as store
    original=Mock(return_value=[{'HomeTeam':'CSV','AwayTeam':'Other'}])
    bot=SimpleNamespace(_fd_co_uk_load_csv=original,API_FOOTBALL_LEAGUES={'League':39},log=Mock())
    response=Mock()
    response.json.return_value=[dict(match_date='2026-10-20',home_team='Home',away_team='Away',
        home_corners=0,away_corners=4,home_goals=2,away_goals=1)]
    empty=Mock()
    empty.json.return_value=[]
    # Store paginates until an empty page (PostgREST may cap pages), so end with [].
    with patch.dict(os.environ,{'SUPABASE_URL':'https://example.invalid','SUPABASE_KEY':'test'}), \
         patch('netrattler_api_corner_store.requests.get',side_effect=[response,empty]) as get:
        store.install(bot)
        assert bot._fd_co_uk_load_csv is original
        assert len(bot._ntr_corner_history('League'))==2
        assert len(bot._fd_co_uk_load_csv('League'))==1
        bot._ntr_corner_history('League')
        assert get.call_count==2
        store.install(bot)
        assert bot._fd_co_uk_load_csv is original


def test_plan_limit_on_one_date_does_not_abort_run():
    from netrattler_apif_response import PlanLimitError, checked_response
    resp = Mock(ok=True)
    resp.json.return_value = {"errors": {"plan": "Free plans do not have access to this date"}, "response": []}
    with pytest.raises(PlanLimitError):
        checked_response(resp)
    resp.json.return_value = {"errors": {"token": "bad"}, "response": []}
    with pytest.raises(RuntimeError) as e:
        checked_response(resp)
    assert not isinstance(e.value, PlanLimitError)


def test_player_rows_carry_is_home():
    import netrattler_apif_history as h
    fx = {'fixture': {'id': 9, 'date': '2026-12-01T15:00:00+00:00'}, 'league': {'name': 'L'},
          'teams': {'home': {'id': 1, 'name': 'A'}, 'away': {'id': 2, 'name': 'B'}}}
    payload = [{'team': {'id': t}, 'players': [{'player': {'id': 10 + t, 'name': 'P%d' % t},
                'statistics': [{'games': {'minutes': 90}}]}]} for t in (1, 2)]
    fn = [getattr(h, n) for n in dir(h) if n.endswith('player_rows') or n == 'player_rows']
    rows = fn[0](payload, fx) if fn else []
    assert {r['team']: r['is_home'] for r in rows} == {'A': True, 'B': False}


# Only an authenticated, explicitly empty HTTP 200 response may defer a call.
def _parser_test_guard():
    """Parser/transport-only fixtures have no real quota; guard tests below
    independently exercise the production status and header validation path."""
    import netrattler_apif_history as h
    guard = Mock(snapshot=(75000, 70000, 450, 400, 0), stopped=None, TIMEOUT=25.0)
    guard.stop.side_effect = lambda reason: (_ for _ in ()).throw(h.HistoryQuotaPaused(reason))
    def observe(response, *args, **kwargs):
        if not 200 <= response.status_code < 300:
            guard.stop(f"provider_http_{response.status_code}")
    guard.observe.side_effect = observe
    return guard


def _empty_envelope(path, fid=1, **changes):
    body={"get":path[1:],"parameters":{"fixture":str(fid)},"errors":[],"results":0,
          "paging":{"current":1,"total":1},"response":[]}
    body.update(changes)
    return Mock(ok=True,status_code=200,json=lambda:body)


def test_explicit_empty_envelope_excludes_denials_and_incomplete_payloads():
    from netrattler_apif_history import explicit_empty_fixture_response
    path="/fixtures/players"
    assert explicit_empty_fixture_response(_empty_envelope(path),path,{"fixture":1},[])
    for changed in ({"get":"fixtures/statistics"},{"parameters":{"fixture":2}},{"errors":{"requests":"limit"}},
                    {"results":1},{"results":False},{"paging":{"current":1,"total":2}},
                    {"response":[{}]},{"parameters":{"fixture":True}}):
        assert not explicit_empty_fixture_response(_empty_envelope(path,**changed),path,{"fixture":1},[])
    for status in (402,429,503):
        response=_empty_envelope(path); response.status_code=status
        assert not explicit_empty_fixture_response(response,path,{"fixture":1},[])
    assert not explicit_empty_fixture_response(_empty_envelope("/fixtures"),"/fixtures",{"fixture":1},[])


def test_actual_api_outcome_never_caches_transport_or_invalid_empty():
    import netrattler_apif_history as h
    imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=20;imp.api_key="test-key"
    path="/fixtures/players";params={"fixture":1}
    with patch.object(h.requests.Session,"get",side_effect=h.requests.exceptions.Timeout):
        with pytest.raises(h.HistoryQuotaPaused, match="provider_transport_error"):
            imp.api(path,params)
        assert imp._last_api_outcome is None
    with patch.object(h.requests.Session,"get",return_value=_empty_envelope(path,paging={"current":1,"total":2})):
        assert imp.api(path,params)==[]
        assert imp._last_api_outcome=="provider_response"
    response=_empty_envelope(path);response.ok=False;response.status_code=429
    with patch.object(h.requests.Session,"get",return_value=response):
        with pytest.raises(RuntimeError):
            imp.api(path,params)
        assert imp._last_api_outcome is None
    with patch.object(h.requests.Session,"get",return_value=_empty_envelope(path)):
        assert imp.api(path,params)==[]
        assert imp._last_api_outcome=="explicit_empty"


def _cache_bytes(cache):
    import io
    buf=io.BytesIO()
    tmp=Mock(); tmp.__enter__=Mock(return_value=tmp); tmp.__exit__=Mock(return_value=False)
    tmp.name="temporary"; tmp.write=buf.write
    with patch("netrattler_apif_history.tempfile.NamedTemporaryFile",return_value=tmp), \
         patch("netrattler_apif_history.os.replace") as replaced, patch("netrattler_apif_history.os.path.islink",return_value=False):
        cache.persist()
        replaced.assert_called_once()
    return buf.getvalue()


def _load_cache(data, clock, key="test-key"):
    import io
    from netrattler_apif_history import EmptyHistoryCache
    with patch("builtins.open",side_effect=lambda *a,**k:io.BytesIO(data)), \
         patch("netrattler_apif_history.os.path.islink",return_value=False), \
         patch("netrattler_apif_history.os.path.isfile",return_value=True):
        return EmptyHistoryCache("cache.json",key,clock=clock)


def test_signed_cache_exact_identity_expiry_and_poison_fail_open():
    import json,hmac
    from copy import deepcopy
    from netrattler_apif_history import EmptyHistoryCache,EMPTY_HISTORY_TTL,EMPTY_HISTORY_MAX_BYTES
    now=[100.0]; clock=lambda:now[0]
    with patch("builtins.open",side_effect=FileNotFoundError):
        cache=EmptyHistoryCache("cache.json","test-key",clock=clock)
    cache.remember("/fixtures/players",FX)
    data=_cache_bytes(cache)
    assert len(data)<=EMPTY_HISTORY_MAX_BYTES
    assert b"test-key" not in data and b"Home" not in data and b"fixtures" not in data
    loaded=_load_cache(data,clock)
    assert loaded.hit("/fixtures/players",FX)
    assert not loaded.hit("/fixtures/statistics",FX)
    changed=deepcopy(FX); changed["teams"]["home"]["id"]=99
    assert not loaded.hit("/fixtures/players",changed)
    changed=deepcopy(FX); changed["fixture"]["date"]="2026-10-20T19:00:00Z"
    assert not loaded.hit("/fixtures/players",changed)
    assert not _load_cache(data,clock,"other-key").hit("/fixtures/players",FX)
    body=json.loads(data); body["entries"][0][1]+=1
    assert not _load_cache(json.dumps(body).encode(),clock).hit("/fixtures/players",FX)
    # Even an authenticated duplicate list is rejected, never partly used.
    body=json.loads(data); body["entries"].append(body["entries"][0])
    body["mac"]=hmac.digest(cache._key,cache._encoded(body["entries"]),"sha256").hex()
    assert not _load_cache(json.dumps(body).encode(),clock).hit("/fixtures/players",FX)
    assert not _load_cache(b"x"*(EMPTY_HISTORY_MAX_BYTES+1),clock).hit("/fixtures/players",FX)
    now[0]+=EMPTY_HISTORY_TTL
    assert not loaded.hit("/fixtures/players",FX)
    assert not _load_cache(data,clock).hit("/fixtures/players",FX)


def test_empty_cache_bound_and_no_extension_on_hit():
    from copy import deepcopy
    from netrattler_apif_history import EmptyHistoryCache,EMPTY_HISTORY_MAX_ENTRIES,EMPTY_HISTORY_MAX_BYTES
    now=[100.]
    with patch("builtins.open",side_effect=FileNotFoundError):
        cache=EmptyHistoryCache("cache.json","test-key",clock=lambda:now[0])
    for fid in range(1,EMPTY_HISTORY_MAX_ENTRIES+30):
        fx=deepcopy(FX);fx["fixture"]["id"]=fid;cache.remember("/fixtures/players",fx)
    assert len(cache.entries)==EMPTY_HISTORY_MAX_ENTRIES
    data=_cache_bytes(cache); assert len(data)<=EMPTY_HISTORY_MAX_BYTES
    before=dict(cache.entries)
    now[0]+=30
    cache.hit("/fixtures/players",FX)
    assert cache.entries==before


def test_actual_importer_skips_only_proven_empty_then_retries_and_measures():
    from copy import deepcopy
    from datetime import timedelta
    import netrattler_apif_history as h
    import json
    now=[100.]
    with patch("builtins.open",side_effect=FileNotFoundError):
        cache=h.EmptyHistoryCache("cache.json","test-key",clock=lambda:now[0])
    history=deepcopy(FX)
    history["fixture"]["date"]=(datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
    upcoming=deepcopy(FX); upcoming["fixture"]["id"]=2
    upcoming["fixture"]["status"]["short"]="NS"; upcoming["fixture"]["date"]=datetime.now(timezone.utc).isoformat()
    upcoming["league"]["season"]=2026
    def cycle(cache, measured=False, existing=False):
        imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=100;imp.initial_mb=100
        imp.api_key="test-key";imp.empty_cache=cache;imp.capacity=Mock(return_value=100)
        imp.rest=Mock(side_effect=lambda table,params: [{"fixture_id":1}] if existing else [])
        imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
        def api(path,params):
            if path=="/fixtures":
                imp.calls+=1
                return [history] if "team" in params else [upcoming]
            return Importer.api(imp,path,params)
        imp.api=api
        def response(url,params,**kwargs):
            path=url.replace(h.BASE,"")
            if measured and path=="/fixtures/statistics":
                rows=[{"team":{"id":10},"statistics":[{"type":"Corner Kicks","value":0}]},
                      {"team":{"id":20},"statistics":[{"type":"Corner Kicks","value":4}]}]
                return _empty_envelope(path,results=2,response=rows)
            return _empty_envelope(path)
        with patch.object(cache,"persist"),patch.object(h.requests.Session,"get",side_effect=response) as get, \
             patch.dict(os.environ,{"APIF_CAPTURE_COMPACT_PROOF":"0","APIF_HISTORY_MAX_TEAMS":"2"}):
            report=imp.run()
        return report,get,imp.save
    first,get,save=cycle(cache)
    assert get.call_count==2 and first["player_calls"]==first["corner_calls"]==1
    assert first["inserted_players"]==first["inserted_corners"]==0
    save.assert_not_called()
    restored=_load_cache(_cache_bytes(cache),lambda:now[0])
    second,get,save=cycle(restored)
    assert second["explicitly_empty_deferred"]=={"players":1,"corners":1}
    get.assert_not_called();save.assert_not_called()
    existing,get,save=cycle(restored,existing=True)
    assert existing["explicitly_empty_deferred"]=={"players":0,"corners":0}
    get.assert_not_called()
    now[0]+=h.EMPTY_HISTORY_TTL
    after,get,save=cycle(restored,measured=True)
    assert get.call_count==2 and after["inserted_corners"]==1
    assert save.call_args.args[0]=="netrattler_api_corner_history"
    assert save.call_args.args[1][0]["home_corners"]==0


def test_workflow_cache_guard_is_schedule_only_and_bounded():
    from pathlib import Path
    text=(Path(__file__).with_name(".github")/"workflows"/"netrattler_apif_history.yml").read_text()
    assert "actions: read" in text
    assert text.count("actions/cache/usage")==2
    assert text.count("9000000000")==2
    assert "github.event_name == 'schedule' && github.ref == 'refs/heads/main'" in text
    assert "actions/cache/restore@v4" in text and "actions/cache/save@v4" in text
    assert "size <= 65536" in text
    assert 'if: ${{ steps.empty-cache-save-check.outputs.allowed == \'true\' }}' in text


def _extension_fixture(fid, day, home, away, status="FT"):
    return {"fixture":{"id":fid,"date":day.isoformat(),"status":{"short":status}},
            "league":{"id":39,"name":"Premier League","season":2026},
            "teams":{"home":{"id":home,"name":f"Team {home}"},"away":{"id":away,"name":f"Team {away}"}},
            "goals":{"home":1,"away":0}}


def _extension_history():
    from datetime import timedelta
    today=datetime.now(timezone.utc)
    upcoming=_extension_fixture(500,today,10,20,"NS")
    home=[_extension_fixture(101+i,today-timedelta(days=i+2),10,30) for i in range(30)]
    away=[_extension_fixture(201+i,today-timedelta(days=i+2),40,20) for i in range(30)]
    return upcoming,home,away


def test_extension_only_exact_unique_upcoming_undercovered_teams_16_to_25():
    from netrattler_apif_history import bounded_player_extension
    upcoming,home,away=_extension_history()
    h=(10,39,2026); a=(20,39,2026)
    windows={h:home,a:away}; native={h:[upcoming],a:[upcoming]}
    primary={fx["fixture"]["id"] for fx in home[:15]+away[:15]}
    markers={fx["fixture"]["id"] for fx in home[:3]+away[:5]}
    ids,teams=bounded_player_extension(windows,native,markers,primary,set())
    assert teams==2 and len(ids)==20
    assert ids[:4]==[116,216,117,217]
    assert set(ids)==set(range(116,126))|set(range(216,226))
    # Markers, not player-level measured coverage: don't extend a fully
    # marked primary window under this conservative strategy.
    ids,teams=bounded_player_extension(windows,native,markers|{fx["fixture"]["id"] for fx in home[:15]},primary,{216})
    assert teams==1 and len(ids)==9 and 216 not in ids and all(fid>=217 for fid in ids)
    # Exact upcoming uniqueness mandatory, no fuzzy team fallback.
    ids,teams=bounded_player_extension(windows,{h:[upcoming,upcoming],a:[]},markers,primary,set())
    assert ids==[] and teams==0
    from copy import deepcopy
    bad=deepcopy(upcoming);bad["teams"]["home"]["id"]=999
    ids,teams=bounded_player_extension(windows,{h:[bad]},markers,primary,set())
    assert ids==[] and teams==0
    tbd=deepcopy(upcoming);tbd["fixture"]["status"]["short"]="TBD"
    ids,teams=bounded_player_extension(windows,{h:[tbd]},markers,primary,set())
    assert ids==[] and teams==0


def test_actual_extension_uses_only_spare_budget_and_preserves_baseline_calls():
    from netrattler_apif_history import Importer
    upcoming,home,away=_extension_history()
    def cycle(enabled, cap=400, retry=False, all_known=False):
        imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=cap;imp.initial_mb=100
        imp.capacity=Mock(return_value=100);imp.save=Mock(side_effect=lambda t,r,c:len(r))
        calls=[]
        def api(path,params):
            calls.append((path,dict(params)))
            fid=params.get("fixture",0)
            added=path=="/fixtures/players" and (116<=fid<=125 or 216<=fid<=225)
            imp.calls+=2 if added and retry else 1
            imp._last_api_outcome="provider_response"
            if path=="/fixtures":
                return (home if params["team"]==10 else away) if "team" in params else [upcoming]
            return []
        imp.api=api
        known=set(range(101,104))|set(range(201,206))
        if all_known: known=set(range(101,116))|set(range(201,216))
        def rest(table,params):
            if table=="fplci_player_match":
                fid=int(params["match_id"].split(":")[-1])
                return [{"player_id":1}] if fid in known else []
            return []
        imp.rest=rest
        with patch.dict(os.environ,{"APIF_HISTORY_PLAYER_EXTENSION":"1" if enabled else "0",
                                     "APIF_HISTORY_MAX_TEAMS":"2","APIF_CAPTURE_COMPACT_PROOF":"0"}):
            report=imp.run()
        imp.save.assert_not_called()
        return report,calls
    baseline,calls=cycle(False)
    extended,more=cycle(True,retry=True)
    assert more[:len(calls)]==calls
    extra=more[len(calls):]
    assert len(extra)==10 and all(path=="/fixtures/players" for path,_ in extra)
    assert extended["player_extension_actual_attempts"]==20
    assert extended["player_extension_provider_calls"]==10
    assert extended["corner_calls"]==baseline["corner_calls"]==60
    assert extended["api_calls"]-baseline["api_calls"]==20
    # Tight budget leaves normal path identical; no added provider attempts.
    tight,tight_calls=cycle(True,cap=baseline["api_calls"])
    assert tight_calls==calls[:len(tight_calls)]
    assert tight["player_extension_actual_attempts"]==0
    full,full_calls=cycle(True,all_known=True)
    assert full["player_extension_actual_attempts"]==0


def test_actual_extension_respects_existing_and_empty_ttl_markers():
    from netrattler_apif_history import Importer
    upcoming,home,away=_extension_history()
    imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=400;imp.initial_mb=100
    imp.capacity=Mock(return_value=100)
    imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
    imp.empty_cache=Mock()
    imp.empty_cache.hit.side_effect=lambda path,fx:path=="/fixtures/players" and fx["fixture"]["id"]==216
    calls=[]
    def api(path,params):
        calls.append((path,dict(params)));imp.calls+=1
        imp._last_api_outcome="provider_response"
        if path=="/fixtures":
            return (home if params["team"]==10 else away) if "team" in params else [upcoming]
        if path=="/fixtures/players" and params["fixture"]==117:
            return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+i,"name":f"Player {chr(65+i)}{chr(65+tid//10)}"},
                    "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for i in range(11)]}
                    for tid in (10,30)]
        return []
    imp.api=api
    imp.rest=Mock(side_effect=lambda table,params:[{"player_id":1}]
                  if table=="fplci_player_match" and params["match_id"]=="eq.apif:116" else [])
    with patch.dict(os.environ,{"APIF_HISTORY_PLAYER_EXTENSION":"1","APIF_HISTORY_MAX_TEAMS":"2",
                                 "APIF_CAPTURE_COMPACT_PROOF":"0"}):
        report=imp.run()
    detail={params["fixture"] for path,params in calls if path=="/fixtures/players"}
    assert 116 not in detail and 216 not in detail and 117 in detail
    assert report["explicitly_empty_deferred"]["players"]==0
    assert report["player_extension_cached_candidates_excluded"]==1
    assert report["player_extension_existing_markers_skipped"]==1
    assert report["player_extension_inserted_rows"]==22
    saves=[call for call in imp.save.call_args_list if call.args[0]=="fplci_player_match"]
    assert len(saves)==1 and all(row["shots"]==0 for row in saves[0].args[1])
    assert all(row["match_id"]=="apif:117" for row in saves[0].args[1])
    assert report["player_extension_actual_attempts"]<=20


def test_extension_workflow_is_only_existing_main_schedule():
    from pathlib import Path
    text=(Path(__file__).with_name(".github")/"workflows"/"netrattler_apif_history.yml").read_text()
    assert "APIF_HISTORY_PLAYER_EXTENSION: ${{ github.event_name == 'schedule' && github.ref == 'refs/heads/main' && '1' || '0' }}" in text
    assert "APIF_HISTORY_MAX_CALLS: '5000'" in text
    assert "APIF_HISTORY_MAX_PLAYER_ROWS: '40000'" in text


def test_extension_cached_candidates_do_not_consume_nomination_cap_on_repeat():
    from datetime import timedelta
    from netrattler_apif_history import Importer,EmptyHistoryCache,EMPTY_HISTORY_TTL
    today=datetime.now(timezone.utc)
    upcoming=[_extension_fixture(500,today,10,20,"NS"),_extension_fixture(501,today,50,60,"NS")]
    history={}
    for index,tid in enumerate((10,20,50,60),1):
        history[tid]=[_extension_fixture(index*100+i+1,today-timedelta(days=i+2),tid,tid+1000)
                      for i in range(30)]
    extras={fx["fixture"]["id"] for rows in history.values() for fx in rows[15:25]}
    now=[100.]
    with patch("builtins.open",side_effect=FileNotFoundError):
        cache=EmptyHistoryCache("cache.json","fixture-test-key",clock=lambda:now[0])
    def cycle(cache):
        imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=400;imp.initial_mb=100
        imp.capacity=Mock(return_value=100);imp.empty_cache=cache
        imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
        imp.rest=Mock(return_value=[])
        calls=[]
        def api(path,params):
            calls.append((path,dict(params)));imp.calls+=1
            imp._last_api_outcome="provider_response"
            if path=="/fixtures":
                return history[params["team"]] if "team" in params else upcoming
            # Only optional extension responses are explicit-empty here.
            # Keep primary/corner requests unchanged between cycles.
            if path=="/fixtures/players" and params["fixture"] in extras:
                imp._last_api_outcome="explicit_empty"
            return []
        imp.api=api
        with patch.object(cache,"persist"),patch.dict(os.environ,{"APIF_HISTORY_PLAYER_EXTENSION":"1",
                     "APIF_HISTORY_MAX_TEAMS":"4","APIF_CAPTURE_COMPACT_PROOF":"0"}):
            report=imp.run()
        imp.save.assert_not_called()
        extended=[params["fixture"] for path,params in calls if path=="/fixtures/players" and params["fixture"] in extras]
        baseline=[(path,params) for path,params in calls if not(path=="/fixtures/players" and params["fixture"] in extras)]
        return report,extended,baseline,imp.rest.call_count
    first,a,baseline,reads=cycle(cache)
    with patch("builtins.open",side_effect=FileNotFoundError):
        no_state=EmptyHistoryCache("cache.json","fixture-test-key",clock=lambda:now[0])
    _,same,baseline_without_cache,reads_without_cache=cycle(no_state)
    assert same==a and baseline_without_cache==baseline and reads_without_cache==reads
    cache=_load_cache(_cache_bytes(cache),lambda:now[0],key="fixture-test-key")
    repeated,b,baseline2,reads2=cycle(cache)
    assert len(a)==len(b)==19
    assert [fid//100 for fid in a[:4]]==[1,2,3,4]
    assert [fid//100 for fid in b[:4]]==[1,2,3,4]
    assert not set(a)&set(b)
    assert baseline==baseline2
    assert first["player_extension_candidate_fixtures"]==repeated["player_extension_candidate_fixtures"]==20
    assert repeated["player_extension_cached_candidates_excluded"]==19
    assert repeated["player_extension_teams_with_incomplete_markers"]==4
    assert first["player_extension_actual_attempts"]==repeated["player_extension_actual_attempts"]==19<=20
    assert reads2==reads # nomination cache check does not add a DB query
    # The final two native candidates are still eligible, not marked complete.
    cache=_load_cache(_cache_bytes(cache),lambda:now[0],key="fixture-test-key")
    third,c,baseline3,reads3=cycle(cache)
    assert len(c)==2 and not (set(c)&(set(a)|set(b)))
    assert reads3<reads
    cache=_load_cache(_cache_bytes(cache),lambda:now[0],key="fixture-test-key")
    fourth,d,baseline4,reads4=cycle(cache)
    assert not d and fourth["player_extension_candidate_fixtures"]==0
    assert fourth["player_extension_cached_candidates_excluded"]==40
    assert fourth["player_extension_teams_with_incomplete_markers"]==4
    assert baseline==baseline3==baseline4
    # Expiry is not a permanent missing-data marker. Revisit original candidates.
    now[0]+=EMPTY_HISTORY_TTL
    expired,e,baseline5,reads5=cycle(cache)
    assert e==a and baseline5==baseline and reads5==reads
    assert expired["player_extension_cached_candidates_excluded"]==0


def test_empty_detail_envelope_actual_transport_counts_exclusive_cause_without_admission_change():
    import netrattler_apif_history as h
    imp=Importer.__new__(Importer);imp.quota_guard=_parser_test_guard();imp.calls=0;imp.max_calls=30;imp.api_key="test-key"
    path="/fixtures/players";params={"fixture":1}
    cases=[("endpoint_missing",{"get":None}, "get"),
           ("endpoint_mismatch",{"get":"fixtures/statistics"},None),
           ("fixture_echo_missing",{"parameters":{}},None),
           ("fixture_echo_mismatch",{"parameters":{"fixture":2}},None),
           ("errors_missing",{}, "errors"),
           ("results_not_zero",{"results":False},None),
           ("results_missing",{},"results"),
           ("paging_missing",{"paging":{}},None),
           ("paging_not_single",{"paging":{"current":1,"total":2}},None),
           ("explicit_empty_proof",{},None)]
    for reason,changes,missing in cases:
        response=_empty_envelope(path,**changes)
        if missing:
            response.json().pop(missing)
        with patch.object(h.requests.Session,"get",return_value=response):
            assert imp.api(path,params)==[]
        assert imp._last_api_outcome == ("explicit_empty" if reason=="explicit_empty_proof" else "provider_response")
        assert imp._empty_detail_envelopes["fixtures/players"][reason]==1
    with patch.object(h.requests.Session,"get",return_value=_empty_envelope("/fixtures/statistics")):
        imp.api("/fixtures/statistics",params)
    with patch.object(h.requests.Session,"get",return_value=_empty_envelope(path,response=[{}],results=1)):
        imp.api(path,params)
    with patch.object(h.requests.Session,"get",side_effect=h.requests.exceptions.Timeout):
        with pytest.raises(h.HistoryQuotaPaused, match="provider_transport_error"):
            imp.api(path,params)
    assert imp._empty_detail_envelopes=={"fixtures/players":{reason:1 for reason,_,_ in cases},
                                        "fixtures/statistics":{"explicit_empty_proof":1}}
    assert imp.calls==len(cases)+3

def test_full_importer_reuses_restored_proofs_during_cyclic_overflow():
    from datetime import timedelta
    import netrattler_apif_history as h
    now = [100.]
    clock = lambda: now[0]
    today = datetime.now(timezone.utc)
    upcoming = [_extension_fixture(9000+i, today, 100+i*2, 101+i*2, "NS")
                for i in range(6)]
    histories = {team: [_extension_fixture(team*100+i, today-timedelta(days=i+2), team, 90000+team)
                       for i in range(40)] for team in range(100,112)}
    def cycle(cache):
        imp = Importer.__new__(Importer)
        imp.quota_guard = _parser_test_guard()
        imp.calls=0; imp.max_calls=2000; imp.initial_mb=100
        imp.api_key="test-key"; imp.empty_cache=cache
        imp.capacity=Mock(return_value=100)
        imp.rest=Mock(return_value=[])
        imp.save=Mock(side_effect=AssertionError("empty is not a measurement"))
        def api(path, params):
            if path=="/fixtures":
                imp.calls+=1
                return histories[params["team"]] if "team" in params else upcoming
            return Importer.api(imp,path,params)
        imp.api=api
        def response(url, params, **kwargs):
            now[0]+=0.1
            return _empty_envelope(url.replace(h.BASE,""),fid=params["fixture"])
        with patch.object(cache,"persist"), patch.object(h.requests.Session,"get",side_effect=response) as get, \
             patch.dict(os.environ,{"APIF_CAPTURE_COMPACT_PROOF":"0","APIF_HISTORY_MAX_TEAMS":"12",
                                    "APIF_HISTORY_PLAYER_EXTENSION":"0"}):
            report=imp.run()
        imp.save.assert_not_called()
        assert report["inserted_players"]==report["inserted_corners"]==0
        return report,get.call_count,imp.rest.call_count
    with patch("netrattler_apif_history.os.path.isfile",return_value=False):
        first_cache=h.EmptyHistoryCache("cache.json","test-key",clock=clock)
    first,calls,reads=cycle(first_cache)
    assert calls==660 and len(first_cache.entries)==512
    data=_cache_bytes(first_cache)
    restored=_load_cache(data,clock)
    snapshot=dict(restored.entries)
    second,second_calls,second_reads=cycle(restored)
    assert second_calls==148
    assert sum(second["explicitly_empty_deferred"].values())==512
    assert second_reads==reads
    assert restored._restored==snapshot and len(restored.entries)==512
    assert len(_cache_bytes(restored))<=h.EMPTY_HISTORY_MAX_BYTES
    now[0]+=h.EMPTY_HISTORY_TTL
    third,third_calls,third_reads=cycle(restored)
    assert third_calls==calls and third_reads==reads


def test_api_history_session_loopback_request_parity_denial_and_closure(monkeypatch):
    """Exercise the actual Importer API method and run lifecycle on one local TCP connection."""
    import json
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import netrattler_apif_history as h

    payload = {
        "get": "fixtures/players", "parameters": {"fixture": "1"},
        "errors": [], "results": 1, "paging": {"current": 1, "total": 1},
        "response": [{"team": {"id": 10}, "players": []}],
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    seen = []
    connections = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get("x-apisports-key"),
                         self.headers.get("Cookie"), self.headers.get("Authorization")))
            if self.path.endswith("fixture=2"):
                self.send_response(302)
                self.send_header("Location", "/leak")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "unwanted=provider; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Server(ThreadingHTTPServer):
        def get_request(self):
            sock, addr = super().get_request()
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connections.append(addr)
            return sock, addr

    server = Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(h, "BASE", f"http://127.0.0.1:{server.server_port}")
    # Loopback only: never let CI proxy/NETRC configuration redirect the test.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("NETRC", "/nonexistent-test-netrc")
    imp = Importer.__new__(Importer)
    imp.quota_guard = _parser_test_guard()
    imp.calls = 0
    imp.max_calls = 3
    imp.api_key = "local-test-key"
    snapshots = []

    def execute():
        for _ in range(2):
            assert imp.api("/fixtures/players", {"fixture": 1}) == payload["response"]
            snapshots.append(imp._api_session)
            assert not imp._api_session.cookies
        # Validate no credential-bearing redirect; also ensure failure closes pool.
        imp.api("/fixtures/players", {"fixture": 2})

    monkeypatch.setattr(imp, "_run", execute)
    try:
        with pytest.raises(RuntimeError, match="provider_http_302"):
            imp.run()
        assert imp._api_session is None
        assert snapshots[0] is snapshots[1]
        assert imp.calls == 3
        assert len(connections) == 1
        assert seen == [
            ("/fixtures/players?fixture=1", "local-test-key", None, None),
            ("/fixtures/players?fixture=1", "local-test-key", None, None),
            ("/fixtures/players?fixture=2", "local-test-key", None, None),
        ]
        with pytest.raises(ValueError, match="Unsupported history API endpoint"):
            imp.api("//other.example", {})
        assert imp.calls == 3
    finally:
        imp._close_api_session()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("status", [401, 402, 403, 429, 500, 503])
def test_api_session_http_failures_do_not_retry_or_switch(status):
    import netrattler_apif_history as h
    imp = Importer.__new__(Importer)
    imp.quota_guard = _parser_test_guard()
    imp.calls = 0
    imp.max_calls = 4
    imp.api_key = "test-key"
    response = Mock(ok=False, status_code=status)
    session = Mock()
    session.get.return_value = response
    with patch.object(h.requests, "Session", return_value=session) as factory:
        with pytest.raises(RuntimeError, match=f"provider_http_{status}"):
            imp.api("/fixtures/players", {"fixture": 1})
        factory.assert_called_once_with()
        session.get.assert_called_once_with(
            h.BASE + "/fixtures/players", headers={"x-apisports-key": "test-key"},
            params={"fixture": 1}, timeout=25, allow_redirects=False,
        )
        assert imp.calls == 1
        assert imp._last_api_outcome is None
        assert session.cookies.clear.call_count == 2
    imp._close_api_session()
    session.close.assert_called_once_with()


def test_api_session_retry_and_provider_json_parity():
    import netrattler_apif_history as h
    imp = Importer.__new__(Importer)
    imp.quota_guard = _parser_test_guard()
    imp.calls = 0
    imp.max_calls = 1
    imp.api_key = "test-key"
    session = Mock()
    session.get.side_effect = h.requests.exceptions.Timeout
    with patch.object(h.requests, "Session", return_value=session):
        with pytest.raises(h.HistoryQuotaPaused, match="provider_transport_error"):
            imp.api("/fixtures/players", {"fixture": 1})
        assert imp._last_api_outcome is None
        assert imp.calls == session.get.call_count == 1
        with pytest.raises(RuntimeError, match="History API budget reached"):
            imp.api("/fixtures/players", {"fixture": 1})
        assert session.get.call_count == 1
    imp._close_api_session()

    for response, expected in [
        (Mock(ok=True, status_code=200, **{"json.side_effect": ValueError}), "invalid_json"),
        (_empty_envelope("/fixtures/players", errors={"requests": "quota"}), "provider_response_error"),
    ]:
        imp.calls = 0
        imp.max_calls = 4
        session = Mock()
        session.get.return_value = response
        imp._api_session = session
        with pytest.raises(RuntimeError, match=expected):
            imp.api("/fixtures/players", {"fixture": 1})
        assert session.get.call_count == imp.calls == 1
        imp._close_api_session()

    imp.calls = 0
    session = Mock()
    session.get.side_effect = [
        h.requests.exceptions.ConnectionError(),
        _empty_envelope("/fixtures/players"),
    ]
    imp._api_session = session
    with pytest.raises(h.HistoryQuotaPaused, match="provider_transport_error"):
        imp.api("/fixtures/players", {"fixture": 1})
    assert imp._last_api_outcome is None
    assert imp.calls == session.get.call_count == 1
    imp._close_api_session()


def _quota_headers(daily=75000, left=70000, minute=450, minute_left=400):
    return {"x-ratelimit-requests-limit":str(daily), "x-ratelimit-requests-remaining":str(left),
            "X-RateLimit-Limit":str(minute), "X-RateLimit-Remaining":str(minute_left)}


def _quota_status(headers=None, active=True, current=5000, limit=75000):
    return Mock(status_code=200, ok=True, headers=headers if headers is not None else _quota_headers(),
                json=lambda:{"get":"status","errors":[],"results":1,"response":{
                    "subscription":{"active":active},"requests":{"current":current,"limit_day":limit},
                    "account":{"email":"never-log@example.invalid"}}})


def _quota_importer(cap=20):
    import netrattler_apif_history as h
    with patch.dict(os.environ, {"SUPABASE_URL":"https://example.invalid","SUPABASE_KEY":"fake",
                                  "API_FOOTBALL_KEYS":"fake-key,other-key","APIF_HISTORY_MAX_CALLS":str(cap),
                                  "APIF_HISTORY_EMPTY_CACHE":""}), patch.object(Importer,"capacity",return_value=100):
        imp = Importer()
    now = [0.0]
    imp.quota_guard = h.HistoryQuotaGuard(clock=lambda:now[0], sleep=lambda duration:now.__setitem__(0,now[0]+duration))
    return imp, now


def test_history_quota_status_and_every_response_are_bounded():
    import netrattler_apif_history as h
    imp, now = _quota_importer()
    first = _empty_envelope("/fixtures/players")
    first.headers = _quota_headers(left=69999,minute_left=399)
    second = _empty_envelope("/fixtures/players")
    second.headers = _quota_headers(left=69998,minute_left=398)
    session = Mock()
    session.get.side_effect = [_quota_status(), first, second]
    with patch.object(h.requests,"Session",return_value=session):
        assert imp.api("/fixtures/players",{"fixture":1}) == []
        assert imp.api("/fixtures/players",{"fixture":1}) == []
    assert imp.calls == 3
    assert [c.args[0] for c in session.get.call_args_list] == [h.BASE+"/status",h.BASE+"/fixtures/players",h.BASE+"/fixtures/players"]
    assert now[0] >= 0.4
    assert all(c.kwargs["headers"] == {"x-apisports-key":"fake-key"} for c in session.get.call_args_list)
    assert all(not c.kwargs["allow_redirects"] for c in session.get.call_args_list)


@pytest.mark.parametrize("response,reason", [
    (_quota_status(headers={}), "missing_or_invalid_quota_headers"),
    (_quota_status(headers=_quota_headers(daily=75000,left=80000)), "missing_or_invalid_quota_headers"),
    (_quota_status(active=False), "subscription_inactive_or_unknown"),
    (_quota_status(limit=75001), "inconsistent_status_quota"),
    (_quota_status(headers=_quota_headers(left=10800),current=64200), "daily_reserve"),
    (_quota_status(headers=_quota_headers(minute_left=20)), "minute_reserve"),
    (Mock(status_code=429,ok=False), "provider_http_429"),
])
def test_history_quota_preflight_fail_closed(response, reason):
    import netrattler_apif_history as h
    imp, _ = _quota_importer()
    session=Mock();session.get.return_value=response
    with patch.object(h.requests,"Session",return_value=session):
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls == session.get.call_count == 1


@pytest.mark.parametrize("headers,reason",[
    ({}, "missing_or_invalid_quota_headers"),
    (_quota_headers(left=70000), "quota_changed_reset_or_stale"),
    (_quota_headers(left=74999), "quota_changed_reset_or_stale"),
])
def test_history_quota_new_response_requires_fresh_observed_remaining(headers, reason):
    import netrattler_apif_history as h
    imp,_ = _quota_importer()
    response=_empty_envelope("/fixtures/players");response.headers=headers
    session=Mock();session.get.side_effect=[_quota_status(),response]
    with patch.object(h.requests,"Session",return_value=session):
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls == session.get.call_count == 2


def test_history_quota_stale_snapshot_and_local_cap_do_not_probe_again():
    import netrattler_apif_history as h
    imp,now = _quota_importer()
    response=_empty_envelope("/fixtures/players");response.headers=_quota_headers(left=69999)
    session=Mock();session.get.side_effect=[_quota_status(),response]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]+=301
        with pytest.raises(h.HistoryQuotaPaused,match="quota_snapshot_stale"):
            imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls == session.get.call_count == 2
    imp,_ = _quota_importer(cap=1)
    session=Mock();session.get.return_value=_quota_status()
    with patch.object(h.requests,"Session",return_value=session):
        with pytest.raises(h.HistoryQuotaPaused,match="local_request_cap"):
            imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls == session.get.call_count == 1


def test_history_quota_transport_failure_never_retries_or_rotates():
    import netrattler_apif_history as h
    imp,_ = _quota_importer()
    session=Mock();session.get.side_effect=[_quota_status(),h.requests.exceptions.Timeout()]
    with patch.object(h.requests,"Session",return_value=session):
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match="provider_transport_error"):
                imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls == session.get.call_count == 2


def test_actual_history_targets_distinct_team_leagues_without_duplicate_season_requests():
    from netrattler_apif_history import PRIORITY
    today=datetime.now(timezone.utc)
    first=_extension_fixture(9501,today,10,20,"NS")
    second=_extension_fixture(9502,today,10,30,"NS")
    other_league=next(lid for lid in PRIORITY if lid!=39)
    second["league"]["id"]=other_league
    repeated=_extension_fixture(9503,today,10,40,"NS")
    repeated["league"]["season"]=2027

    def cycle(team_cap):
        imp=Importer.__new__(Importer);imp.calls=0;imp.max_calls=20;imp.initial_mb=100
        imp.capacity=Mock(return_value=100);imp.save=Mock()
        calls=[]
        def api(path,params):
            calls.append((path,dict(params)))
            imp.calls+=1
            if "team" not in params:
                return [first,second,repeated] if params["date"]==today.date().isoformat() else []
            return []
        imp.api=api
        imp.rest=Mock(return_value=[])
        with patch.dict(os.environ,{"APIF_HISTORY_MAX_TEAMS":str(team_cap),
                                     "APIF_HISTORY_PLAYER_EXTENSION":"0",
                                     "APIF_CAPTURE_COMPACT_PROOF":"0"}):
            report=imp.run()
        imp.save.assert_not_called()
        imp.rest.assert_not_called()
        targets=[(p["team"],p["league"]) for path,p in calls if "team" in p]
        assert all(path=="/fixtures" for path,p in calls)
        assert report["api_calls"]==3+len(targets)<=imp.max_calls
        return report,targets

    report,targets=cycle(10)
    expected=([(10,39),(20,39),(10,other_league),(30,other_league),(40,39)]
              if PRIORITY.index(39)<PRIORITY.index(other_league)
              else [(10,other_league),(30,other_league),(10,39),(20,39),(40,39)])
    assert targets==expected
    assert len(targets)==len(set(targets))==report["teams"]==5
    report,capped=cycle(3)
    assert capped==expected[:3] and report["teams"]==3


def test_window_pilot_actual_importer_only_observed_missing_and_positive_yield(tmp_path):
    import netrattler_apif_history as h
    from datetime import timedelta
    now=datetime.now(timezone.utc)
    upcoming=_extension_fixture(9800,now+timedelta(hours=2),10,20,"NS")
    good=_extension_fixture(9801,now-timedelta(days=2),10,20)
    missing=_extension_fixture(9802,now-timedelta(days=4),10,20)
    older=_extension_fixture(9803,now-timedelta(days=7),10,20)
    known=_extension_fixture(9804,now-timedelta(days=6),10,20)
    irrelevant=_extension_fixture(9805,now-timedelta(days=8),30,40)
    def envelope(path,params,rows):
        return {"get":path[1:],"parameters":{k:str(v) for k,v in params.items()},
                "errors":[],"results":len(rows),"paging":{"current":1,"total":1},"response":rows}
    def corner(fx):
        return [{"team":{"id":fx["teams"][side]["id"]},"statistics":[{"type":"Corner Kicks","value":2}]}
                for side in ("home","away")]

    def cycle(enabled, *, yield_ok=True, coverage_ok=True, marker_unknown=False, cache_enabled=True, scheduled_scope=None):
        imp=Importer.__new__(Importer);imp.calls=0;imp.max_calls=200;imp.initial_mb=100
        imp.empty_cache=h.EmptyHistoryCache(str(tmp_path/"pilot-cache") if cache_enabled else "",
                                            "offline-synthetic")
        imp.capacity=Mock(return_value=100)
        calls=[]
        extra_upcoming=[_extension_fixture(9810+i,now+timedelta(hours=2),100+2*i,101+2*i,"NS")
                        for i in range(8)] if scheduled_scope else []
        def api(path,params,*,return_envelope=False):
            calls.append((path,dict(params),return_envelope));imp.calls+=1
            imp._last_api_outcome="provider_response"
            if path=="/fixtures" and not return_envelope:
                return ([good,missing] if params["team"] in (10,20) else []) if "team" in params else (
                    [upcoming,*extra_upcoming] if params["date"]==upcoming["fixture"]["date"][:10] else [])
            if path=="/leagues":
                assert return_envelope
                rows=[{"league":{"id":39},"seasons":[{"year":2026,"coverage":{"fixtures":{
                    "statistics_players":False,"statistics_fixtures":coverage_ok}}}]}]
                return envelope(path,params,rows),200
            if path=="/fixtures" and return_envelope:
                assert params["league"]==39 and params["season"]==2026
                assert (date.fromisoformat(params["to"])-date.fromisoformat(params["from"])).days==6
                return envelope(path,params,[older,known,irrelevant]),200
            assert path=="/fixtures/statistics"
            fid=params["fixture"]
            if return_envelope:
                assert fid==9803
                return envelope(path,params,corner(older)),200
            return corner(good) if fid==9801 and yield_ok else []
        imp.api=api
        def rest(table,params):
            if table=="fplci_player_match":
                return [{"player_id":10}]  # unknown/partial marker must be skipped
            fid=int(params["fixture_id"].split(".")[1])
            return [{"fixture_id":fid}] if fid==9804 else (
                {} if fid==9802 and marker_unknown else [])
        imp.rest=Mock(side_effect=rest)
        imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
        with patch.dict(os.environ,{"APIF_HISTORY_WINDOW_PILOT":"1" if enabled else "0",
                                   "APIF_HISTORY_PLAYER_EXTENSION":"0","APIF_CAPTURE_COMPACT_PROOF":"0",
                                   "APIF_HISTORY_SCHEDULE_SLOT":h.SCHEDULE_TARGET_SLOTS[0] if scheduled_scope=="split" else h.SCHEDULE_TARGET_SLOTS[-1] if scheduled_scope=="full" else "",
                                   "APIF_HISTORY_MAX_TEAMS":"32" if scheduled_scope=="full" else "16"}):
            report=imp.run()
        return report,calls,imp
    report,calls,imp=cycle(True)
    assert report["window_pilot_discovery_calls"]==2
    assert report["window_pilot_planned_details"]==2  # one exact known marker subsequently skipped
    assert report["window_pilot_corner_calls"]==1 and report["window_pilot_player_calls"]==0
    assert report["inserted_corners"]==2
    assert [(p,params.get("fixture")) for p,params,raw in calls if raw and p=="/fixtures/statistics"]==[
        ("/fixtures/statistics",9803)]
    assert len([c for c in calls if c[2]])==3
    for changes in ({"enabled":False},{"enabled":True,"yield_ok":False},
                    {"enabled":True,"marker_unknown":True},{"enabled":True,"cache_enabled":False}):
        report,calls,_=cycle(**changes)
        assert not any(c[2] for c in calls)
    report,calls,_=cycle(True,coverage_ok=False)
    assert [(p,raw) for p,_,raw in calls if raw]==[("/leagues",True)]
    assert report["window_pilot_planned_details"]==0


    # New older windows can contain unseen cross-cohort opponent fixtures.
    # Do not discover them after a partial sweep, even with positive yield/gaps.
    report,calls,_=cycle(True,scheduled_scope="split")
    assert report["window_pilot_scope_deferred"] is True
    assert report["window_pilot_enabled"] is False
    assert report["window_pilot_discovery_calls"]==0 and not any(c[2] for c in calls)
    assert report["inserted_corners"]==1  # normal selected team history unchanged
    report,calls,_=cycle(True,scheduled_scope="full")
    assert report["window_pilot_scope_deferred"] is False
    assert report["window_pilot_enabled"] is True
    assert report["window_pilot_discovery_calls"]==2 and report["window_pilot_corner_calls"]==1
    assert report["inserted_corners"]==2

def test_window_detail_envelope_cannot_accept_wrong_fixture():
    import netrattler_apif_history as h
    imp=Importer.__new__(Importer)
    imp._last_api_outcome="explicit_empty"
    imp.api=Mock(return_value=({"get":"fixtures/players","parameters":{"fixture":"999"},
                        "errors":[],"results":0,"paging":{"current":1,"total":1},"response":[]},200))
    assert imp.window_detail_payload("/fixtures/players",{"fixture":{"id":10},"teams":{"home":{"id":1},"away":{"id":2}}})==[]
    assert imp._last_api_outcome=="provider_response"
    imp.api.assert_called_once_with("/fixtures/players",{"fixture":10},return_envelope=True)


def test_window_pilot_player_import_and_existing_row_cap(tmp_path):
    import netrattler_apif_history as h
    from datetime import timedelta
    now=datetime.now(timezone.utc)
    upcoming=_extension_fixture(9900,now+timedelta(hours=2),10,20,"NS")
    good=_extension_fixture(9901,now-timedelta(days=2),10,20)
    missing=_extension_fixture(9902,now-timedelta(days=4),10,20)
    older=_extension_fixture(9903,now-timedelta(days=7),10,20)
    def env(path,params,rows):
        return {"get":path[1:],"parameters":{k:str(v) for k,v in params.items()},
                "errors":[],"results":len(rows),"paging":{"current":1,"total":1},"response":rows}
    squad=[{"team":{"id":tid},"players":[{"player":{"id":tid*100+i,"name":f"Player {chr(65+i)}{chr(65+tid//10)}"},
            "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for i in range(11)]}
            for tid in (10,20)]
    def cycle(cap, unknown=False):
        imp=Importer.__new__(Importer);imp.calls=0;imp.max_calls=200;imp.initial_mb=100
        imp.empty_cache=h.EmptyHistoryCache(str(tmp_path/"player-cache"),"offline-synthetic")
        imp.capacity=Mock(return_value=100);calls=[]
        def api(path,params,*,return_envelope=False):
            calls.append((path,dict(params),return_envelope));imp.calls+=1
            imp._last_api_outcome="provider_response"
            if path=="/fixtures" and not return_envelope:
                return [good,missing] if "team" in params else (
                    [upcoming] if params["date"]==upcoming["fixture"]["date"][:10] else [])
            if path=="/leagues":
                return env(path,params,[{"league":{"id":39},"seasons":[{"year":2026,"coverage":{"fixtures":{
                    "statistics_players":True,"statistics_fixtures":False}}}]}]),200
            if path=="/fixtures" and return_envelope:
                return env(path,params,[older]),200
            assert path=="/fixtures/players"
            if return_envelope:
                assert params["fixture"]==9903
                rows=squad
                if unknown:
                    from copy import deepcopy
                    rows=deepcopy(squad)
                    for block in rows:
                        for player in block["players"]:
                            player["statistics"][0]["shots"]={"total":None}
                return env(path,params,rows),200
            return squad if params["fixture"]==9901 else []
        imp.api=api
        imp.rest=Mock(side_effect=lambda table,params:[{"fixture_id":1}] if table=="netrattler_api_corner_history" else [])
        imp.save=Mock(side_effect=lambda table,rows,conflict:len(rows))
        with patch.dict(os.environ,{"APIF_HISTORY_WINDOW_PILOT":"1","APIF_HISTORY_PLAYER_EXTENSION":"0",
                                   "APIF_CAPTURE_COMPACT_PROOF":"0","APIF_HISTORY_MAX_PLAYER_ROWS":str(cap)}):
            report=imp.run()
        return report,calls,imp
    report,calls,imp=cycle(44)
    assert report["window_pilot_player_calls"]==1 and report["inserted_players"]==44
    assert report["window_pilot_corner_calls"]==0 and report["window_pilot_discovery_calls"]==2
    saved=[call.args[1] for call in imp.save.call_args_list if call.args[0]=="fplci_player_match"]
    assert {row["match_id"] for row in saved[1]}=={"apif:9903"}
    assert all(row["shots"]==0 for row in saved[1])
    report,calls,_=cycle(22)
    assert report["inserted_players"]==22 and not any(raw for _,_,raw in calls)
    report,calls,_=cycle(44,unknown=True)
    assert report["inserted_players"]==22
    assert report["rejected_squad_reason_counts"]["window_pilot_no_bilateral_measurement"]==1


def test_window_pilot_workflow_only_existing_main_schedule_and_cache():
    from pathlib import Path
    source=(Path(__file__).with_name(".github")/"workflows"/"netrattler_apif_history.yml").read_text()
    expected="APIF_HISTORY_WINDOW_PILOT: ${{ github.event_name == 'schedule' && github.ref == 'refs/heads/main' && steps.empty-cache-quota.outputs.allowed == 'true' && steps.empty-cache-restore.outcome == 'success' && '1' || '0' }}"
    assert expected in source


def test_window_envelopes_use_actual_quota_guard_without_extra_requests():
    import netrattler_apif_history as h
    imp,_=_quota_importer()
    body={"get":"leagues","parameters":{"season":"2026"},"errors":[],"results":0,
          "paging":{"current":1,"total":1},"response":[]}
    reply=Mock(status_code=200,ok=True,headers=_quota_headers(left=69999),json=lambda:body)
    session=Mock();session.get.side_effect=[_quota_status(),reply]
    with patch.object(h.requests,"Session",return_value=session):
        assert imp.api("/leagues",{"season":2026},return_envelope=True)==(body,200)
        with pytest.raises(ValueError,match="Unsupported"):
            imp.api("/leagues",{"season":2026})
    assert imp.calls==session.get.call_count==2
    assert [call.args[0] for call in session.get.call_args_list]==[h.BASE+"/status",h.BASE+"/leagues"]


def test_window_pilot_combined_discovery_detail_budget(tmp_path):
    import netrattler_apif_history as h
    from datetime import timedelta
    now=datetime.now(timezone.utc)
    upcoming=_extension_fixture(9950,now+timedelta(hours=1),10,20,"NS")
    missing=_extension_fixture(9951,now-timedelta(days=4),10,20)
    older=[_extension_fixture(9960+i,now-timedelta(days=7),10,20) for i in range(50)]
    def envelope(path,params,rows):
        return {"get":path[1:],"parameters":{k:str(v) for k,v in params.items()},
                "errors":[],"results":len(rows),"paging":{"current":1,"total":1},"response":rows},200
    def cycle(remaining):
        imp=Importer.__new__(Importer);imp.calls=100;imp.max_calls=100+remaining
        calls=[]
        def api(path,params,*,return_envelope):
            assert return_envelope
            calls.append(path);imp.calls+=1
            if path=="/leagues": return envelope(path,params,[{"league":{"id":39},"seasons":[
                {"year":2026,"coverage":{"fixtures":{"statistics_players":True,"statistics_fixtures":True}}}]}])
            return envelope(path,params,older)
        imp.api=api
        cache=h.EmptyHistoryCache(str(tmp_path/"bounded-cache"),"offline-synthetic")
        endpoints=("/fixtures/players","/fixtures/statistics")
        details,_,discovery=h.planned_window_pilot(imp,{(10,39,2026):[missing]},[upcoming],
            {e:{9951} for e in endpoints},{(39,2026,e):1 for e in endpoints},{9951},cache,now)
        assert discovery==len(calls)
        assert discovery+len(details)<=min(remaining,48)
        return details,discovery
    assert len(cycle(100)[0])==40
    assert len(cycle(3)[0])==1
    assert cycle(2)==((),0)


def _refresh_reply(left, minute_left=400):
    return _quota_status(headers=_quota_headers(left=left,minute_left=minute_left),
                         current=75000-left)


def _refresh_data(left, minute_left=400):
    response=_empty_envelope("/fixtures/players")
    response.headers=_quota_headers(left=left,minute_left=minute_left)
    return response


def test_history_stale_refresh_replays_observed_quota_and_126_attempts():
    import netrattler_apif_history as h
    imp,now=_quota_importer(cap=200)
    # Natural run #378 had one status +125 data attempts and an extra
    # concurrent consumption: 70975 -> 70849, minute 449 -> 324.
    replies=[_refresh_reply(70975,449)]
    replies.extend(_refresh_data(70975-i-(i==125),449-i) for i in range(1,126))
    replies.extend([_refresh_reply(70849,449),_refresh_data(70848,448)])
    session=Mock();session.get.side_effect=replies
    with patch.object(h.requests,"Session",return_value=session):
        for i in range(125):
            imp.api("/fixtures/players",{"fixture":i+1})
        assert imp.calls==126 and imp.quota_guard.snapshot[1:4]==(70849,450,324)
        now[0]+=61
        imp.api("/fixtures/players",{"fixture":126})
    assert imp.calls==session.get.call_count==128
    assert imp.quota_guard.refresh_attempts==1
    assert imp.quota_guard.snapshot[1]==70848
    assert [call.args[0] for call in session.get.call_args_list[-2:]]==[h.BASE+"/status",h.BASE+"/fixtures/players"]
    assert all(call.kwargs["headers"]=={"x-apisports-key":"fake-key"} for call in session.get.call_args_list)


@pytest.mark.parametrize("reply, reason",[
    (_quota_status(headers=_quota_headers(left=69999),current=5002), "inconsistent_refresh_quota"),
    (_quota_status(headers=_quota_headers(left=70000),current=5001), "inconsistent_refresh_quota"),
    (_refresh_reply(70000), "quota_changed_reset_or_stale"),
    (_quota_status(active=False), "subscription_inactive_or_unknown"),
    (_quota_status(headers={}), "missing_or_invalid_quota_headers"),
    (_refresh_reply(69999,20), "minute_reserve"),
    (Mock(status_code=429,ok=False), "provider_http_429"),
])
def test_history_stale_refresh_denial_or_inconsistent_quota_sticks(reply,reason):
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    session=Mock();session.get.side_effect=[_quota_status(),_refresh_data(69999),reply]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]+=61
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==3
    assert imp.quota_guard.refresh_attempts==1
    assert session.get.call_args.args[0]==h.BASE+"/status"


@pytest.mark.parametrize("left,minute_left,age,cap,pilot_cap,reason",[
    (69999,400,301,20,None,"quota_snapshot_stale"),
    (11000,400,61,20,None,"daily_reserve"),
    (69999,30,61,20,None,"minute_reserve"),
    (69999,400,61,3,None,"local_request_cap"),
    (69999,400,61,20,3,"local_request_cap"),
])
def test_history_stale_refresh_prior_reserve_and_caps(left,minute_left,age,cap,pilot_cap,reason):
    import netrattler_apif_history as h
    imp,now=_quota_importer(cap=cap)
    # Preflight had adequate reserve; actual data may reveal a sudden drop
    # from another concurrent worker. No blind probe after such a drop.
    session=Mock();session.get.side_effect=[_quota_status(),_refresh_data(left,minute_left)]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        if pilot_cap is not None:
            imp._window_pilot_call_ceiling=pilot_cap
        now[0]+=age
        with pytest.raises(h.HistoryQuotaPaused,match=reason):
            imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==2
    assert imp.quota_guard.refresh_attempts==0


def test_history_stale_refresh_cap_and_no_repeated_status_observation():
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    imp.quota_guard.observe(_quota_status(),0,status=True)
    now[0]=61
    with patch.object(h.requests,"Session") as factory:
        with pytest.raises(h.HistoryQuotaPaused,match="quota_refresh_without_intervening_data"):
            imp.api("/fixtures/players",{"fixture":1})
        factory.assert_not_called()
    imp,now=_quota_importer()
    imp.quota_guard.observe(_quota_status(),0,status=True)
    imp.quota_guard.observe(_refresh_data(69999),0.2)
    imp.quota_guard.refresh_attempts=imp.quota_guard.MAX_STATUS_REFRESHES
    now[0]=62
    with patch.object(h.requests,"Session") as factory:
        with pytest.raises(h.HistoryQuotaPaused,match="quota_refresh_cap"):
            imp.api("/fixtures/players",{"fixture":1})
        factory.assert_not_called()


def test_history_stale_refresh_never_waives_strict_data_monotonicity():
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    session=Mock();session.get.side_effect=[_quota_status(),_refresh_data(69999),
        _refresh_reply(69999),_refresh_data(69999)]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]+=61
        with pytest.raises(h.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
            imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==4


@pytest.mark.parametrize("cap,expected_details",[(7,0),(8,2)])
def test_history_stale_at_pair_start_reserves_refresh_slot(cap,expected_details):
    import netrattler_apif_history as h
    from datetime import timedelta
    imp,clock=_quota_importer(cap=cap)
    # Start with a valid real guard observation; mock only normal fixture
    # discovery, then exercise actual guarded transport for both detail calls.
    imp.quota_guard.observe(_quota_status(),0,status=True)
    imp.quota_guard.observe(_refresh_data(69999),0.2)
    clock[0]=0.2
    now=datetime.now(timezone.utc)
    upcoming=_extension_fixture(9970,now,10,20,"NS")
    prior=_extension_fixture(9971,now-timedelta(days=2),10,20)
    imp.initial_mb=100
    def api(path,params,**kwargs):
        if path=="/fixtures":
            imp.calls+=1
            if params.get("team")==20:
                clock[0]+=61
            return [prior] if "team" in params else (
                [upcoming] if params["date"]==upcoming["fixture"]["date"][:10] else [])
        return Importer.api(imp,path,params,**kwargs)
    imp.api=api
    imp.rest=Mock(return_value=[])
    imp.save=Mock(side_effect=AssertionError("empty fixture must not write"))
    session=Mock()
    player=_empty_envelope("/fixtures/players",fid=9971);player.headers=_quota_headers(left=69998)
    corner=_empty_envelope("/fixtures/statistics",fid=9971);corner.headers=_quota_headers(left=69997)
    session.get.side_effect=[_refresh_reply(69999),player,corner]
    with patch.object(h.requests,"Session",return_value=session),patch.dict(os.environ,{
            "APIF_HISTORY_PLAYER_EXTENSION":"0","APIF_HISTORY_WINDOW_PILOT":"0",
            "APIF_CAPTURE_COMPACT_PROOF":"0"}):
        imp.capacity=Mock(return_value=100)
        report=imp.run()
    assert report["player_calls"]+report["corner_calls"]==expected_details
    assert (session.get.call_count,imp.calls)==((0,5) if cap==7 else (3,8))
    if cap==8:
        assert [c.args[0] for c in session.get.call_args_list]==[
            h.BASE+"/status",h.BASE+"/fixtures/players",h.BASE+"/fixtures/statistics"]
    else:
        imp.rest.assert_not_called()
    imp.save.assert_not_called()


@pytest.mark.parametrize("headers,kind",[
    (_quota_headers(left=70000), "remaining_equal"),
    (_quota_headers(left=70001), "remaining_increased"),
    (_quota_headers(daily=75001,left=69999), "daily_limit_changed"),
    (_quota_headers(minute=451,left=69999), "minute_limit_changed"),
    (_quota_headers(daily=75001,minute=451,left=69999), "daily_and_minute_limit_changed"),
])
def test_history_quota_distinguishes_change_without_extra_calls(headers,kind,capsys):
    import netrattler_apif_history as h
    imp,_ = _quota_importer()
    response = _empty_envelope("/fixtures/players"); response.headers = headers
    session=Mock(); session.get.side_effect=[_quota_status(),response]
    with patch.object(h.requests,"Session",return_value=session):
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
                imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls == session.get.call_count == 2
    assert imp._last_api_outcome is None and imp.quota_guard.snapshot[1] == 70000
    assert capsys.readouterr().out.count(f"APIF quota anomaly: response=data kind={kind}") == 1


def test_history_status_increase_still_stops_with_one_distinct_diagnostic(capsys):
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    session=Mock(); session.get.side_effect=[_quota_status(),_refresh_data(69999),_refresh_reply(70000)]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]+=61
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
                imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==3
    assert session.get.call_args.args[0]==h.BASE+"/status"
    assert capsys.readouterr().out.count("APIF quota anomaly: response=status kind=remaining_increased")==1

def test_history_status_counter_context_replays_35_accepted_data_responses(capsys):
    import netrattler_apif_history as h
    imp, now = _quota_importer(cap=100)
    # Synthetic monotone data headers until a status reports +1. A status
    # may be free, but no normalization of contradictory counters is allowed.
    replies = [_refresh_reply(70000, 449)]
    replies.extend(_refresh_data(70000-i-1, 449-i) for i in range(1, 36))
    replies.append(_refresh_reply(69965, 449))
    session = Mock()
    session.get.side_effect = replies
    with patch.object(h.requests, "Session", return_value=session), patch("builtins.print", wraps=print) as printed:
        for fixture in range(1, 36):
            assert imp.api("/fixtures/players", {"fixture":fixture}) == []
        prior = imp.quota_guard.snapshot
        assert prior[1:4] == (69964, 450, 414)
        now[0] += 61.0
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused, match="quota_changed_reset_or_stale"):
                imp.api("/fixtures/players", {"fixture":36})
        diagnostic = [c for c in printed.call_args_list if c.args and
                      str(c.args[0]).startswith("APIF quota ")]
        assert diagnostic and all(c.kwargs.get("flush") is True for c in diagnostic)
    assert imp.calls == session.get.call_count == 37
    assert imp.quota_guard.snapshot == prior
    assert imp.quota_guard.refresh_attempts == 1
    assert imp._last_api_outcome is None and not imp.quota_guard.last_was_status
    assert session.get.call_args.args[0] == h.BASE+"/status"
    out = capsys.readouterr().out
    expected = ("APIF quota context: response=status header_daily_remaining=69965 "
                "body_daily_remaining=69965 previous_daily_remaining=69964 "
                "previous_minute_remaining=414 observed_minute_remaining=449 "
                "elapsed_since_previous_request_start_s=61.000 last_status_remaining=70000 "
                "accepted_data_quota_responses_since_status=35")
    assert out.count(expected) == 1
    assert out.count("APIF quota anomaly: response=status kind=remaining_increased") == 1
    assert "fake-key" not in out and "never-log@example.invalid" not in out


@pytest.mark.parametrize("header_left,body_left,kind", [
    (69999, 69998, "refresh_header_above_body"),
    (69998, 69999, "refresh_header_below_body"),
])
def test_history_status_refresh_mismatch_logs_both_counters_without_relaxing_guard(
        header_left, body_left, kind, capsys):
    import netrattler_apif_history as h
    imp, now = _quota_importer()
    bad = _quota_status(headers=_quota_headers(left=header_left, minute_left=449),
                        current=75000-body_left)
    session = Mock()
    session.get.side_effect = [_quota_status(), _refresh_data(69999, 399), bad]
    with patch.object(h.requests, "Session", return_value=session):
        imp.api("/fixtures/players", {"fixture":1})
        prior = imp.quota_guard.snapshot
        now[0] += 61.0
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused, match="inconsistent_refresh_quota"):
                imp.api("/fixtures/players", {"fixture":2})
    assert imp.calls == session.get.call_count == 3
    assert imp.quota_guard.snapshot == prior
    assert imp.quota_guard.refresh_attempts == 1
    assert not imp.quota_guard.pause_after_status_increase
    out = capsys.readouterr().out
    assert out.count(f"APIF quota anomaly: response=status kind={kind}") == 1
    expected = (f"APIF quota context: response=status header_daily_remaining={header_left} "
                f"body_daily_remaining={body_left} previous_daily_remaining=69999 "
                "previous_minute_remaining=399 observed_minute_remaining=449 "
                "elapsed_since_previous_request_start_s=61.000 last_status_remaining=70000 "
                "accepted_data_quota_responses_since_status=1")
    assert out.count(expected) == 1
    assert "fake-key" not in out and "never-log@example.invalid" not in out


def test_history_data_counter_context_does_not_parse_anomalous_payload(capsys):
    import netrattler_apif_history as h
    imp, _ = _quota_importer()
    anomaly = _refresh_data(69999, 398)
    anomaly.json = Mock(side_effect=AssertionError("anomalous data parsed"))
    session = Mock()
    session.get.side_effect = [_quota_status(), _refresh_data(69999, 399), anomaly]
    with patch.object(h.requests, "Session", return_value=session):
        imp.api("/fixtures/players", {"fixture":1})
        prior = imp.quota_guard.snapshot
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused, match="quota_changed_reset_or_stale"):
                imp.api("/fixtures/players", {"fixture":2})
    assert imp.calls == session.get.call_count == 3
    assert imp.quota_guard.snapshot == prior
    assert imp._last_api_outcome is None and imp.quota_guard.refresh_attempts == 0
    anomaly.json.assert_not_called()
    out = capsys.readouterr().out
    expected = ("APIF quota context: response=data header_daily_remaining=69999 "
                "body_daily_remaining=n/a previous_daily_remaining=69999 "
                "previous_minute_remaining=399 observed_minute_remaining=398 "
                "elapsed_since_previous_request_start_s=0.200 last_status_remaining=70000 "
                "accepted_data_quota_responses_since_status=1")
    assert out.count(expected) == 1


@pytest.mark.parametrize("header_left,body_left,kind",[
    (70001,70000,"initial_header_above_body"),
    (70000,70001,"initial_header_below_body"),
])
def test_history_initial_status_mismatch_and_equal_data_fail_closed(header_left,body_left,kind,capsys):
    import netrattler_apif_history as h
    imp,_=_quota_importer()
    initial=_quota_status(headers=_quota_headers(left=header_left),current=75000-body_left)
    response=_empty_envelope("/fixtures/players")
    response.headers=_quota_headers(left=min(header_left,body_left))
    session=Mock(); session.get.side_effect=[initial,response]
    with patch.object(h.requests,"Session",return_value=session):
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
                imp.api("/fixtures/players",{"fixture":1})
    assert imp.calls==session.get.call_count==2
    assert imp._last_api_outcome is None and imp.quota_guard.snapshot[1]==min(header_left,body_left)
    output=capsys.readouterr().out
    assert output.count(f"APIF quota anomaly: response=status kind={kind}")==1
    assert output.count("APIF quota anomaly: response=data kind=remaining_equal")==1
    assert "never-log@example.invalid" not in output


def test_prior_signed_empty_survives_only_later_verified_nonmonotonic_counter():
    """Real importer and quota guard; no HTTP, database or filesystem writes."""
    import io
    from contextlib import redirect_stdout
    from datetime import timedelta
    import netrattler_apif_history as h
    now = datetime.now(timezone.utc)
    upcoming = _extension_fixture(9970, now, 10, 20, "NS")
    prior = _extension_fixture(9971, now-timedelta(days=2), 10, 20)

    def cycle(mode, cache):
        imp, clock = _quota_importer(cap=100)
        imp.empty_cache = cache
        imp.capacity = Mock(return_value=100)
        imp.rest = Mock(return_value=[])
        imp.save = Mock(side_effect=AssertionError("empty fixture must not write"))
        def api(path, params, **kwargs):
            if path == "/fixtures":
                imp.calls += 1
                return [prior] if "team" in params else (
                    [upcoming] if params["date"] == upcoming["fixture"]["date"][:10] else [])
            value = Importer.api(imp, path, params, **kwargs)
            if path == "/fixtures/players" and mode != "resume" and not mode.startswith("data_"):
                clock[0] += 61
            return value
        imp.api = api
        player = _empty_envelope("/fixtures/players", fid=9971)
        player.headers = _quota_headers(left=69999)
        corner = _empty_envelope("/fixtures/statistics", fid=9971)
        corner.headers = _quota_headers(left=69999)
        if mode in {"malformed_empty", "data_malformed_prior"}:
            player = _empty_envelope("/fixtures/players", fid=9971, paging={"current":1,"total":2})
            player.headers = _quota_headers(left=69999)
        elif mode == "other_pause":
            # Valid earlier empty; then invalid status envelope (not permitted to persist).
            bad = _refresh_reply(69999)
            bad.json = lambda: {"get":"status","errors":{"token":"invalid"}}
        data_mode = mode.startswith("data_")
        if data_mode:
            # The anomalous data response has plausible body, but quota guard
            # must never parse it, admit cache proof, or advance its snapshot.
            if mode == "data_bad_headers":
                corner.headers = {}
            elif mode == "data_changed_limits":
                corner.headers = _quota_headers(daily=75001,left=70000)
            else:
                corner.headers = _quota_headers(left=69999 if mode == "data_equal" else 70000)
            corner.json = Mock(side_effect=AssertionError("anomalous response body parsed"))
        session = Mock()
        session.get.side_effect = ([_quota_status(), corner] if mode == "resume" else
                                   [_quota_status(), player, corner if data_mode else
                                    (bad if mode == "other_pause" else _refresh_reply(70000))])
        out = io.BytesIO()
        tmp = Mock(); tmp.__enter__ = Mock(return_value=tmp); tmp.__exit__ = Mock(return_value=False)
        tmp.name = "temporary"; tmp.write = out.write
        with patch.object(h.requests, "Session", return_value=session), patch.dict(os.environ, {
                "APIF_HISTORY_PLAYER_EXTENSION":"0","APIF_HISTORY_WINDOW_PILOT":"0",
                "APIF_CAPTURE_COMPACT_PROOF":"0","APIF_HISTORY_MAX_TEAMS":"2"}), \
             patch.object(h.tempfile, "NamedTemporaryFile", return_value=tmp), \
             patch.object(h.os,"replace") as replace, patch.object(h.os.path,"islink",return_value=False):
            if mode == "resume":
                report = imp.run()
                assert report["explicitly_empty_deferred"] == {"players":1,"corners":0}
                assert report["player_calls"] == 0 and report["corner_calls"] == 1
                assert session.get.call_count == 2
                assert session.get.call_args.args[0] == h.BASE + "/fixtures/statistics"
            else:
                log_out = io.StringIO()
                with redirect_stdout(log_out), pytest.raises(h.HistoryQuotaPaused):
                    imp.run()
                if mode in {"valid", "data_increase", "data_equal"}:
                    expected = 69999 if mode == "data_equal" else 70000
                    assert f"previous_daily_remaining=69999 observed_daily_remaining={expected}" in log_out.getvalue()
                assert session.get.call_count == 3
                assert session.get.call_args.args[0] == h.BASE + ("/fixtures/statistics" if data_mode else "/status")
                assert imp.quota_guard.stopped
                assert imp.quota_guard.snapshot[1] == 69999
                if data_mode:
                    corner.json.assert_not_called()
                    assert imp._last_api_outcome is None
                if mode in {"valid", "data_increase", "data_equal"}:
                    replace.assert_called_once()
                else:
                    replace.assert_not_called()
                # A sticky guard remains stopped; persistence did not allow
                # any additional transport, nor advance the quota snapshot.
                with pytest.raises(h.HistoryQuotaPaused):
                    imp.api("/fixtures/statistics",{"fixture":9971})
                assert session.get.call_count == 3
            imp.save.assert_not_called()
        return out.getvalue()

    def new_cache():
        with patch.object(h.os.path,"isfile",return_value=False):
            return h.EmptyHistoryCache("cache.json","fake-key",clock=lambda:100.)
    data = cycle("valid", new_cache())
    assert 0 < len(data) <= h.EMPTY_HISTORY_MAX_BYTES
    restored = _load_cache(data, lambda:100., key="fake-key")
    assert restored.hit("/fixtures/players",prior)
    assert not restored.hit("/fixtures/statistics",prior)
    assert not restored.changed
    cycle("resume",restored)
    assert cycle("malformed_empty",new_cache()) == b""
    assert cycle("other_pause",new_cache()) == b""
    for mode in ("data_increase", "data_equal"):
        data = cycle(mode,new_cache())
        assert 0 < len(data) <= h.EMPTY_HISTORY_MAX_BYTES
        restored = _load_cache(data, lambda:100., key="fake-key")
        assert restored.hit("/fixtures/players",prior)
        assert not restored.hit("/fixtures/statistics",prior)
        assert not restored.changed
        cycle("resume",restored)
    for mode in ("data_bad_headers","data_changed_limits","data_malformed_prior"):
        assert cycle(mode,new_cache()) == b""
    assert cycle("data_unchanged",h.EmptyHistoryCache("","fake-key",clock=lambda:100.)) == b""


def test_scheduled_smaller_team_cap_keeps_complete_conflict_inventory_before_write():
    import netrattler_apif_history as h
    from pathlib import Path
    from datetime import timedelta
    from copy import deepcopy
    workflow=(Path(__file__).with_name(".github")/"workflows"/"netrattler_apif_history.yml").read_text()
    assert "APIF_HISTORY_MAX_TEAMS: ${{ github.event_name == 'schedule' && (github.event.schedule == '43 21 * * *' && '32' || '16') || '200' }}" in workflow
    assert "APIF_HISTORY_MAX_CALLS: '5000'" in workflow
    assert "APIF_HISTORY_MAX_PLAYER_ROWS: '40000'" in workflow

    now=datetime.now(timezone.utc)
    upcoming=[_extension_fixture(10000+i,now,100+2*i,101+2*i,"NS") for i in range(60)]
    past=now-timedelta(days=2)
    history={tid:_extension_fixture(20000+tid,past,tid,1000+tid) for tid in range(100,220)}
    conflict=_extension_fixture(9999,past,100,101)
    other=deepcopy(conflict); other["goals"]["home"]=2
    def cycle(team_cap,stop_after=None):
        imp=Importer.__new__(Importer);imp.calls=0;imp.max_calls=5000;imp.initial_mb=100
        imp.capacity=Mock(return_value=100);imp.rest=Mock(return_value=[])
        calls=[]; writes=[]
        def save(table,rows,conflict_key):
            writes.append((table,deepcopy(rows),conflict_key))
            return len(rows)
        imp.save=Mock(side_effect=save)
        def api(path,params,**kwargs):
            calls.append((path,dict(params)));imp.calls+=1
            if stop_after is not None and imp.calls>stop_after:
                raise h.HistoryQuotaPaused("synthetic_quota_guard")
            if "date" in params:
                return upcoming if params["date"]==now.date().isoformat() else []
            if "team" in params:
                tid=params["team"]
                return [history[tid]]+([conflict] if tid==100 else [other] if tid==101 else [])
            fid=params["fixture"]
            assert fid!=9999
            # Discovery for the chosen cap must be complete before *any* details.
            assert len([p for name,p in calls if "team" in p])==team_cap
            fx=history[fid-20000]
            ids=[fx["teams"][s]["id"] for s in ("home","away")]
            if path=="/fixtures/players":
                return [{"team":{"id":tid},"players":[{"player":{"id":tid*100+i,"name":f"Player {tid} {i}"},
                         "statistics":[{"games":{"minutes":90},"shots":{"total":0}}]} for i in range(1,12)]}
                        for tid in ids]
            assert path=="/fixtures/statistics"
            return [{"team":{"id":tid},"statistics":[{"type":"Corner Kicks","value":2}]} for tid in ids]
        imp.api=api
        with patch.dict(os.environ,{"APIF_HISTORY_MAX_TEAMS":str(team_cap),"APIF_HISTORY_MAX_PLAYER_ROWS":"40000",
                                     "APIF_HISTORY_PLAYER_EXTENSION":"0","APIF_HISTORY_WINDOW_PILOT":"0",
                                     "APIF_CAPTURE_COMPACT_PROOF":"0"}):
            try:
                report=imp.run()
            except h.HistoryQuotaPaused as exc:
                assert str(exc)=="synthetic_quota_guard"
                report=None
        targets=[p["team"] for _,p in calls if "team" in p]
        player_ids={r["match_id"] for table,rows,_ in writes if table=="fplci_player_match" for r in rows}
        corner_ids={r["fixture_id"] for table,rows,_ in writes if table=="netrattler_api_corner_history" for r in rows}
        return report,targets,player_ids,corner_ids,calls

    report,targets,players,corners,calls=cycle(32)
    assert report["teams"]==32 and report["available_player_fixtures"]==32
    assert targets==list(range(100,132))
    assert len(players)==len(corners)==32 and 9999 not in corners and "apif:9999" not in players
    assert report["api_calls"]==3+32+2*32
    # 87 completed calls, then synthetic guard stops on next attempt.
    report,targets,players,corners,_=cycle(32,87)
    assert report is None and len(targets)==32 and len(players)==len(corners)==26
    report,targets,players,corners,calls=cycle(200,87)
    assert report is None and len(targets)==85 and not players and not corners
    assert not any("fixture" in p for _,p in calls)


@pytest.mark.parametrize("age, expects_refresh",[
    (52.9, False), (53., True), (59.9, True), (60., True), (60.01, True),
])
def test_history_elapsed_minute_headroom_waits_for_normal_status_boundary(age,expects_refresh):
    """Replay #402 quota counters, not an assumed actual inter-request age."""
    import netrattler_apif_history as h
    imp,now=_quota_importer(cap=200)
    replies=[_refresh_reply(75000,449)]
    replies.extend(_refresh_data(75000-i-(i==35),449-i) for i in range(1,36))
    if expects_refresh:
        # No minute reset needed: same observed minute remaining is enough.
        replies.append(_refresh_reply(74964,414))
    replies.append(_refresh_data(74963,413))
    session=Mock();session.get.side_effect=replies
    with patch.object(h.requests,"Session",return_value=session):
        for n in range(35):
            imp.api("/fixtures/players",{"fixture":n+1})
        assert imp.calls==36 and imp.quota_guard.snapshot[1:4]==(74964,450,414)
        old_started=imp.quota_guard.snapshot[-1]
        now[0]=old_started+age
        imp.api("/fixtures/players",{"fixture":36})
    assert imp.calls==session.get.call_count==37+int(expects_refresh)
    assert imp.quota_guard.refresh_attempts==int(expects_refresh)
    if expects_refresh:
        assert session.get.call_args_list[-2].args[0]==h.BASE+"/status"
        assert now[0]>old_started+imp.quota_guard.MAX_SNAPSHOT_AGE
    assert session.get.call_args.args[0]==h.BASE+"/fixtures/players"
    assert imp.quota_guard.snapshot[1:4]==(74963,450,413)


@pytest.mark.parametrize("left,minute_left,age,cap,pilot_cap,refreshes,reason",[
    (74964,414,53.,3,None,0,"minute_reserve"),
    (74964,414,53.,20,3,0,"minute_reserve"),
    (74964,31,53.,20,None,0,"minute_reserve"),
    (74964,414,53.,20,None,8,"minute_reserve"),
    (11351,414,53.,20,None,0,"daily_reserve"),
    (10950,32,3.,20,None,0,"minute_reserve"),
    (74964,32,3.,20,None,0,"minute_reserve"),
    (74964,414,-1.,20,None,0,"quota_snapshot_stale"),
])
def test_history_elapsed_headroom_never_waits_when_other_guards_block(
        left,minute_left,age,cap,pilot_cap,refreshes,reason):
    import netrattler_apif_history as h
    imp,now=_quota_importer(cap=cap)
    session=Mock();session.get.side_effect=[_refresh_reply(75000,449),_refresh_data(left,minute_left)]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        if pilot_cap is not None:
            imp._window_pilot_call_ceiling=pilot_cap
        imp.quota_guard.refresh_attempts=refreshes
        now[0]=imp.quota_guard.snapshot[-1]+age
        before=now[0]
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":2})
    assert now[0]==before
    assert imp.calls==session.get.call_count==2
    assert imp.quota_guard.refresh_attempts==refreshes


def test_history_elapsed_headroom_never_waits_after_status_only():
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    imp.quota_guard.observe(_refresh_reply(75000,414),0,status=True)
    now[0]=53.
    with patch.object(h.requests,"Session") as factory:
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match="minute_reserve"):
                imp.api("/fixtures/players",{"fixture":1})
        factory.assert_not_called()
    assert now[0]==53. and imp.calls==0 and imp.quota_guard.refresh_attempts==0


@pytest.mark.parametrize("reply,reason",[
    (Mock(status_code=403,ok=False),"provider_http_403"),
    (_refresh_reply(74965,449),"quota_changed_reset_or_stale"),
    (_quota_status(headers=_quota_headers(left=74964),current=37),"inconsistent_refresh_quota"),
    (_refresh_reply(74964,31),"minute_reserve"),
    (_quota_status(headers={}),"missing_or_invalid_quota_headers"),
])
def test_history_elapsed_headroom_requires_fresh_valid_status_before_any_data(reply,reason):
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    session=Mock();session.get.side_effect=[_refresh_reply(75000,449),_refresh_data(74964,414),reply]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]=imp.quota_guard.snapshot[-1]+53.
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==3
    assert imp.quota_guard.refresh_attempts==1
    assert session.get.call_args.args[0]==h.BASE+"/status"


@pytest.mark.parametrize("jump,reason",[(0.,"minute_reserve"),(300.,"quota_snapshot_stale")])
def test_history_elapsed_headroom_wait_does_not_authorize_if_clock_misses_boundary(jump,reason):
    import netrattler_apif_history as h
    imp,now=_quota_importer()
    session=Mock();session.get.side_effect=[_refresh_reply(75000,449),_refresh_data(74964,414)]
    with patch.object(h.requests,"Session",return_value=session):
        imp.api("/fixtures/players",{"fixture":1})
        now[0]=imp.quota_guard.snapshot[-1]+53.
        imp.quota_guard.sleep=lambda _:now.__setitem__(0,now[0]+jump)
        for _ in range(2):
            with pytest.raises(h.HistoryQuotaPaused,match=reason):
                imp.api("/fixtures/players",{"fixture":2})
    assert imp.calls==session.get.call_count==2 and imp.quota_guard.refresh_attempts==0


def test_scheduled_scope_phases_keep_old_prefix_and_manual_unchanged():
    import netrattler_apif_history as h
    from pathlib import Path
    targets=[(i,39,2026) for i in range(50)]
    scopes=[h.scoped_history_targets(targets,16,slot) for slot in h.SCHEDULE_TARGET_SLOTS[:-1]]
    assert scopes[0][0]==targets[:16] and scopes[1][0]==targets[16:32]
    assert {t for selected,_,_ in scopes for t in selected}==set(targets[:32])
    for selected,omitted,phase in scopes:
        assert len(selected)==16 and len(omitted)==16 and phase in (0,1)
        assert {(t,l) for t,l,_ in selected}.isdisjoint(omitted)
    assert h.scoped_history_targets(targets,32,h.SCHEDULE_TARGET_SLOTS[-1])==(targets[:32],set(),2)
    assert h.scoped_history_targets(targets,200,'')==(targets,set(),None)
    assert h.scoped_history_targets(targets[:7],16,h.SCHEDULE_TARGET_SLOTS[1])==(targets[:7],set(),0)
    for cap,slot in [(16,'invalid'),(32,h.SCHEDULE_TARGET_SLOTS[1]),(16,h.SCHEDULE_TARGET_SLOTS[-1])]:
        with pytest.raises(ValueError):
            h.scoped_history_targets(targets,cap,slot)
    workflow=(Path(__file__).with_name(".github")/"workflows"/"netrattler_apif_history.yml").read_text()
    # Exact seven existing schedule strings; no new execution slot.
    assert {line.split("'")[1] for line in workflow.splitlines() if line.strip().startswith("- cron: ")}==set(h.SCHEDULE_TARGET_SLOTS)
    assert "APIF_HISTORY_SCHEDULE_SLOT: ${{ github.event_name == 'schedule' && github.event.schedule || '' }}" in workflow


@pytest.mark.parametrize('lane',[None,0,1,2])
def test_actual_quota_434_boundary_and_scope_opponent_deferral(lane):
    from datetime import timedelta
    from copy import deepcopy
    import netrattler_apif_history as h
    now=datetime.now(timezone.utc)
    upcoming=[_extension_fixture(10000+i,now,100+2*i,101+2*i,'NS') for i in range(20)]
    past=now-timedelta(days=2)
    history={tid:_extension_fixture(20000+tid,past,tid,1000+tid) for tid in range(100,140)}
    cross=_extension_fixture(9999,past,100,116);other=deepcopy(cross);other['goals']['home']=2
    bad0=_extension_fixture(9998,past,100,101);bad0_other=deepcopy(bad0);bad0_other['goals']['home']=2
    bad1=_extension_fixture(9997,past,116,117);bad1_other=deepcopy(bad1);bad1_other['goals']['home']=2
    extras={100:[cross,bad0],101:[bad0_other],116:[other,bad1],117:[bad1_other]}
    imp,clock=_quota_importer(cap=5000);imp.capacity=Mock(return_value=100);imp.rest=Mock(return_value=[])
    writes=[]
    def save(table,rows,conflict):
        writes.append((table,deepcopy(rows),conflict));return len(rows)
    imp.save=Mock(side_effect=save);traffic=[]
    def transport(url,**kwargs):
        path=url[len(h.BASE):];params=kwargs['params'];traffic.append((path,dict(params)));index=len(traffic)
        if path=='/status':
            assert index==1
            return _quota_status(_quota_headers(left=71746,minute_left=449),current=3254)
        assert index<=37
        left=71745-(index-1) if index<37 else 71745
        minute_left=450-(index-1) if index<37 else 449
        if 'date' in params: rows=upcoming if params['date']==now.date().isoformat() else []
        elif 'team' in params:
            tid=params['team'];rows=[history[tid],*extras.get(tid,[])]
        else:
            fid=params['fixture'];assert fid not in (9999,9998,9997)
            fx=history[fid-20000];ids=[fx['teams'][s]['id'] for s in ('home','away')]
            if path=='/fixtures/players':
                rows=[{'team':{'id':tid},'players':[{'player':{'id':tid*100+i,'name':f'Player {tid} {i}'},'statistics':[{'games':{'minutes':90},'shots':{'total':0}}]} for i in range(1,12)]} for tid in ids]
            else: rows=[{'team':{'id':tid},'statistics':[{'type':'Corner Kicks','value':2}]} for tid in ids]
        return Mock(status_code=200,ok=True,headers=_quota_headers(left=left,minute_left=minute_left),json=lambda:{'get':path[1:],'parameters':{k:str(v) for k,v in params.items()},'results':len(rows),'errors':[],'paging':{'current':1,'total':1},'response':rows})
    session=Mock();session.get.side_effect=transport
    with patch.object(h.requests,'Session',return_value=session),patch.dict(os.environ,{
        'APIF_HISTORY_MAX_TEAMS':'32' if lane in (None,2) else '16',
        'APIF_HISTORY_SCHEDULE_SLOT':'' if lane is None else h.SCHEDULE_TARGET_SLOTS[-1 if lane==2 else lane],
        'APIF_HISTORY_MAX_PLAYER_ROWS':'40000','APIF_HISTORY_PLAYER_EXTENSION':'0',
        'APIF_HISTORY_WINDOW_PILOT':'0','APIF_CAPTURE_COMPACT_PROOF':'0'}):
        with pytest.raises(h.HistoryQuotaPaused,match='quota_changed_reset_or_stale'): imp.run()
    assert len(traffic)==imp.calls==37
    assert imp.quota_guard.stopped=='quota_changed_reset_or_stale' and imp.quota_guard.snapshot[1]==71710
    assert imp.quota_guard.refresh_attempts==0
    detail=[(p,x) for p,x in traffic if 'fixture' in x]
    players={r['match_id'] for table,rows,_ in writes if table=='fplci_player_match' for r in rows}
    corners={r['fixture_id'] for table,rows,_ in writes if table=='netrattler_api_corner_history' for r in rows}
    if lane in (None,2): assert len(detail)==1 and not players and not corners
    else:
        assert [x['team'] for _,x in traffic if 'team' in x]==list(range(100+lane*16,116+lane*16))
        assert len(detail)==17 and len(players)==8 and len(corners)==8
    assert not ({9999,9998,9997} & corners)
    assert not ({'apif:9999','apif:9998','apif:9997'} & players)


def test_paused_write_receipts_exact_partial_ignore_duplicates_and_invalid_reply():
    import netrattler_apif_history as h
    imp,_=_quota_importer()
    imp.capacity=Mock(return_value=100)
    imp._history_write_receipts={t:{"acknowledged_rows":0,"unconfirmed_replies":0}
                                 for t in ("fplci_player_match","player_game_log","netrattler_api_corner_history")}
    rows=[{"match_id":"fixture-1","player_id":1},{"match_id":"fixture-1","player_id":2}]
    replies=[[],[rows[0]],{"unexpected":5},[None],[rows[0],rows[0]],
             [{"match_id":"other","player_id":1}],
             [{"match_id":"fixture-1","player_id":True}],
             [{"match_id":"fixture-1","player_id":"1"}]]
    responses=[Mock(json=Mock(return_value=reply)) for reply in replies]
    with patch.object(h.requests,"post",side_effect=responses) as post:
        assert [imp.save("fplci_player_match",rows,"match_id,player_id")
                for _ in replies]==[0,1,1,1,2,1,1,1]
        assert post.call_count==len(replies)
        assert imp.capacity.call_count==len(replies)
        assert all(r.json.call_count==1 for r in responses)
    assert imp._history_write_receipts["fplci_player_match"]=={
        "acknowledged_rows":1,"unconfirmed_replies":6}
    assert imp._history_write_receipts["player_game_log"]["acknowledged_rows"]==0


def test_paused_write_receipts_errors_and_unknown_table_preserve_original_behavior():
    import netrattler_apif_history as h
    imp,_=_quota_importer();imp.capacity=Mock(return_value=100)
    imp._history_write_receipts={t:{"acknowledged_rows":0,"unconfirmed_replies":0}
                                 for t in ("fplci_player_match","player_game_log","netrattler_api_corner_history")}
    rows=[{"match_id":"f","player_id":1}]
    failed=Mock();failed.raise_for_status.side_effect=RuntimeError("http")
    broken=Mock();broken.json.side_effect=ValueError("json")
    null=Mock(json=Mock(return_value=None))
    good=Mock(json=Mock(return_value=rows))
    with patch.object(h.requests,"post",side_effect=[failed,broken,null,good,good]) as post:
        for x in (RuntimeError,ValueError,TypeError):
            with pytest.raises(x): imp.save("fplci_player_match",rows,"match_id,player_id")
        assert imp.save("untracked",rows,"match_id,player_id")==1
        assert imp.save("fplci_player_match",rows,"wrong_id")==1
        assert imp.save("fplci_player_match",[],"match_id,player_id")==0
        assert post.call_count==5
    assert imp._history_write_receipts["fplci_player_match"]=={
        "acknowledged_rows":0,"unconfirmed_replies":1}


def test_actual_late_quota_pause_emits_only_confirmed_writes_without_requests(capsys):
    import json
    import netrattler_apif_history as h
    imp,_=_quota_importer();imp.capacity=Mock(return_value=100)
    row={"match_id":"fixture-1","player_id":1}
    canonical={"player_key":"p","event_id":"e"}
    corner={"fixture_id":2}
    responses=[Mock(json=Mock(return_value=x)) for x in ([row],[],[corner])]
    def live():
        imp.quota_guard.observe(_quota_status(_quota_headers(left=71475,minute_left=449),current=3525),0,status=True)
        imp.quota_guard.observe(_refresh_data(71474,448),1)
        imp.save("fplci_player_match",[row],"match_id,player_id")
        imp.save("player_game_log",[canonical],"player_key,event_id")
        imp.save("netrattler_api_corner_history",[corner],"fixture_id")
        imp.calls=3
        imp.quota_guard.observe(_refresh_data(71475,449),2)
    imp._run=live
    with patch.object(h.requests,"post",side_effect=responses) as post, pytest.raises(h.HistoryQuotaPaused,match="quota_changed_reset_or_stale"):
        imp.run()
    assert post.call_count==3 and imp.calls==3
    assert imp.quota_guard.stopped=="quota_changed_reset_or_stale" and imp.quota_guard.snapshot[1]==71474
    raw=[json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    p=next(x for x in raw if x["probe"]=="apif_history_quota_paused_writes")
    assert p["local_attempts"]==3 and p["accepted_data_quota_responses_since_status"]==1
    assert {k:v["acknowledged_rows"] for k,v in p["write_receipts"].items()}=={
        "fplci_player_match":1,"player_game_log":0,"netrattler_api_corner_history":1}
    assert "fixture-1" not in json.dumps(p)
