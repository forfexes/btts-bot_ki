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

class TestNativeResultReceipt(unittest.TestCase):
    def proof_event(self, eid="990", measured=True):
        e=event(event_id=eid)
        e["season"]={"slug":"2026-27-test-league"}
        e["league"]={"id":"23","slug":"test.1"}
        comp=e["competitions"][0]
        comp["season"]={"slug":"2026-27-test-league"}
        comp["league"]={"id":"23","slug":"test.1"}
        byside={x["homeAway"]:x for x in comp["competitors"]}
        byside["home"]["team"]["id"]="10"
        byside["away"]["team"]["id"]="20"
        if not measured:
            byside["home"].pop("linescores")
        return e

    def test_minimal_receipt_exact_native_fields_zero_scores_and_two_requests(self):
        e=self.proof_event()
        row=fetch([e],[])[0]
        proof=row["raw"]["espn_result_native_v1"]
        self.assertEqual((proof["event_id"],proof["competition_event_id"],proof["home_team_id"],proof["away_team_id"]),
                         ("990","990","10","20"))
        self.assertEqual((proof["season_slug"],proof["observed_league_id"],proof["observed_league_slug"]),
                         ("2026-27-test-league","23","test.1"))
        self.assertEqual((proof["home_score"],proof["away_score"]),(2,1))
        self.assertEqual(proof["kickoff_utc"],DAY+"T19:00:00+00:00")
        zero=self.proof_event()
        for c in zero["competitions"][0]["competitors"]:
            c["score"]="0";c["linescores"]=[{"value":0},{"value":0}]
        p0=fetch([zero],[])[0]["raw"]["espn_result_native_v1"]
        self.assertEqual((p0["home_score"],p0["away_score"]),(0,0))
        # A phase label is not a league identifier.
        e=self.proof_event()
        e["season"]={"slug":"regular-season"}
        e["competitions"][0]["season"]={"slug":"regular-season"}
        e.pop("league"); e["competitions"][0].pop("league")
        proof=fetch([e],[])[0]["raw"]["espn_result_native_v1"]
        self.assertEqual(proof["season_slug"],"regular-season")
        self.assertNotIn("observed_league_id",proof)
        self.assertNotIn("observed_league_slug",proof)

    def test_unverified_native_receipt_does_not_change_old_result(self):
        cases=("missing_team_id","same_ids","bool_id","zero_id","different_league","different_time","season_conflict","missing_time","nonregulation","malformed_league")
        for case in cases:
            with self.subTest(case=case):
                e=self.proof_event(); c=e["competitions"][0]
                teams={x["homeAway"]:x for x in c["competitors"]}
                if case=="missing_team_id": teams["home"]["team"].pop("id")
                if case=="same_ids": teams["away"]["team"]["id"]="10"
                if case=="bool_id": teams["away"]["team"]["id"]=True
                if case=="zero_id": teams["away"]["team"]["id"]="0"
                if case=="different_league": c["league"]["slug"]="test.2"
                if case=="different_time": c["date"]=DAY+"T19:30Z"
                if case=="season_conflict": c["season"]["slug"]="another-phase"
                if case=="missing_time": c.pop("date")
                if case=="nonregulation": c["status"]["type"]["name"]="STATUS_FINAL_PEN"
                if case=="malformed_league": c["league"]="bad"
                row=fetch([e],[])[0]
                self.assertNotIn("raw",row)
                self.assertEqual((row["home_score"],row["away_score"]),(2,1))

    def test_conflicting_or_incomplete_duplicate_suppresses_only_receipt(self):
        e=self.proof_event()
        conflict=copy.deepcopy(e); conflict["competitions"][0]["competitors"][0]["team"]["id"]="21"
        missing=copy.deepcopy(e); missing["competitions"][0]["competitors"][0]["team"].pop("id")
        for other in (conflict,missing):
            row=fetch([e],[other])[0]
            self.assertEqual((row["home_score"],row["away_score"],row["ht_home"],row["ht_away"]),(2,1,0,0))
            self.assertNotIn("raw",row)
        self.assertIn("raw",fetch([e],[copy.deepcopy(e)])[0])

    def test_unmeasured_preinsert_never_overwrites_existing_raw_or_ht_and_merges_ft(self):
        entries=[self.proof_event("991",False), self.proof_event("992",False), self.proof_event("993",True)]
        old_raw={"verified_existing":"preserve"}
        db={"991":{"raw":old_raw.copy(),"ht_home":1,"ht_away":0,"home_score":7}}
        writes=[]
        def post(url,headers,params,json,**kw):
            ignore="ignore-duplicates" in headers["Prefer"]
            writes.append((ignore,copy.deepcopy(json)))
            self.assertEqual(len({tuple(sorted(row)) for row in json}),1)
            for row in json:
                key=row["event_id"]
                if ignore and key in db:
                    continue
                db.setdefault(key,{}).update(row)
            return Mock(ok=True,status_code=201)
        with patch.object(m.requests,"get",side_effect=[Mock(ok=True,json=lambda:{"events":entries}),Mock(ok=True,json=lambda:{"events":[]})]) as get, \
                patch.object(m.requests,"post",side_effect=post),patch.object(m.time,"sleep"), \
                patch.object(m,"SUPABASE_URL","https://invalid.test"),patch.object(m,"SUPABASE_KEY","fake"), \
                patch.object(m,"fetch_thesportsdb_results",return_value=[]),patch.object(m,"fetch_openfootball_results",return_value=[]), \
                patch.object(m,"fetch_fifa_results",return_value=[]),patch.object(m,"fetch_github_open_source_results",return_value=[]), \
                patch.object(m,"fetch_livescore_api_results",return_value=[]):
            self.assertEqual(m.scrape_results(DAY),3)
            self.assertEqual(get.call_count,2)
        self.assertEqual(len(writes),3)
        self.assertTrue(writes[0][0]);self.assertFalse(writes[1][0]);self.assertTrue(writes[2][0])
        self.assertTrue(all("raw" not in row and "ht_home" not in row and "ht_away" not in row for row in writes[1][1]))
        self.assertEqual(db["991"]["raw"],old_raw)
        self.assertEqual((db["991"]["ht_home"],db["991"]["ht_away"],db["991"]["home_score"]),(1,0,2))
        self.assertIn("espn_result_native_v1",db["992"]["raw"])
        self.assertIn("espn_result_native_v1",db["993"]["raw"])

    def test_optional_receipt_failure_does_not_block_ordinary_merge(self):
        old=fetch([self.proof_event("991",False)],[])[0]
        with patch.object(m,"fetch_espn_results",return_value=[old]), \
                patch.object(m,"fetch_thesportsdb_results",return_value=[]), \
                patch.object(m,"fetch_openfootball_results",return_value=[]), \
                patch.object(m,"fetch_fifa_results",return_value=[]), \
                patch.object(m,"fetch_github_open_source_results",return_value=[]), \
                patch.object(m,"fetch_livescore_api_results",return_value=[]), \
                patch.object(m,"_sb_post",side_effect=[RuntimeError("optional error"),1]) as post:
            self.assertEqual(m.scrape_results(DAY),1)
        self.assertEqual(post.call_count,2)
        self.assertTrue(post.call_args_list[0].kwargs["ignore_duplicates"])
        self.assertNotIn("raw",post.call_args_list[1].args[1][0])

if __name__ == "__main__":
    unittest.main()
