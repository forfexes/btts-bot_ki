import math
import pytest
from netrattler_prop_routing import SourceOrder,validate_prop


def prop(**kw):
    row={'player':'Bukayo Saka','match':'Arsenal vs Chelsea','category':'shots','market':'Player shots','line':1.5,'odds':1.8}
    row.update(kw);return row

@pytest.mark.parametrize('extra',[{'odds':float('nan')},{'odds':float('inf')},{'line':None},{'line':float('nan')},
 {'line':True},{'odds':True},{'category':'first_scorer'},{'_no_real_odds':True},{'selection':'Under'},
 {'match':'Chelsea vs Arsenal'},{'home':'Manchester City'}])
def test_invalid_props_cannot_inflate_source_rating(extra):
    assert validate_prop(prop(**extra),'Arsenal','Chelsea')[0] is None


def test_explicit_zero_line_not_silently_changed():
    row,error=validate_prop(prop(line=0),'Arsenal','Chelsea')
    assert row['line']==0 and not error


def test_contact_depth_and_observed_latency_determine_order():
    order=SourceOrder()
    order.record('empty',[],0,10)
    order.record('shots',[prop()]*100,100,20)
    order.record('contact',[prop(category='fouls'),prop(category='tackles_committed')],2,40)
    assert order.ordered(['empty','unknown','shots','contact'])==['contact','shots','unknown','empty']
    r=order.report();assert r[0]['source']=='contact' and r[-1]['status']=='empty'


def test_team_pair_matching_never_uses_common_prefix_or_reversed_sides():
    import netrattler_prop_sources as p
    assert not p._team_pair_match('Manchester City','Chelsea','Manchester United','Chelsea')
    assert not p._team_pair_match('Chelsea','Arsenal','Arsenal','Chelsea')
    assert not p._team_pair_match('Arsenal U21','Chelsea','Arsenal','Chelsea')
    assert p._team_pair_match('Arsenal','Chelsea','Arsenal','Chelsea')
    assert not p._event_pair_match({'name':'Manchester City - Chelsea'},'Manchester United','Chelsea')


def test_collector_reports_unique_selected_rows_and_rejects_missing_line(monkeypatch):
    import netrattler_prop_sources as p
    monkeypatch.delenv('SUPABASE_URL',raising=False);monkeypatch.delenv('SUPABASE_KEY',raising=False)
    monkeypatch.delenv('SUPABASE_SERVICE_ROLE_KEY',raising=False)
    monkeypatch.setenv('NETRATTLER_PROP_WORKERS','1')
    monkeypatch.setattr(p,'_KAMBI_BRANDS',['a','b'])
    monkeypatch.setattr(p,'fetch_kambi_player_props',lambda h,a,brand:[prop(odds=1.8 if brand=='a' else 1.9),prop(player='Cole Palmer',line=None)])
    monkeypatch.setattr(p,'fetch_1xbet_player_props',lambda *a:[])
    monkeypatch.setattr(p,'fetch_oddspedia_player_props',lambda *a:[])
    monkeypatch.setattr(p,'fetch_footymetrics_player_props',lambda *a:[])
    monkeypatch.setattr(p,'X1_SNAPSHOT',[])
    logs=[];rows=p.collect_extra_player_props([{'home':'Arsenal','away':'Chelsea','league':'Premier League'}],log=logs.append)
    assert len(rows)==1 and rows[0]['odds']==1.9 and rows[0]['source']=='kambi_b'
    report=p.collect_extra_player_props.last_source_report
    assert sum(x['accepted_rows'] for x in report)==2
    assert sum(x['rejections'].get('invalid_number',0) for x in report)==2
    assert any('unique=1' in l for l in logs)


def test_aggregator_missing_side_or_line_is_never_defaulted():
    from netrattler_prop_routing import labelled_over_line as line
    assert line('',None,'shots','Player shots') is None
    assert line('Under',1.5,'shots','Player shots') is None
    assert line('Over',None,'shots','Player shots') is None
    assert line('Over 1.5',None,'shots','Player shots')==1.5
    assert line('Over',0,'shots','Player shots')==0
    assert line('Bukayo Saka',None,'score','Anytime Goalscorer')==.5
    assert line('Bukayo Saka',None,'score','First Goalscorer') is None


def test_footymetrics_accepts_only_explicit_side_and_line(monkeypatch):
    import netrattler_prop_sources as p
    monkeypatch.setattr(p,'_FOOTYMETRICS_HOSTS',['https://example.invalid'])
    monkeypatch.setattr(p,'_get_json',lambda *a,**k:{'props':[
        {'player':'Bukayo Saka','market':'Player shots','line':1.5,'side':'Over','odds':1.8},
        {'player':'Cole Palmer','market':'Player shots','line':1.5,'odds':1.9},
        {'player':'Cole Palmer','market':'Player shots','side':'Over','odds':1.9}]})
    r=p.fetch_footymetrics_player_props('Arsenal','Chelsea')
    assert len(r)==1 and r[0]['line']==1.5


def test_runtime_and_team_quote_layers_reject_same_prefix_wrong_team(monkeypatch):
    import netrattler_prop_sources as p
    import netrattler_runtime_patch as runtime
    import netrattler_kambi_team_odds as team
    monkeypatch.setattr(p,'_KAMBI_HOSTS',['https://example.invalid'])
    monkeypatch.setattr(p,'_KAMBI_LIST_CACHE',{})
    monkeypatch.setattr(p,'_get_json',lambda *a,**k:{'events':[{'event':{'id':1,'homeName':'Manchester City','awayName':'Chelsea'}}]})
    assert runtime.fetch_kambi_player_props_rich('Manchester United','Chelsea','ub')==[]
    assert team._offer_for_match('Manchester United','Chelsea','ub') is None


def test_market_scope_and_anytime_proof_apply_to_rich_runtime(monkeypatch):
    import netrattler_prop_sources as p
    import netrattler_runtime_patch as runtime
    h='https://example.invalid';eid=42
    monkeypatch.setattr(p,'_KAMBI_HOSTS',[h])
    monkeypatch.setattr(p,'_KAMBI_LIST_CACHE',{(h,'ub'):{'events':[{'event':{'id':eid,'homeName':'Arsenal','awayName':'Chelsea'}}]}})
    def offer(label,typ):return {'criterion':{'label':label},'betOfferType':{'name':typ},'outcomes':[{'participant':'Bukayo Saka','label':'Bukayo Saka','odds':2300}]}
    payload={'betOffers':[offer('Goalscorer','Goalscorer'),offer('Goalscorer','First Goalscorer'),offer('Goalscorer','Anytime Goalscorer'),offer('First Half Player Shots','Over/Under')]}
    monkeypatch.setattr(p,'_KAMBI_OFFER_CACHE',{(h,'ub',str(eid)):payload})
    rows=runtime.fetch_kambi_player_props_rich('Arsenal','Chelsea','ub')
    assert len(rows)==1 and rows[0]['category']=='score' and 'Anytime' in rows[0]['market']
    payload['events']=[{'id':eid,'state':'STARTED'}]
    assert runtime.fetch_kambi_player_props_rich('Arsenal','Chelsea','ub')==[]


def test_source_error_class_labels_are_bounded_and_do_not_affect_order():
    order=SourceOrder()
    for cls in ("TypeError","TypeError","TimeoutError","Customer123Secret","Customer456Secret", {"not":"text"}):
        order.record("failed",[],0,0,cls)
    order.record("healthy",[prop()],1,10)
    order.record("empty",[],0,0)
    assert order.ordered(["failed","empty","healthy"]) == ["healthy","failed","empty"]
    by_source={item["source"]:item for item in order.report()}
    assert by_source["failed"]["errors"] == 6
    assert by_source["failed"]["error_classes"] == {"TypeError":2,"TimeoutError":1,"other":3}
    assert by_source["healthy"]["error_classes"] == by_source["empty"]["error_classes"] == {}
    assert "Customer" not in str(by_source)


def test_collector_reports_only_fixed_error_class_not_exception_text(monkeypatch):
    import netrattler_prop_sources as p
    for key in ("SUPABASE_URL","SUPABASE_KEY","SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv("NETRATTLER_PROP_WORKERS","1")
    monkeypatch.setattr(p,"_KAMBI_BRANDS",["bad","unknown","good"])
    custom=type("PrivateProviderPayload", (Exception,), {})
    calls=[]
    def fetch(home,away,brand):
        calls.append(brand)
        if brand=="bad": raise TypeError("private-key-and-payload")
        if brand=="unknown": raise custom("private-player")
        return [prop()]
    monkeypatch.setattr(p,"fetch_kambi_player_props",fetch)
    for name in ("fetch_1xbet_player_props","fetch_oddspedia_player_props","fetch_footymetrics_player_props"):
        monkeypatch.setattr(p,name,lambda *a:[])
    monkeypatch.setattr(p,"X1_SNAPSHOT",[])
    logs=[]
    rows=p.collect_extra_player_props([{"home":"Arsenal","away":"Chelsea"}],log=logs.append)
    assert calls == ["bad","unknown","good"]
    assert len(rows)==1 and rows[0]["source"]=="kambi_good"
    report={item["source"]:item for item in p.collect_extra_player_props.last_source_report}
    assert report["kambi_bad"]["error_classes"]=={"TypeError":1}
    assert report["kambi_unknown"]["error_classes"]=={"other":1}
    assert report["kambi_good"]["error_classes"]=={}
    assert all("private" not in log.lower() for log in logs)


def test_mixed_error_and_success_keeps_existing_report_and_bounded_class_counts():
    order=SourceOrder()
    for cls in ("ReadTimeout","ConnectTimeout","Timeout","HTTPError","SSLError","JSONDecodeError",
                "TooManyRedirects","ChunkedEncodingError"):
        order.record("mixed",[],0,10,cls)
    for i in range(30):
        order.record("mixed",[],0,10,"untrusted"+str(i))
    order.record("mixed",[prop()],1,20)
    report=order.report()[0]
    classes=report.pop("error_classes")
    assert list(classes)==sorted(classes)
    assert classes["other"]==30 and len(classes)==9 and sum(classes.values())==38
    assert report=={"source":"mixed","calls":39,"raw_rows":1,"accepted_rows":1,
                    "elapsed_ms":400,"errors":38,"categories":["shots"],"rejections":{},
                    "status":"accepted","mean_ms":round(400/39,1),"acceptance_rate":1.0}


def test_existing_source_ranking_post_adds_only_bounded_error_class_field(monkeypatch):
    import requests
    import netrattler_prop_sources as p
    monkeypatch.setenv("SUPABASE_URL","https://example.invalid")
    monkeypatch.setenv("SUPABASE_KEY","test-only")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY",raising=False)
    monkeypatch.setenv("NETRATTLER_PROP_WORKERS","1")
    monkeypatch.setattr(p,"_KAMBI_BRANDS",["bad"])
    def bad(*a,**k): raise TypeError("private-info")
    monkeypatch.setattr(p,"fetch_kambi_player_props",bad)
    for name in ("fetch_1xbet_player_props","fetch_oddspedia_player_props","fetch_footymetrics_player_props"):
        monkeypatch.setattr(p,name,lambda *a:[])
    monkeypatch.setattr(p,"X1_SNAPSHOT",[])
    posts=[]
    monkeypatch.setattr(requests,"post",lambda url,**kwargs:posts.append((url,kwargs)))
    rows=p.collect_extra_player_props([{"home":"Arsenal","away":"Chelsea"}])
    assert rows==[] and len(posts)==1
    url,request=posts[0]
    assert url=="https://example.invalid/rest/v1/netrattler_card_diag"
    info=request["json"]["info"]
    assert set(info)=={"probe","paths","per_source","per_cat","unique","source_ranking"}
    assert info["source_ranking"]==p.collect_extra_player_props.last_source_report
    assert next(v["error_classes"] for v in info["source_ranking"] if v["source"]=="kambi_bad")=={"TypeError":1}
    assert "private-info" not in str(info)
