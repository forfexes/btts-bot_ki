import unittest,copy
from datetime import datetime,timezone
from propline_shadow import normalize_event
NOW=datetime.fromisoformat('2027-01-02T12:40:00+00:00')
# Synthetic values follow the public response's exact field names; no live data archive.
BASE={'id':'10001','sport_key':'soccer_la_liga','home_team':'Test Home','away_team':'Test Away','home_team_id':'espn.soccer:101','away_team_id':'espn.soccer:202','commence_time':'2027-01-02T13:00:00Z','live':False,'is_outright':False,'bookmakers':[{'key':'testbook','book_event_id':'1234','pregame_only':False,'markets':[{'key':'player_shots','period':None,'team':None,'line_type':'main','suspended_at':None,'last_update':'2027-01-02T12:36:00Z','outcomes':[{'name':'Over','description':'Test Player','player_id':'espn:111','outcome_id':'100','book_outcome_id':'x1','price':-125,'point':1.5,'last_seen_at':'2027-01-02T12:36:00Z','dfs_odds_type':None,'payout_multiplier':None}]}]}]}
LINEUP={'sport':'soccer_la_liga','games':[{'event_id':10001,'source_game_id':'90001','game_date':'2027-01-02','teams':[{'team':'Test Home','home':True,'status':'confirmed','updated_at':'2027-01-02T12:05:00Z','players':[{'player_name':'Test Player','player_id':'espn:111','status':'confirmed','role':'starter'}]},{'team':'Test Away','home':False,'status':'confirmed','updated_at':'2027-01-02T12:05:00Z','players':[{'player_name':'Other Player','player_id':'espn:222','status':'confirmed','role':'bench'}]}]}]}
class TestShadow(unittest.TestCase):
 def setUp(self): self.e=copy.deepcopy(BASE);self.l=copy.deepcopy(LINEUP);self.b=self.e['bookmakers'][0];self.m=self.b['markets'][0];self.o=self.m['outcomes'][0];self.g=self.l['games'][0];self.h=self.g['teams'][0]
 def rows(self):return normalize_event(self.e,self.l,now=NOW,allowed_books={'testbook'})
 def test_valid(self):
  r=self.rows();self.assertEqual(len(r),1);self.assertEqual((r[0]['fixture_provider'],r[0]['official_fixture_id'],r[0]['player_team_id'],r[0]['native_line'],r[0]['line'],r[0]['odds']),('propline','espn.soccer:90001','espn.soccer:101',1.5,2.0,1.8));self.assertTrue(r[0]['shadow_only'])
 def test_wrong_event(self):self.g['event_id']=999;self.assertFalse(self.rows())
 def test_duplicate_event(self):self.l['games'].append(copy.deepcopy(self.g));self.assertFalse(self.rows())
 def test_wrong_fixture_crosswalk(self):self.e['espn_event_id']='90002';self.assertFalse(self.rows())
 def test_missing_official(self):self.g['source_game_id']=None;self.assertFalse(self.rows())
 def test_reversed_orientation(self):self.h['home']=False;self.assertFalse(self.rows())
 def test_wrong_team_name(self):self.h['team']='Other';self.assertFalse(self.rows())
 def test_wrong_team_id(self):self.h['team_id']='espn.soccer:202';self.assertFalse(self.rows())
 def test_unconfirmed(self):self.h['players'][0]['status']='expected';self.assertFalse(self.rows())
 def test_unknown_player(self):self.o['player_id']='espn:999';self.assertFalse(self.rows())
 def test_player_conflict(self):self.g['teams'][1]['players'].append(copy.deepcopy(self.h['players'][0]));self.assertFalse(self.rows())
 def test_player_team_conflict(self):self.o['player_team_id']='espn.soccer:202';self.assertFalse(self.rows())
 def test_live(self):self.e['live']=True;self.assertFalse(self.rows())
 def test_started(self):self.e['commence_time']='2027-01-02T12:30:00Z';self.assertFalse(self.rows())
 def test_stale(self):self.o['last_seen_at']=self.m['last_update']='2027-01-02T12:00:00Z';self.assertFalse(self.rows())
 def test_stale_selection(self):self.o['last_seen_at']='2027-01-02T12:35:00Z';self.assertFalse(self.rows())
 def test_future(self):self.o['last_seen_at']=self.m['last_update']='2027-01-02T12:41:00Z';self.assertFalse(self.rows())
 def test_missing_quote(self):self.o['book_outcome_id']=None;self.assertFalse(self.rows())
 def test_ambiguous_line(self):self.o['point']=1;self.assertFalse(self.rows())
 def test_under(self):self.o['name']='Under';self.assertFalse(self.rows())
 def test_card_semantics(self):self.m['key']='player_cards';self.assertFalse(self.rows())
 def test_sub_semantics(self):self.m['key']='player_shots_with_sub';self.assertFalse(self.rows())
 def test_suspension(self):self.m['suspended_at']='2027-01-02T12:38:00Z';self.assertFalse(self.rows())
 def test_period(self):self.m['period']='h1';self.assertFalse(self.rows())
 def test_dfs(self):self.o['payout_multiplier']=1;self.assertFalse(self.rows())
 def test_exact_duplicate(self):self.m['outcomes'].append(copy.deepcopy(self.o));self.assertEqual(len(self.rows()),1)
 def test_mutated_quote(self):q=copy.deepcopy(self.o);q['price']=-110;self.m['outcomes'].append(q);self.assertFalse(self.rows())
 def test_native_id_conflict(self):q=copy.deepcopy(self.o);q['outcome_id']='101';q['point']=2.5;self.m['outcomes'].append(q);self.assertFalse(self.rows())
 def test_sot(self):self.m['key']='player_shots_on_target';self.assertEqual(self.rows()[0]['category'],'sot')
if __name__=='__main__': unittest.main()
