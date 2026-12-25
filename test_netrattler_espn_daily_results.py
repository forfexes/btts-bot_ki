"""Exercise actual daily ESPN scoreboard parser, transport fully mocked."""
import copy
import unittest
from unittest.mock import patch, Mock
import scrape_player_stats as m

DAY = "2026-12-20"

def event(h=(0, 2), a=(0, 1), event_id="900"):
    def team(side, name, half):
        return {"homeAway":side, "team":{"displayName":name}, "score":str(sum(half)),
                "linescores":[{"value":half[0], "displayValue":str(half[0])},
                              {"value":half[1], "displayValue":str(half[1])}]}
    return {"id":event_id, "date":DAY+"T19:00Z",
            "competitions":[{"id":event_id, "date":DAY+"T19:00Z",
                            "status":{"type":{"name":"STATUS_FULL_TIME","completed":True}},
                            "competitors":[team("away","Beta",a),team("home","Alpha",h)]}]}

def fetch(*events):
    replies = [Mock(ok=True,json=lambda es=es:{"events":es}) for es in events]
    with patch.object(m.requests,"get",side_effect=replies) as get, patch.object(m.time,"sleep"):
        rows=m.fetch_espn_results(DAY)
        assert get.call_count == 2
    return rows

class TestDailyESPN(unittest.TestCase):
    def test_observed_zero_and_ordered_teams(self):
        row=fetch([event()], [])[0]
        self.assertEqual((row["home_team"],row["away_team"],row["home_score"],row["away_score"],row["ht_home"],row["ht_away"]),
                         ("Alpha","Beta",2,1,0,0))
    def test_display_only_and_period(self):
        e=event((1,1),(0,1))
        for c in e["competitions"][0]["competitors"]:
            for i,entry in enumerate(c["linescores"],1):
                entry.pop("value"); entry["period"]=i
        row=fetch([e],[])[0]
        self.assertEqual((row["ht_home"],row["ht_away"]),(1,0))
    def test_unsupported_never_becomes_zero(self):
        for scenario in ("missing","fraction","bool","conflict","sum","extra","period","wrongdate","wrongstatus"):
            with self.subTest(scenario=scenario):
                e=event(); c=e["competitions"][0]; ls=c["competitors"][0]["linescores"]
                if scenario=="missing": ls.clear()
                if scenario=="fraction": ls[0]["value"]=.2
                if scenario=="bool": ls[0]["value"]=False
                if scenario=="conflict": ls[0]["displayValue"]="1"
                if scenario=="sum": ls[1]={"value":2}
                if scenario=="extra": ls.append({"value":0})
                if scenario=="period": ls[0]["period"]=2
                if scenario=="wrongdate": e["date"]="2026-12-19T19:00Z"
                if scenario=="wrongstatus": c["status"]["type"]["name"]="STATUS_FINAL_PEN"
                row=fetch([e],[])[0]
                self.assertIsNone(row.get("ht_home")); self.assertIsNone(row.get("ht_away"))
    def test_ambiguous_fixture_not_stored(self):
        for variant in ("duplicate_side","different_event","not_final","comp_count","ft_fraction"):
            e=event(); c=e["competitions"][0]
            if variant=="duplicate_side": c["competitors"][0]["homeAway"]="home"
            if variant=="different_event": c["id"]="901"
            if variant=="not_final": c["status"]["type"]["completed"]=False
            if variant=="comp_count": e["competitions"].append(copy.deepcopy(c))
            if variant=="ft_fraction": c["competitors"][0]["score"]="1.5"
            self.assertEqual(fetch([e],[]),[])
    def test_duplicate_prefers_complete_and_conflict_fails_closed(self):
        rich=event((1,1),(0,1)); poor=copy.deepcopy(rich)
        poor["competitions"][0]["competitors"][0].pop("linescores")
        for sides in (([poor],[rich]),([rich],[poor])):
            row=fetch(*sides)[0]
            self.assertEqual((row["ht_home"],row["ht_away"]),(1,0))
        row=fetch([rich],[event((2,0),(0,1))])[0]
        self.assertIsNone(row.get("ht_home")); self.assertIsNone(row.get("ht_away"))
        self.assertEqual(fetch([rich],[event((3,0),(0,1))]),[])

    def test_actual_scrape_upsert_separates_observation_and_protects_existing(self):
        rich=event(event_id="901"); poor=event(event_id="902")
        poor["competitions"][0]["competitors"][0]["linescores"]=[]
        # Simulate PostgREST merge only supplied keys and ignore-duplicates.
        db={"901":{"ht_home":1,"ht_away":0,"home_score":3},
            "902":{"ht_home":0,"ht_away":1,"home_score":2}}
        writes=[]
        def post(url,headers,params,json,**kw):
            writes.append((headers["Prefer"],copy.deepcopy(json)))
            self.assertEqual(len({tuple(sorted(row)) for row in json}),1)
            for row in json:
                eid=row["event_id"]
                if eid in db and "ignore-duplicates" in headers["Prefer"]:
                    continue
                db.setdefault(eid,{}).update(row)
            return Mock(ok=True,status_code=201)
        with patch.object(m.requests,"get",side_effect=[Mock(ok=True,json=lambda:{"events":[rich,poor,event(event_id="903")]}),
                                                        Mock(ok=True,json=lambda:{"events":[]})]) as get, \
                patch.object(m.requests,"post",side_effect=post), patch.object(m.time,"sleep"), \
                patch.object(m,"SUPABASE_URL","https://invalid.test"), patch.object(m,"SUPABASE_KEY","fake"), \
                patch.object(m,"fetch_thesportsdb_results",return_value=[]), \
                patch.object(m,"fetch_openfootball_results",return_value=[]), \
                patch.object(m,"fetch_fifa_results",return_value=[]), \
                patch.object(m,"fetch_github_open_source_results",return_value=[]), \
                patch.object(m,"fetch_livescore_api_results",return_value=[]):
            self.assertEqual(m.scrape_results(DAY),3)
            self.assertEqual(get.call_count,2)
        self.assertEqual(len(writes),2)
        self.assertNotIn("ht_home",writes[0][1][0])
        self.assertNotIn("ht_away",writes[0][1][0])
        self.assertIn("ignore-duplicates",writes[1][0])
        self.assertEqual(db["901"],{"ht_home":1,"ht_away":0,"home_score":3})
        self.assertEqual((db["902"]["ht_home"],db["902"]["ht_away"]),(0,1))
        self.assertEqual((db["903"]["ht_home"],db["903"]["ht_away"]),(0,0))

if __name__ == "__main__":
    unittest.main()
