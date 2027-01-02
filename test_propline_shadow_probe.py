import unittest,copy,json
from datetime import timedelta
from unittest.mock import Mock
from propline_shadow_probe import probe, TIMEOUT
from test_propline_shadow import BASE,LINEUP,NOW
from test_propline_espn_shadow_gate import SUMMARY

class Response:
 def __init__(self,data,http=200):self.data=data;self.status_code=http;self.content=json.dumps(data).encode()
 def json(self):return copy.deepcopy(self.data)
class TestProbe(unittest.TestCase):
 def setUp(self):self.e=copy.deepcopy(BASE);self.l=copy.deepcopy(LINEUP);self.s=copy.deepcopy(SUMMARY);self.calls=[]
 def run_probe(self,key='secret-DONT-LOG',league='soccer_la_liga',event_id='10001',responses=None):
  def transport(*a,**kw):self.calls.append((a,kw));return q.pop(0)
  q=list(responses if responses is not None else [Response(self.e),Response(self.l),Response(self.s)])
  return probe(league=league,event_id=event_id,api_key=key,now=NOW,get=transport,allowed_books={'testbook'})
 def test_ok(self):
  r=self.run_probe();self.assertEqual((r['status'],r['requests'],r['espn_verified_shadow_rows'],r['unique_player_market_lines']),('ok_shadow_only',3,1,1));self.assertEqual(r['category_counts'],{'shots':1})
  self.assertNotIn('secret-DONT-LOG',json.dumps(r));self.assertNotIn('Test Player',json.dumps(r));self.assertNotIn('10001',json.dumps(r));self.assertNotIn('90001',json.dumps(r))
  self.assertEqual([x[0][0] for x in self.calls],['https://api.prop-line.com/v1/sports/soccer_la_liga/events/10001/odds','https://api.prop-line.com/v1/sports/soccer_la_liga/lineups','https://site.api.espn.com/apis/site/v2/sports/soccer/esp.1/summary'])
  self.assertEqual(self.calls[0][1]['params']['includeBookIds'],'true');self.assertEqual(self.calls[0][1]['params']['markets'],'player_shots,player_shots_on_target')
  self.assertEqual(self.calls[2][1]['params'],{'event':'90001'});self.assertNotIn('X-API-Key',self.calls[2][1]['headers']);self.assertEqual(self.calls[0][1]['headers']['X-API-Key'],'secret-DONT-LOG')
  for _,kw in self.calls:self.assertEqual(kw['timeout'],TIMEOUT);self.assertIs(kw['allow_redirects'],False)
 def test_missing_key(self):r=self.run_probe(key='');self.assertEqual(r['status'],'missing_credentials');self.assertFalse(self.calls)
 def test_bad_event_selector(self):r=self.run_probe(event_id='../');self.assertEqual(r['status'],'unsupported_or_invalid_selector');self.assertFalse(self.calls)
 def test_bad_league_selector(self):r=self.run_probe(league='../');self.assertEqual(r['status'],'unsupported_or_invalid_selector');self.assertFalse(self.calls)
 def test_http_403(self):r=self.run_probe(responses=[Response({},403)]);self.assertEqual((r['status'],r['phase'],r['requests'],r['http_status']),('http_error','odds',1,403))
 def test_http_429(self):r=self.run_probe(responses=[Response(self.e),Response({},429)]);self.assertEqual((r['status'],r['phase'],r['requests']),('http_error','lineups',2))
 def test_no_redirect(self):r=self.run_probe(responses=[Response({},302)]);self.assertEqual((r['status'],r['requests']),('http_error',1))
 def test_invalid_response(self):r=self.run_probe(responses=[Response({'detail':'error','value':'secret-DONT-LOG'})]);self.assertEqual(r['status'],'invalid_response');self.assertNotIn('secret-DONT-LOG',json.dumps(r))
 def test_invalid_odds(self):self.e['bookmakers'][0]['markets'][0]['outcomes']='bad';r=self.run_probe();self.assertEqual((r['status'],r['requests']),('invalid_odds_shape',1))
 def test_wrong_event(self):self.e['id']='10002';r=self.run_probe();self.assertEqual((r['status'],r['requests']),('event_identity_mismatch',1))
 def test_wrong_league(self):self.e['sport_key']='soccer_epl';r=self.run_probe();self.assertEqual((r['status'],r['requests']),('event_identity_mismatch',1))
 def test_live(self):self.e['live']=True;r=self.run_probe();self.assertEqual((r['status'],r['requests']),('event_not_verified_pregame',1))
 def test_no_rows(self):self.e['bookmakers']=[];r=self.run_probe();self.assertEqual((r['status'],r['requests']),('no_odds_rows',1))
 def test_wrong_lineup(self):self.l['games'][0]['event_id']=10002;r=self.run_probe();self.assertEqual((r['status'],r['requests']),('lineup_event_identity_mismatch',2))
 def test_duplicate_lineup(self):self.l['games'].append(copy.deepcopy(self.l['games'][0]));r=self.run_probe();self.assertEqual((r['status'],r['requests']),('lineup_event_identity_mismatch',2))
 def test_crosswalk_missing(self):self.l['games'][0]['source_game_id']=None;r=self.run_probe();self.assertEqual((r['status'],r['requests']),('official_crosswalk_missing_or_conflicting',2))
 def test_crosswalk_conflict(self):self.e['espn_event_id']='90002';r=self.run_probe();self.assertEqual((r['status'],r['requests']),('official_crosswalk_missing_or_conflicting',2))
 def test_no_qualified(self):self.e['bookmakers'][0]['markets'][0]['outcomes'][0]['name']='Under';r=self.run_probe();self.assertEqual((r['status'],r['requests']),('no_source_qualified_shadow_rows',2))
 def test_espn_conflict(self):self.s['header']['competitions'][0]['date']='2027-01-02T13:01Z';r=self.run_probe();self.assertEqual((r['status'],r['requests'],r['espn_verified_shadow_rows']),('no_independent_fixture_roster_proof',3,0))
 def test_transport_exception_is_redacted(self):
  def bad(*a,**k):raise RuntimeError('secret-DONT-LOG')
  r=probe(league='soccer_la_liga',event_id='10001',api_key='secret-DONT-LOG',now=NOW,get=bad);self.assertEqual((r['status'],r['requests']),('transport_error',1));self.assertNotIn('secret-DONT-LOG',json.dumps(r))
 def test_kickoff_crosses_while_fetching(self):
  q=[Response(self.e),Response(self.l),Response(self.s)];times=iter([NOW,NOW+timedelta(minutes=1),NOW+timedelta(minutes=21)])
  r=probe(league='soccer_la_liga',event_id='10001',api_key='secret',now=NOW,get=lambda *a,**k:q.pop(0),allowed_books={'testbook'},clock=lambda:next(times));self.assertEqual((r['requests'],r['espn_verified_shadow_rows']), (3,0));self.assertNotEqual(r['status'],'ok_shadow_only')
 def test_clock_reversal(self):
  q=[Response(self.e)];r=probe(league='soccer_la_liga',event_id='10001',api_key='secret',now=NOW,get=lambda *a,**k:q.pop(0),allowed_books={'testbook'},clock=lambda:NOW-timedelta(seconds=1));self.assertEqual((r['requests'],r['status']),(1,'invalid_clock'))
if __name__=='__main__':unittest.main()
