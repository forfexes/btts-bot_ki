"""SportScore SQLite shadow: pure offline fixtures, retention and send-safety tests."""
from __future__ import annotations
import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import patch

import netrattler_lmg_sportscore_shadow as sm
import netrattler_lmg_store as store
from netrattler_lmg_external_sources import sportscore_discovery_report


def sample():
    return {"matches":[
        {"home":"Test Home","away":"Test Away","home_score":"1","away_score":"0",
         "status":"live","status_text":"72'","time":"20:00",
         "competition":"Test League",
         "url":"https://sportscore.com/football/match/test-home-test-away/123/"},
        {"home":"Next Home","away":"Next Away","home_score":"-","away_score":"-",
         "status":"upcoming","status_text":"","time":"21:00",
         "url":"https://sportscore.com/football/match/next-upcoming/456/"},
    ]}


class FakeResponse:
    def raise_for_status(self):
        return None
    def json(self):
        return sample()


class SportScoreSQLiteShadowTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ,{
            "LMG_SQLITE_PATH":self.temp.name+"/goal_hunter.sqlite3",
            "LMG_SQLITE_SYNC":"false",
            "LMG_SPORTSCORE_SHADOW":"true",
            "LMG_SEND":"false",
        })
        env.start()
        self.addCleanup(env.stop)
        store.init()
        self.now=dt.datetime(2026,11,23,19,0,tzinfo=dt.timezone.utc)

    def test_live_only_with_real_identity_but_no_guessed_clock(self):
        items=sm.live_rows(sample(),self.now.isoformat())
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["home"],"Test Home")
        self.assertEqual(items[0]["source_time_text"],"20:00")
        self.assertNotIn("minute",items[0])
        self.assertEqual(items[0]["source_event_id"],"123")
        # A legacy display clock is not the independent live_minute field.
        self.assertIsNone(items[0]["source_live_minute"])
        self.assertEqual((items[0]["home_goals"],items[0]["away_goals"]),(1,0))

    def test_explicit_widget_minute_retained_but_not_promoted_to_matcher(self):
        payload=sample()
        payload["matches"][0].update(
            status_text="2nd half", live_minute="69", id="123",
            time="2026-11-23T18:00:00+00:00",
            url="/football/match/test-home-test-away/123/",
        )
        class ObservedResponse(FakeResponse):
            def json(self):
                return payload
        health,fixtures=sm.collect(get=lambda *a,**k:ObservedResponse(),now=self.now)
        self.assertEqual(health["strictly_matchable"],0)
        self.assertEqual(fixtures[0]["source_event_id"],"123")
        self.assertEqual(fixtures[0]["source_live_minute"],69)
        report=sm.save(health,fixtures,now=self.now)
        self.assertEqual(report["with_source_event_id"],1)
        self.assertEqual(report["with_source_live_minute"],1)
        self.assertEqual(report["telegram_messages"],0)
        # Only aggregate counts in the report; no expansion of public raw state.
        with store._connect() as conn:
            cols={row[1] for row in conn.execute("PRAGMA table_info(source_live_fixtures)")}
            self.assertNotIn("source_event_id",cols)
            self.assertNotIn("source_live_minute",cols)

    def test_invalid_or_conflicting_explicit_minutes_are_unknown(self):
        for value in (None,True,69.0,-1,121,"90+4"," 69 ","６９","nan","2nd half"):
            with self.subTest(value=value):
                payload=sample()
                payload["matches"][0]["live_minute"]=value
                self.assertIsNone(sm.live_rows(payload,self.now.isoformat())[0]["source_live_minute"])
        payload=sample()
        payload["matches"][0].update(live_minute="69",status_text="72'")
        self.assertIsNone(sm.live_rows(payload,self.now.isoformat())[0]["source_live_minute"])
        payload["matches"][0].update(live_minute=72,status="second_half")
        self.assertEqual(sm.live_rows(payload,self.now.isoformat())[0]["source_live_minute"],72)

    def test_explicit_halves_disallow_conflicts_or_ambiguous_stoppage(self):
        examples=(
            ("1st half","live",24,24),
            ("  First   Half  ","live",45,45),
            ("1st half","live",69,None),
            ("1st half","live",46,None),
            ("2nd half","live",12,None),
            ("Second Half","live",69,69),
            ("2nd half","live",45,45),
            ("2nd half","live",90,90),
            ("2nd half","live",91,None),
            ("45+2'","live",47,None),
            ("45'+2'","live",45,None),
            ("45' + 2","live",45,None),
            ("45’ + 2’","live",45,None),
            ("90'+3'","second_half",90,None),
            ("90’ + 3","second_half",90,None),
            ("46'","live",46,None),
            ("72'","live",72,None),
            ("","live",90,None),
            ("","live",91,None),
            ("120'","in_play",120,None),
            ("90+3'","live",93,None),
            ("Half-time","live",45,None),
            ("HT","live",45,None),
            ("1st half","second_half",24,None),
            ("12'","second_half",12,None),
            ("72'","second_half",72,72),
        )
        for phase,status,minute,expected in examples:
            with self.subTest(phase=phase,status=status,minute=minute):
                payload=sample()
                payload["matches"][0].update(status_text=phase,status=status,live_minute=minute)
                row,=sm.live_rows(payload,self.now.isoformat())
                self.assertEqual(row["source_event_id"],"123")
                self.assertEqual(row["source_live_minute"],expected)

    def test_native_identity_requires_exact_path_and_explicit_id_agreement(self):
        payload=sample()
        payload["matches"][0].update(live_minute="72",id="different")
        row,=sm.live_rows(payload,self.now.isoformat())
        self.assertIsNone(row["source_event_id"])
        self.assertIsNone(row["source_live_minute"])
        self.assertEqual(row["home_goals"],1)
        for explicit,expected in ((123,"123"),("123","123"),(True,None),(False,None),(123.0,None),("0123",None),(-123,None)):
            with self.subTest(explicit=explicit):
                payload["matches"][0].update(id=explicit,status="second_half")
                row,=sm.live_rows(payload,self.now.isoformat())
                self.assertEqual(row["source_event_id"],expected)
                self.assertEqual(row["source_live_minute"],72 if expected else None)
        payload["matches"][0].pop("id")
        payload["matches"][0]["url"]="/football/match/only-display-slug/"
        row,=sm.live_rows(payload,self.now.isoformat())
        self.assertIsNone(row["source_event_id"])
        self.assertIsNone(row["source_live_minute"])
        for url in ("//other.example/football/match/team/123/",
                    "https://sportscore.com:444/football/match/team/123/",
                    "https://user@sportscore.com/football/match/team/123/",
                    "https://[bad/football/match/team/123/"):
            with self.subTest(url=url):
                payload["matches"][0]["url"]=url
                self.assertEqual(sm.live_rows(payload,self.now.isoformat()),[])

    def test_duplicate_native_event_counts_once_without_changing_legacy_paths(self):
        row={**sample()["matches"][0],"live_minute":"72","status":"second_half"}
        alias={**row,"url":"/football/match/renamed-teams/123/"}
        payload={"matches":[row,alias,row]}
        items=sm.live_rows(payload,self.now.isoformat())
        self.assertEqual(len(items),2)
        self.assertEqual([x["source_event_id"] for x in items],["123",None])
        self.assertEqual([x["source_live_minute"] for x in items],[72,None])
        health=sportscore_discovery_report(payload)
        report=sm.save(health,items,now=self.now)
        self.assertEqual(report["live_rows"],2)
        self.assertEqual(report["with_source_event_id"],1)
        self.assertEqual(report["with_source_live_minute"],1)
        self.assertEqual(report["telegram_messages"],0)
        with store._connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM source_live_fixtures").fetchone()[0],2)

    def test_conflicts_keep_first_legacy_rows_but_quarantine_new_metadata(self):
        row={**sample()["matches"][0],"live_minute":"72","status":"second_half"}
        original,=sm.live_rows({"matches":[row]},self.now.isoformat())
        legacy=lambda item: {k:v for k,v in item.items() if k not in ("source_event_id","source_live_minute")}
        for change in ({"home_score":"2"},{"live_minute":"73"},{"home":"Different"},
                       {"time":"21:00"},{"id":"different"},{"id":True}):
            for alias_url in (row["url"],"/football/match/renamed-teams/123/"):
                with self.subTest(change=change,url=alias_url):
                    alias={**row,"url":alias_url,**change}
                    payload={"matches":[row,alias,row]}
                    items=sm.live_rows(payload,self.now.isoformat())
                    self.assertEqual(len(items),1 if alias_url==row["url"] else 2)
                    self.assertEqual(legacy(items[0]),legacy(original))
                    self.assertTrue(all(x["source_event_id"] is None and x["source_live_minute"] is None for x in items))
        # Persist only legacy columns; conflicting A,B,A must not lose A.
        payload={"matches":[row,{**row,"home_score":"2"},row]}
        report=sm.save(sportscore_discovery_report(payload),sm.live_rows(payload,self.now.isoformat()),now=self.now)
        self.assertEqual(report["with_source_event_id"],0)
        self.assertEqual(report["with_source_live_minute"],0)
        self.assertEqual(report["telegram_messages"],0)
        with store._connect() as conn:
            saved=conn.execute("SELECT * FROM source_live_fixtures").fetchall()
            self.assertEqual(len(saved),1)
            self.assertEqual(saved[0]["home_goals"],1)
            self.assertNotIn("source_event_id",saved[0].keys())

    def test_no_send_even_if_inadvertently_enabled(self):
        with patch.dict(os.environ,{"LMG_SEND":"true"}):
            with self.assertRaisesRegex(RuntimeError,"never_telegram"):
                sm.collect(get=lambda *a,**k:FakeResponse())

    def test_source_host_is_strictly_verified(self):
        rows=sample()
        rows["matches"][0]["url"]="https://unrelated.example/football/match/id"
        self.assertEqual(sm.live_rows(rows,self.now.isoformat()),[])

    def test_collect_one_documented_request_no_external_calls(self):
        calls=[]
        def fetch(*a,**k):
            calls.append((a,k))
            return FakeResponse()
        health,fixtures=sm.collect(get=fetch,now=self.now)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][0][0],sm.API_URL)
        self.assertEqual(health["total_matches"],2)
        self.assertEqual(health["live_matches"],1)
        self.assertEqual(len(fixtures),1)

    def test_live_score_and_heartbeat_saved_without_supabase(self):
        health,fixtures=sm.collect(get=lambda *a,**k:FakeResponse(),now=self.now)
        report=sm.save(health,fixtures,now=self.now)
        self.assertEqual(report["telegram_messages"],0)
        self.assertIn("SportScore",report["attribution"])
        with store._connect() as conn:
            heart=conn.execute("SELECT * FROM source_discovery_heartbeat").fetchone()
            live=conn.execute("SELECT * FROM source_live_fixtures").fetchone()
        self.assertEqual(heart["live_matches"],1)
        self.assertEqual(heart["total_matches"],2)
        self.assertEqual(live["home"],"Test Home")
        self.assertEqual(live["home_goals"],1)
        self.assertEqual(live["source_time_text"],"20:00")

    def test_empty_live_still_records_health_but_no_fake_fixtures(self):
        payload={"matches":[{**sample()["matches"][0],"status":"finished"}]}
        health=sportscore_discovery_report(payload)
        fixtures=sm.live_rows(payload,self.now.isoformat())
        self.assertEqual(fixtures,[])
        sm.save(health,fixtures,now=self.now)
        with store._connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM source_live_fixtures").fetchone()[0],0)
            self.assertEqual(conn.execute(
                "SELECT live_matches FROM source_discovery_heartbeat").fetchone()[0],0)


if __name__=="__main__":
    unittest.main()
