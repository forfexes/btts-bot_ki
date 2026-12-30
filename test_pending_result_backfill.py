import unittest, netrattler_pending_result_backfill as m

class T(unittest.TestCase):
    def test_pair_and_day(self):
        row = {"tip_id": "over25_2026-10-10_94443", "message_text": "💎 <b>Burapha United vs Customs United</b>\n📍"}
        self.assertEqual(m.tip_pair(row), ("Burapha United", "Customs United"))
        self.assertEqual(m.tip_day(row), "2026-10-10")

    def test_bookmaker_builder_fixture_variants(self):
        for match in ("Arsenal v Leeds United", "Arsenal vs. Leeds United", "Arsenal - Leeds United", "Arsenal – Leeds United"):
            with self.subTest(match=match):
                self.assertEqual(m.tip_pair({"fixture": match}), ("Arsenal", "Leeds United"))
        self.assertIsNone(m.tip_pair({"match": "Paris-Saint Germain"}))

    def test_team_match(self):
        self.assertTrue(m.team_match("Arsenal", "Arsenal FC"))
        self.assertTrue(m.team_match("Wolverhampton", "Wolverhampton Wanderers"))
        self.assertTrue(m.team_match("Wolves", "Wolverhampton Wanderers"))
        self.assertTrue(m.team_match("Sao Luiz", "São Luiz"))
        self.assertFalse(m.team_match("Manchester United", "Manchester City"))
        # Do not confuse different clubs, their reserve/youth teams, or
        # generic one-word suffixes while backfilling real bookmaker tips.
        self.assertFalse(m.team_match("Paris FC", "Paris Saint-Germain"))
        self.assertFalse(m.team_match("United", "Manchester United"))
        self.assertFalse(m.team_match("Madrid", "Atletico Madrid"))
        self.assertFalse(m.team_match("Boca Juniors", "Boca Juniors de Cali"))
        self.assertFalse(m.team_match("Manchester United", "Manchester United U21"))
        self.assertFalse(m.team_match("Arsenal Women", "Arsenal"))
        self.assertTrue(m.team_match("Boca Juniors de Cali", "Boca Juniors Cali"))
        self.assertTrue(m.team_match("Real Madrid", "Real Madrid Club"))

    def test_result_backfill_ambiguous_event_ids_never_assign_wrong_score(self):
        wanted = [("Arsenal", "Leeds United", True)]
        match = {"home_team": "Arsenal FC", "away_team": "Leeds United",
                 "match_date": "2026-11-21", "status": "finished"}
        # Two different events with identical names: no reliable identity.
        rows = [dict(match, event_id="123", home_score=1, away_score=0),
                dict(match, event_id="456", home_score=0, away_score=1)]
        self.assertEqual(m.select_rows(rows, wanted), [])
        # Even one event ID cannot override contradictory scored fixtures.
        bad = [dict(match, event_id="123", home_score=1, away_score=0),
               dict(match, event_id="123", home_score=3, away_score=0)]
        self.assertEqual(m.select_rows(bad, wanted), [])
        # Identical duplicate payload rows must count as one observation,
        # preserving the half-time requirement of either pending tip.
        correct = dict(match, event_id="123", home_score=1, away_score=0)
        self.assertEqual(m.select_rows([correct, dict(correct)], wanted),
                         [(correct, True)])
        # Missing source event IDs cannot disambiguate duplicate score rows.
        self.assertEqual(m.select_rows([
            dict(match, home_score=1, away_score=0),
            dict(match, home_score=1, away_score=0)], wanted), [])

    def test_plan_and_select(self):
        tips = [{"tip_id": "over15_ht_2026-10-10_1", "market": "over15_ht", "message_text": "<b>Arsenal vs Leeds United</b>"}]
        p = m.plan(tips)
        self.assertEqual(set(p), {"2026-10-09", "2026-10-10", "2026-10-11"})
        rows = [{"home_team": "Arsenal", "away_team": "Leeds United"}, {"home_team": "Chelsea", "away_team": "Leeds United"}]
        sel = m.select_rows(rows, p["2026-10-10"])
        self.assertEqual(len(sel), 1)
        self.assertTrue(sel[0][1])

if __name__ == "__main__":
    unittest.main()


class QuotaTests(unittest.TestCase):
    def test_402_retries_then_throttled(self):
        class R:
            status_code = 402
            def raise_for_status(self):
                raise AssertionError("must not raise")
        calls = []
        orig_get, orig_sleep = m.requests.get, m.time.sleep
        m.requests.get = lambda *a, **k: calls.append(1) or R()
        m.time.sleep = lambda s: None
        try:
            with self.assertRaises(m.QuotaThrottled):
                m._get_retry("https://x/rest/v1/tips", {})
        finally:
            m.requests.get, m.time.sleep = orig_get, orig_sleep
        self.assertEqual(len(calls), 3)


class DeepWindowAndEspnTests(unittest.TestCase):
    def test_rotation_slot_advances_between_runs_on_the_same_day(self):
        from datetime import datetime, timezone
        days = [f"2026-09-{d:02d}" for d in range(1, 31)]
        a = m.rotation_slot(datetime(2026, 12, 4, 11, 32, tzinfo=timezone.utc))
        b = m.rotation_slot(datetime(2026, 12, 4, 13, 20, tzinfo=timezone.utc))
        self.assertNotEqual(m.rotate_days(days, 20, a), m.rotate_days(days, 20, b))

    def test_rotate_days_covers_all_without_starvation(self):
        days = [f"2026-09-{d:02d}" for d in range(1, 14)]
        seen = set()
        for ordinal in range(5):
            part = m.rotate_days(days, 4, ordinal)
            self.assertEqual(len(part), 4)
            seen.update(part)
        self.assertEqual(seen, set(days))
        self.assertEqual(m.rotate_days(days[:2], 8, 3), days[:2])
        self.assertEqual(m.rotate_days(days, 0, 1), [])

    def test_parse_espn_payload_only_completed_with_ids(self):
        def ev(eid, done, hs="2", as_="1"):
            return {"id": eid, "season": {"slug": "pol.1"}, "competitions": [{
                "id": eid, "status": {"type": {"completed": done}},
                "competitors": [
                    {"homeAway": "home", "score": hs, "team": {"displayName": "Pogoń Szczecin"}},
                    {"homeAway": "away", "score": as_, "team": {"displayName": "Wisła Płock"}}]}]}
        rows = m.parse_espn_payload({"events": [ev("1", True), ev("2", False), ev("3", True, hs=None)]}, "2026-09-07")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["source"], r["event_id"], r["home_score"], r["away_score"]), ("espn", "1", 2, 1))
        self.assertNotIn("ht_home", r)  # ESPN scoreboard has no reliable HT: never invent one
        self.assertEqual(len(m.select_rows(rows, [("Pogon Szczecin", "Wisla Plock", False)])), 1)

    def test_halftime_only_fetched_for_fotmob_ids(self):
        """A foreign event id must never be looked up as a FotMob match id."""
        calls = []
        saved = []
        apif_row = {"source": "apifootball", "event_id": "999", "match_date": "2026-09-07",
                    "home_team": "Arsenal", "away_team": "Leeds United", "home_score": 1,
                    "away_score": 0, "ht_home": 1, "ht_away": 0, "status": "finished"}
        espn_row = {"source": "espn", "event_id": "777", "match_date": "2026-09-08",
                    "home_team": "Chelsea", "away_team": "Fulham", "home_score": 2,
                    "away_score": 2, "status": "finished"}
        tips = [{"tip_id": "over15_ht_2026-09-07_1", "market": "over15_ht", "match": "Arsenal vs Leeds United", "date": "2026-09-07"},
                {"tip_id": "btts_ht_2026-09-08_2", "market": "btts_ht", "match": "Chelsea vs Fulham", "date": "2026-09-08"}]
        patches = {
            (m, "SB"): "https://x", (m, "SK"): "k",
            (m, "pending_tips"): lambda *a, **k: tips if not a else [],
            (m.fr, "_fetch_json"): lambda *a, **k: None,
            (m.fr, "fetch_halftime"): lambda eid: calls.append(eid) or (0, 0),
            (m.fr, "persist"): lambda rows: saved.extend(rows) or len(rows),
            (m.apif, "fetch_day"): lambda day, transport: [apif_row] if day == "2026-09-07" else [],
            (m, "espn_day"): lambda day: [espn_row] if day == "2026-09-08" else [],
            (m, "stored_day"): lambda table, day: [],  # no Supabase requests in this offline test
            (m.time, "sleep"): lambda s: None,
            (m.requests, "post"): lambda *a, **k: None,
            (m, "APIF_LOOKBACK_DAYS"): 10000, (m, "RAPID_MAX_DAYS"): 0,
        }
        orig = {k: getattr(*k) for k in patches}
        try:
            for (mod, name), val in patches.items():
                setattr(mod, name, val)
            stats = m.run()
        finally:
            for (mod, name), val in orig.items():
                setattr(mod, name, val)
        self.assertEqual(calls, [])
        by_src = {r["source"]: r for r in saved}
        self.assertEqual((by_src["apifootball"]["ht_home"], by_src["apifootball"]["ht_away"]), (1, 0))
        self.assertNotIn("ht_home", by_src["espn"])
        self.assertGreaterEqual(stats.get("espn", 0), 1)


if __name__ == "__main__":
    unittest.main()


def test_free_espn_priority_preserves_paid_halftime_and_native_rows(monkeypatch):
    from datetime import datetime, timedelta, timezone
    day=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
    base={'match_date':day,'home_team':'Arsenal','away_team':'Leeds United','home_score':2,'away_score':1,'status':'finished'}
    espn={**base,'source':'espn','event_id':'E7'}
    paid={**base,'source':'apifootball','event_id':'A7','ht_home':0,'ht_away':0}
    cases=[
        ([False],[espn],[paid],['espn'],[espn]),
        ([True],[espn],[paid],['espn','apif'],[paid]),
        ([True],[espn],[],['espn','apif'],[espn]),
        ([True],[{**espn,'ht_home':0,'ht_away':0}],[paid],['espn'],[{**espn,'ht_home':0,'ht_away':0}]),
        ([False],[espn,{**espn,'event_id':'E8'}],[paid],['espn','apif'],[paid]),
        ([False,True],[espn],[paid],['espn','apif'],[paid]),
        ([True],[{**espn,'ht_home':False,'ht_away':0}],[paid],['espn','apif'],[paid]),
        ([True],[{**espn,'ht_home':False,'ht_away':0}],[],['espn','apif'],[espn]),
        ([True],[{**espn,'home_score':3}],[paid],['espn','apif'],[]),
    ]
    monkeypatch.setattr(m,'SB','https://offline.invalid'); monkeypatch.setattr(m,'SK','offline')
    monkeypatch.setenv('API_FOOTBALL_KEYS','offline')
    monkeypatch.setattr(m,'APIF_MAX_DAYS',4); monkeypatch.setattr(m,'APIF_LOOKBACK_DAYS',2)
    monkeypatch.setattr(m,'ESPN_FALLBACK',True); monkeypatch.setattr(m,'RAPID_MAX_DAYS',0)
    monkeypatch.setattr(m,'DEEP_MAX_DAYS',0)
    monkeypatch.setattr(m.fr,'_fetch_json',lambda *a,**k:None)
    monkeypatch.setattr(m,'stored_day',lambda *a:[])
    monkeypatch.setattr(m.time,'sleep',lambda *a:None)
    monkeypatch.setattr(m.requests,'get',lambda *a,**k: (_ for _ in ()).throw(AssertionError('network forbidden')))
    monkeypatch.setattr(m.requests,'post',lambda *a,**k:None)
    monkeypatch.setattr(m.fr,'fetch_halftime',lambda *a: (_ for _ in ()).throw(AssertionError('foreign source halftime lookup')))
    for needs,free,alt,expected_order,expected_saved in cases:
        order=[]; saved=[]
        tip={'market':'btts_ht' if any(needs) else 'btts','match':'Arsenal vs Leeds United','date':day}
        monkeypatch.setattr(m,'pending_tips',lambda *a,**k:[tip])
        monkeypatch.setattr(m,'plan',lambda *a:{day:[('Arsenal','Leeds United',need) for need in needs]})
        monkeypatch.setattr(m,'espn_day',lambda d: order.append('espn') or free)
        monkeypatch.setattr(m.apif,'fetch_day',lambda d,t: order.append('apif') or alt)
        monkeypatch.setattr(m.fr,'persist',lambda rows:saved.extend(rows) or len(rows))
        result=m.run()
        assert order==expected_order
        assert saved==expected_saved
        assert result['saved']==len(expected_saved)

def test_conflict_held_even_when_rapid_called_for_other_pair(monkeypatch):
    from datetime import datetime, timedelta, timezone
    day=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
    def row(src, eid, h, a, hs, aw):
        return dict(source=src,event_id=eid,match_date=day,home_team=h,away_team=a,
                    home_score=hs,away_score=aw,status='finished')
    bad_espn=row('espn','E1','Arsenal','Leeds United',2,1)
    bad_apif={**row('apifootball','A1','Arsenal','Leeds United',1,1),'ht_home':0,'ht_away':0}
    bad_rapid=row('rapidapi','R1','Arsenal','Leeds United',2,1)
    good_rapid=row('rapidapi','R2','Chelsea','Fulham',3,1)
    tips=[{'market':'btts_ht','match':'Arsenal vs Leeds United','date':day},
          {'market':'over25','match':'Chelsea vs Fulham','date':day}]
    saved=[]; rapid_days=[]
    for name,val in dict(SB='https://offline.invalid',SK='offline',APIF_MAX_DAYS=3,
                         APIF_LOOKBACK_DAYS=2,ESPN_FALLBACK=True,RAPID_MAX_DAYS=1,
                         DEEP_MAX_DAYS=0).items():
        monkeypatch.setattr(m,name,val)
    monkeypatch.setenv('API_FOOTBALL_KEYS','offline')
    monkeypatch.setattr(m,'pending_tips',lambda *a,**k:tips)
    monkeypatch.setattr(m,'plan',lambda *a:{day:[('Arsenal','Leeds United',True),('Chelsea','Fulham',False)]})
    monkeypatch.setattr(m.fr,'_fetch_json',lambda *a,**k:None)
    monkeypatch.setattr(m,'stored_day',lambda *a:[])
    monkeypatch.setattr(m.time,'sleep',lambda *a:None)
    monkeypatch.setattr(m.requests,'post',lambda *a,**k:None)
    monkeypatch.setattr(m,'espn_day',lambda _: [bad_espn])
    monkeypatch.setattr(m.apif,'fetch_day',lambda *a:[bad_apif])
    monkeypatch.setattr(m.rapid,'fetch_day',lambda d:rapid_days.append(d) or [bad_rapid,good_rapid])
    monkeypatch.setattr(m.fr,'persist',lambda rows:saved.extend(rows) or len(rows))
    result=m.run()
    assert rapid_days==[day]
    assert saved==[good_rapid]
    assert result['espn_apif_conflict_held']==1


def test_rapid_conflict_window_with_real_plan_and_exact_fetch_day(monkeypatch):
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc).date()
    def iso(offset):
        return (now + timedelta(days=offset)).isoformat()
    def row(src, eid, day, h, a, hs, aw):
        return dict(source=src,event_id=eid,match_date=day,home_team=h,away_team=a,
                    home_score=hs,away_score=aw,status="finished")
    def forbidden(*a, **k):
        raise AssertionError("offline network forbidden")
    for name,val in dict(SB="https://offline.invalid",SK="offline",APIF_MAX_DAYS=10,
                         APIF_LOOKBACK_DAYS=5,ESPN_FALLBACK=True,RAPID_MAX_DAYS=1,
                         DEEP_MAX_DAYS=0).items():
        monkeypatch.setattr(m,name,val)
    monkeypatch.setenv("API_FOOTBALL_KEYS","offline")
    monkeypatch.setattr(m.fr,"_fetch_json",lambda *a,**k:None)
    monkeypatch.setattr(m,"stored_day",lambda *a:[])
    monkeypatch.setattr(m.time,"sleep",lambda *a:None)
    monkeypatch.setattr(m.requests,"get",forbidden)
    monkeypatch.setattr(m.requests,"post",lambda *a,**k:None)
    monkeypatch.setattr(m.fr,"fetch_halftime",forbidden)

    # D-1, D, D+1 are all in the actual plan() window for each pending tip.
    for conflict_offset in (-3,-2,-1):
        tip_day = iso(-2)
        conflict_day = iso(conflict_offset)
        tips = [
            {"market":"btts_ht","match":"Arsenal vs Leeds United","date":tip_day},
            {"market":"over25","match":"Chelsea vs Fulham","date":tip_day},
            {"market":"over25","match":"Everton vs Liverpool","date":tip_day},
        ]
        saved, rapid_days = [], []
        bad_espn = row("espn","E1",conflict_day,"Arsenal","Leeds United",2,1)
        bad_apif = {**row("apifootball","A1",conflict_day,"Arsenal","Leeds United",1,1),
                    "ht_home":0,"ht_away":0}
        bad_rapid = row("rapidapi","R1",tip_day,"Arsenal","Leeds United",2,1)
        good_rapid = row("rapidapi","R2",tip_day,"Chelsea","Fulham",3,1)
        # A returned row may not be admitted under a different fetch-day label.
        mislabeled = row("rapidapi","R3",iso(-1),"Everton","Liverpool",3,1)
        monkeypatch.setattr(m,"pending_tips",lambda *a,**k:tips)
        monkeypatch.setattr(m,"espn_day",lambda d: [bad_espn] if d==conflict_day else [])
        monkeypatch.setattr(m.apif,"fetch_day",lambda d,t: [bad_apif] if d==conflict_day else [])
        monkeypatch.setattr(m.rapid,"fetch_day",lambda d:rapid_days.append(d) or [bad_rapid,good_rapid,mislabeled])
        monkeypatch.setattr(m.fr,"persist",lambda rows:saved.extend(rows) or len(rows))
        result=m.run()
        assert rapid_days==[tip_day]
        assert saved==[good_rapid]
        assert result["espn_apif_conflict_held"]==1

    # Same clubs on an independent date outside the conflicting D±1 window
    # are not held. Only that date may use the existing Rapid slot.
    tip_day, conflict_day, other_day = iso(-3), iso(-4), iso(-1)
    tips=[
        {"market":"btts_ht","match":"Arsenal vs Leeds United","date":tip_day},
        {"market":"over25","match":"Arsenal vs Leeds United","date":other_day},
    ]
    bad_espn=row("espn","E1",conflict_day,"Arsenal","Leeds United",2,1)
    bad_apif={**row("apifootball","A1",conflict_day,"Arsenal","Leeds United",1,1),
              "ht_home":0,"ht_away":0}
    unrelated=row("rapidapi","R4",other_day,"Arsenal","Leeds United",4,1)
    saved, rapid_days=[],[]
    monkeypatch.setattr(m,"pending_tips",lambda *a,**k:tips)
    monkeypatch.setattr(m,"espn_day",lambda d: [bad_espn] if d==conflict_day else [])
    monkeypatch.setattr(m.apif,"fetch_day",lambda d,t: [bad_apif] if d==conflict_day else [])
    monkeypatch.setattr(m.rapid,"fetch_day",lambda d:rapid_days.append(d) or [unrelated])
    monkeypatch.setattr(m.fr,"persist",lambda rows:saved.extend(rows) or len(rows))
    result=m.run()
    assert rapid_days==[other_day]
    assert saved==[unrelated]
    assert result["espn_apif_conflict_held"]==1
