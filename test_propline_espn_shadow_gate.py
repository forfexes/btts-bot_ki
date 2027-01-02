import unittest,copy
from propline_espn_shadow_gate import verify_official_espn_shadow, normalize_event_with_official_espn
from propline_shadow import normalize_event
from test_propline_shadow import BASE,LINEUP,NOW
SUMMARY={'header':{'id':'90001','competitions':[{'id':'90001','date':'2027-01-02T13:00Z','status':{'type':{'state':'pre','completed':False}},'competitors':[{'homeAway':'home','team':{'id':'101'}},{'homeAway':'away','team':{'id':'202'}}]}]},'rosters':[{'homeAway':'home','team':{'id':'101'},'roster':[{'athlete':{'id':'111'},'starter':True}]},{'homeAway':'away','team':{'id':'202'},'roster':[{'athlete':{'id':'222'},'starter':False}]}]}
class TestDirect(unittest.TestCase):
 def setUp(self):
  self.rows=normalize_event(BASE,LINEUP,now=NOW,allowed_books={'testbook'});self.s=copy.deepcopy(SUMMARY);self.h=self.s['header'];self.g=self.h['competitions'][0];self.r=self.s['rosters'][0]
 def go(self):return verify_official_espn_shadow(self.rows,self.s,now=NOW)
 def test_valid(self):
  a=self.go();self.assertEqual(len(a),1);self.assertTrue(a[0]['independent_espn_fixture_roster_verified']);self.assertNotIn('independent_espn_fixture_roster_verified',self.rows[0]);self.assertEqual({k:v for k,v in a[0].items() if k!='independent_espn_fixture_roster_verified'},self.rows[0])
 def test_fixture_id_conflict(self):self.g['id']='90002';self.assertFalse(self.go())
 def test_header_id_conflict(self):self.h['id']='90002';self.assertFalse(self.go())
 def test_kickoff_conflict(self):self.g['date']='2027-01-02T13:01Z';self.assertFalse(self.go())
 def test_team_id_conflict(self):self.g['competitors'][0]['team']['id']='555';self.assertFalse(self.go())
 def test_reverse(self):self.g['competitors'][0]['homeAway']='away';self.assertFalse(self.go())
 def test_started(self):self.g['status']['type']['state']='in';self.assertFalse(self.go())
 def test_final(self):self.g['status']['type']['completed']=True;self.assertFalse(self.go())
 def test_duplicate_player(self):self.s['rosters'][1]['roster'].append(copy.deepcopy(self.r['roster'][0]));self.assertFalse(self.go())
 def test_missing_player(self):self.r['roster'][0]['athlete']['id']='999';self.assertFalse(self.go())
 def test_wrong_roster_team(self):self.r['team']['id']='999';self.assertFalse(self.go())
 def test_no_shadow(self):self.rows[0]['shadow_only']=False;self.assertFalse(self.go())
 def test_wrong_provider(self):self.rows[0]['fixture_provider']='sgo';self.assertFalse(self.go())
 def test_wrong_roster_side(self):self.r['homeAway']='away';self.assertFalse(self.go())
 def test_invalid_status_envelope(self):self.g['status']='bad';self.assertFalse(self.go())
 def test_invalid_roster_athlete(self):self.r['roster'][0]['athlete']='bad';self.assertFalse(self.go())
 def test_valid_combined_path(self):
  rows=normalize_event_with_official_espn(BASE,LINEUP,self.s,now=NOW,allowed_books={'testbook'});self.assertEqual(len(rows),1);self.assertTrue(rows[0]['shadow_only']);self.assertTrue(rows[0]['independent_espn_fixture_roster_verified'])
 def test_missing_envelope(self):self.assertFalse(normalize_event_with_official_espn(BASE,LINEUP,None,now=NOW,allowed_books={'testbook'}))
 def test_wrong_event_in_combined_path(self):
  self.g['id']='9999';self.assertFalse(normalize_event_with_official_espn(BASE,LINEUP,self.s,now=NOW,allowed_books={'testbook'}))
if __name__=='__main__':unittest.main()
