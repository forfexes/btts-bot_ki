import netrattler_apifootball_players as a

FX = {"fixture": {"id": 5, "date": "2026-10-21T19:00:00+00:00", "status": {"short": "FT"}}, "league": {"id": 2}}
RESP = [{"team": {"name": "Bayern"}, "players": [
    {"player": {"id": 1, "name": "A"}, "statistics": [{"games": {"minutes": 90, "position": "M"}, "shots": {"total": 2, "on": 1},
     "fouls": {"drawn": 3, "committed": None}, "cards": {"yellow": 1, "red": 0}, "tackles": {"total": 4}, "passes": {"total": 30}}]},
    {"player": {"id": 2, "name": "Bench"}, "statistics": [{"games": {"minutes": None}}]}]}]


def test_parse():
    r = a.parse_players(RESP, FX)
    assert len(r) == 1 and r[0]["fouls_drawn"] == 3 and r[0]["fouls_committed"] is None and r[0]["yellow"] == 1
    assert r[0]["tackles"] == 4 and r[0]["passes"] == 30
    assert r[0]["match_date"] == "2026-10-21"


def test_pick_priority_and_known():
    mk = lambda i, l, s="FT": {"fixture": {"id": i, "status": {"short": s}}, "league": {"id": l}}
    got = a.pick_fixtures([mk(1, 999), mk(2, 39), mk(3, 2, "NS"), mk(4, 140)], {4}, 5)
    assert [x["fixture"]["id"] for x in got] == [2, 1]


def test_pick_known_fixture_ids_from_supabase_strings():
    # Supabase JSON can return fixture IDs as strings while API-Football uses ints.
    fixtures = [{"fixture": {"id": 5, "status": {"short": "FT"}}, "league": {"id": 2}}]
    assert a.pick_fixtures(fixtures, {"5"}, 10) == []
    assert a.pick_fixtures(fixtures, {5}, 10) == []


def test_post_with_retry_recovers_from_503(monkeypatch):
    import netrattler_apifootball_players as m

    class R:
        def __init__(self, c): self.status_code = c

    calls = []
    seq = [503, 503, 201]
    monkeypatch.setattr(m.requests, "post", lambda *a, **k: (calls.append(1), R(seq[len(calls) - 1]))[1])
    import time; monkeypatch.setattr(time, "sleep", lambda s: None)
    assert m.post_with_retry("u", [], {}).status_code == 201 and len(calls) == 3


def test_http_429_counts_as_rate_limit():
    import netrattler_apifootball_players as m
    assert m.is_rate_limited(RuntimeError("API-Football HTTP 429"))
    assert m.is_rate_limited(RuntimeError("provider error (fields: rateLimit)"))
    assert not m.is_rate_limited(RuntimeError("API-Football HTTP 500"))


def test_daily_quota_is_graceful_stop_not_crash(monkeypatch):
    import netrattler_apifootball_players as m
    err = RuntimeError("API-Football provider error (account, quota or request; fields: requests); check provider dashboard")
    assert m.is_quota_exhausted(err)
    assert not m.is_quota_exhausted(RuntimeError("provider error (fields: token)"))
    monkeypatch.setattr(m, "KEYS", ["k"]); monkeypatch.setattr(m, "SB", "https://sb"); monkeypatch.setattr(m, "SK", "x")
    monkeypatch.setattr(m, "db_paused", lambda: False)
    monkeypatch.setattr(m, "checked_response", lambda r: (_ for _ in ()).throw(err))
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: None)
    assert m.run() == 0


def test_suspended_account_is_reported_not_crashed(monkeypatch, capsys):
    """Gesperrtes Konto: Lauf endet sauber, mit Warnung und Diagnosezeile, ohne weitere Anfragen."""
    import netrattler_apifootball_players as m

    class R:
        ok = True

        def json(self):
            return {"errors": {"access": "Your account is suspended"}, "response": []}

    gets, posts = [], []
    monkeypatch.setattr(m, "KEYS", ["k1", "k2"])
    monkeypatch.setattr(m, "SB", "https://sb.invalid")
    monkeypatch.setattr(m, "SK", "x")
    monkeypatch.setattr(m, "db_paused", lambda: False)
    monkeypatch.setattr(m.requests, "get", lambda *a, **k: gets.append(a) or R())
    monkeypatch.setattr(m.requests, "post", lambda url, **k: posts.append((url, k["json"])))
    assert m.run() == 0
    assert len(gets) == 1
    assert posts[0][0].endswith("/netrattler_card_diag")
    assert posts[0][1]["info"]["skipped"] == "account_suspended"
    assert "::warning::" in capsys.readouterr().out


# Actual daily importer identity guards; all provider and DB calls are mocked.
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch


class DailyIdentityTests(unittest.TestCase):
    def setUp(self):
        self.day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()

    def fixture(self, fid=5, home=10, away=20, day=None):
        return {"fixture":{"id":fid,"date":f"{day or self.day}T19:00:00+00:00","status":{"short":"FT"}},
                "league":{"id":39},"teams":{"home":{"id":home,"name":"Home"},"away":{"id":away,"name":"Away"}}}

    def block(self, tid):
        return {"team":{"id":tid,"name":"Provider alias"},
                "players":[{"player":{"id":tid*100+i,"name":f"Player {i}"},
                            "statistics":[{"games":{"minutes":90}, "shots":{"total":0,"on":None}}]}
                           for i in range(11)]}

    def blocks(self, home=10, away=20):
        return [self.block(home), self.block(away)]

    def test_daily_dedup_and_conflicting_fixture_identity(self):
        fx = self.fixture(1)
        conflict, contradictory = self.fixture(2), self.fixture(2, away=30)
        bad = [self.fixture(3,day="2025-01-01"), self.fixture(4,home=10,away=10), self.fixture(True),
               dict(self.fixture(6), league={"id":False})]
        status = self.fixture(7)
        status["fixture"]["status"]["short"] = "NS"
        # A contradictory unfinished copy must invalidate the otherwise valid fixture ID 7.
        self.assertEqual([x["fixture"]["id"] for x in a.verified_daily_fixtures(
            [fx, deepcopy(fx), conflict, contradictory, *bad, self.fixture(7), status], self.day)], [1])

    def test_positive_minutes_native_ids_both_sides_and_zero_unknown(self):
        fx = self.fixture()
        payload = self.blocks()
        payload[0]["players"].append({"player":{"id":9999,"name":"Bench"},
                                      "statistics":[{"games":{"minutes":None}}]})
        # One invalid numeric measurement must stay unknown, not invalidate the valid player.
        payload[0]["players"][0]["statistics"][0]["fouls"] = {"committed":-1,"drawn":float("nan")}
        rows = a.verified_daily_player_rows(payload, fx, self.day)
        self.assertEqual(len(rows),22)
        self.assertEqual(len({r["player_id"] for r in rows}),22)
        self.assertTrue(all(r["shots"] == 0 and r["shots_on"] is None for r in rows))
        self.assertEqual({r["team"] for r in rows}, {"Home","Away"})
        self.assertTrue(all(r["fouls_committed"] is None and r["fouls_drawn"] is None for r in rows))

    def test_invalid_partial_foreign_duplicate_and_ambiguous_blocks(self):
        fx = self.fixture()
        self.assertEqual(a.verified_daily_player_rows(self.blocks()[:1],fx,self.day),[])
        p = self.blocks(); p[1]["players"].pop()
        self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])
        p = self.blocks(); p[0]["team"]["id"] = 30
        self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])
        p = self.blocks(); p[1]["players"][0]["player"]["id"] = p[0]["players"][0]["player"]["id"]
        self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])
        p = self.blocks(); p[0]["players"][0]["statistics"].append({"games":{"minutes":30}})
        self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])
        for invalid in (-1, True, 1.5, float("inf")):
            with self.subTest(minutes=invalid):
                p = self.blocks(); p[0]["players"][0]["statistics"][0]["games"]["minutes"]=invalid
                self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])
        # Even extra players with contradictory positive stats and unknown minutes block the fixture.
        p = self.blocks(); p[0]["players"].append({"player":{"id":9999,"name":"Ambiguous"},
              "statistics":[{"games":{"minutes":None},"shots":{"total":1}}]})
        self.assertEqual(a.verified_daily_player_rows(p,fx,self.day),[])

    def test_echoed_fixture_conflict_and_response_count_do_not_fetch_again(self):
        for params, results in (({"fixture":"11"},2), ({"fixture":"5"},3), ({"fixture":True},2)):
            with patch.object(a.requests,"get",return_value=Mock(ok=True,json=lambda:{"response":self.blocks(),"parameters":params,"results":results})) as fetch:
                self.assertEqual(a.fetch_players({},5),[])
                fetch.assert_called_once()

    def test_actual_daily_run_only_writes_verified_fixture_once(self):
        good = self.fixture(1)
        partial = self.fixture(2)
        known = self.fixture(3)
        conflict = self.fixture(4)
        fixtures = [good, deepcopy(good), partial, known, conflict, self.fixture(4,away=33),
                    self.fixture(5,day="2025-01-01")]
        seen = []
        def get(url, **kwargs):
            if url.endswith("/fixtures"):
                self.assertEqual(kwargs["params"], {"date":self.day,"timezone":"UTC"})
                return Mock(ok=True,json=lambda:{"response":fixtures})
            if url.endswith("/rest/v1/apif_player_match"):
                self.assertEqual(kwargs["params"]["fixture_id"], "in.(1,2,3)")
                self.assertEqual(kwargs["params"]["select"], "fixture_id,player_id")
                return Mock(status_code=200,headers={},json=lambda:[{"fixture_id":3,"player_id":333}])
            fid = kwargs["params"]["fixture"]
            seen.append(fid)
            blocks = self.blocks() if fid==1 else self.blocks()[:1]
            return Mock(ok=True,json=lambda:{"response":blocks,"parameters":{"fixture":str(fid)},"results":len(blocks)})
        with patch.multiple(a,KEYS=["fake"],SB="https://example.invalid",SK="fake",MAX_REQ=100), \
             patch.object(a,"db_paused",return_value=False), patch.object(a.requests,"get",side_effect=get) as transport, \
             patch.object(a,"post_with_retry",return_value=Mock(status_code=201)) as write, patch("builtins.print") as output:
            self.assertEqual(a.run(),22)
        self.assertEqual(seen,[1,2])
        self.assertEqual(transport.call_count,4)
        write.assert_called_once()
        self.assertEqual(write.call_args.args[2]["Prefer"], "resolution=ignore-duplicates,return=minimal")
        rows=write.call_args.args[1]
        self.assertEqual(len(rows),22)
        self.assertTrue(all(r["fixture_id"]==1 for r in rows))
        self.assertIn("historical completeness unverified",str(output.call_args_list))
        self.assertIn("incomplete or invalid player blocks",str(output.call_args_list))



    def test_rejection_categories_preserve_existing_eligibility(self):
        fx = self.fixture()
        cases = [
            ([], "empty_response"), (self.blocks()[:1], "team_block_count"),
            (None, "response_shape"), ([None, self.blocks()[1]], "team_block_shape"),
        ]
        p = self.blocks(); p[0]["team"]["id"] = 30
        cases.append((p, "team_identity"))
        p = self.blocks(); p[0]["players"] = None
        cases.append((p, "player_block_shape"))
        p = self.blocks(); p[0]["players"][0] = None
        cases.append((p, "player_row_shape"))
        p = self.blocks(); p[0]["players"][0]["player"]["name"] = ""
        cases.append((p, "player_identity_or_statistics_shape"))
        p = self.blocks(); del p[0]["players"][0]["statistics"][0]["games"]["minutes"]
        cases.append((p, "participation_missing"))
        p = self.blocks(); p[0]["players"][0]["statistics"][0]["games"]["minutes"] = -1
        cases.append((p, "participation_invalid"))
        p = self.blocks(); p[0]["players"][0]["statistics"][0]["shots"] = 1
        cases.append((p, "metric_group_shape"))
        p = self.blocks(); p[0]["players"].pop()
        cases.append((p, "positive_minutes_below_eleven"))
        p = self.blocks(); p[0]["players"][0]["statistics"][0].update(
            games={"minutes": None}, shots={"total": 1})
        cases.append((p, "participation_stat_conflict"))
        for payload, expected in cases:
            with self.subTest(reason=expected):
                reason = []
                self.assertEqual(a.verified_daily_player_rows(payload, fx, self.day, rejection=reason), [])
                self.assertEqual(reason, [expected])
        reason = []
        self.assertEqual(len(a.verified_daily_player_rows(self.blocks(), fx, self.day, rejection=reason)), 22)
        self.assertEqual(reason, [])

    def test_envelope_rejection_is_not_reclassified_as_empty(self):
        for params, results, expected in (
            ({"fixture":"11"}, 2, "envelope_fixture_mismatch"),
            ({"fixture":"5"}, 3, "envelope_result_count_mismatch"),
        ):
            with patch.object(a.requests, "get", return_value=Mock(ok=True, json=lambda: {
                    "response": self.blocks(), "parameters": params, "results": results})) as get:
                reason = []
                payload = a.fetch_players({}, 5, rejection=reason)
                self.assertEqual(a.verified_daily_player_rows(payload, self.fixture(), self.day,
                                                             rejection=reason), [])
                self.assertEqual(reason, [expected])
                get.assert_called_once()

    def test_zero_selected_import_is_explicitly_unverified_without_extra_calls(self):
        fixtures = [self.fixture(1), self.fixture(2)]
        def get(url, **kwargs):
            if url.endswith("/fixtures"):
                return Mock(ok=True, json=lambda: {"response": fixtures})
            if url.endswith("/rest/v1/apif_player_match"):
                return Mock(status_code=200, headers={}, json=lambda: [])
            fid = kwargs["params"]["fixture"]
            blocks = [] if fid == 1 else self.blocks()[:1]
            return Mock(ok=True, json=lambda: {"response": blocks, "parameters": {"fixture": fid},
                                              "results": len(blocks)})
        with patch.multiple(a, KEYS=["fake"], SB="https://example.invalid", SK="fake", MAX_REQ=100), \
             patch.dict(a.os.environ, {"APIF_REPAIR_RECENT_SHOTS": "0"}), \
             patch.object(a, "db_paused", return_value=False), \
             patch.object(a.requests, "get", side_effect=get) as transport, \
             patch.object(a, "post_with_retry") as write, patch("builtins.print") as output:
            self.assertEqual(a.run(), 0)
        self.assertEqual(transport.call_count, 4)
        write.assert_not_called()
        messages = str(output.call_args_list)
        self.assertIn("empty_response=1", messages)
        self.assertIn("team_block_count=1", messages)
        self.assertIn("zero valid rows; data availability not verified", messages)

class ExistingMarkerInventoryTests(unittest.TestCase):
    def page(self, rows, status=200, content_range=None):
        headers = {} if content_range is None else {"Content-Range": content_range}
        return Mock(status_code=status,headers=headers,json=lambda:rows)

    def test_1000_row_cap_paginates_and_marks_all_fixtures(self):
        # 50 real fixture IDs * 22 player IDs exceeds the old silent 1000-row cap.
        rows=[{"fixture_id":fixture,"player_id":player} for fixture in range(1,51) for player in range(1,23)]
        with patch.object(a.requests,"get",side_effect=[
                self.page(rows[:1000],206,"0-999/*"),self.page(rows[1000:],200,"1000-1099/*")]) as get:
            self.assertEqual(a.fetch_known_fixture_ids(list(range(1,51))),set(range(1,51)))
        self.assertEqual(get.call_count,2)
        for i,call in enumerate(get.call_args_list):
            params=call.kwargs["params"]
            self.assertEqual(params["offset"],1000*i)
            self.assertEqual(params["order"],"fixture_id.asc,player_id.asc")
            self.assertEqual(params["select"],"fixture_id,player_id")

    def test_short_partial_unknown_total_is_not_exhaustion(self):
        with patch.object(a.requests,"get",side_effect=[
                self.page([{"fixture_id":1,"player_id":1}],206,"0-0/*"),
                self.page([{"fixture_id":2,"player_id":1}],200,"1-1/*")]) as get:
            self.assertEqual(a.fetch_known_fixture_ids([1,2]),{1,2})
            self.assertEqual(get.call_args_list[1].kwargs["params"]["offset"],1)

    def test_empty_and_chunked_ids_no_request_storm(self):
        with patch.object(a.requests,"get",return_value=self.page([])) as get:
            self.assertEqual(a.fetch_known_fixture_ids([]),set())
            get.assert_not_called()
            self.assertEqual(a.fetch_known_fixture_ids(list(range(1,102))),set())
        self.assertEqual(get.call_count,2)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["fixture_id"].count(","),99)
        self.assertEqual(get.call_args_list[1].kwargs["params"]["fixture_id"],"in.(101)")

    def test_invalid_denied_or_truncated_marker_inventory_refuses_partial(self):
        cases=[
            [self.page([],402)],
            [self.page({"error":"bad"})],
            [self.page([{"fixture_id":10,"player_id":None}])],
            [self.page([{"fixture_id":99,"player_id":1}])],
            [self.page([{"fixture_id":10,"player_id":2},{"fixture_id":10,"player_id":1}])],
            [self.page([{"fixture_id":10,"player_id":1}])] * 2,
            [self.page([{"fixture_id":10,"player_id":1}],206,"5-5/*")],
        ]
        for pages in cases:
            with self.subTest(pages=pages), patch.object(a.requests,"get",side_effect=pages), patch.object(a,"MARKER_PAGE",1):
                with self.assertRaises(a.MarkerInventoryError):
                    a.fetch_known_fixture_ids([10])
        with patch.object(a.requests,"get",return_value=self.page([{"fixture_id":10,"player_id":1}])) as get, \
             patch.object(a,"MARKER_PAGE",1),patch.object(a,"MARKER_MAX_PAGES",1):
            with self.assertRaises(a.MarkerInventoryError):
                a.fetch_known_fixture_ids([10])
            get.assert_called_once()

    def test_marker_denial_aborts_before_any_detail_or_write(self):
        day=(datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
        fx={"fixture":{"id":10,"date":day+"T19:00:00+00:00","status":{"short":"FT"}},
            "league":{"id":39},"teams":{"home":{"id":10,"name":"Home"},"away":{"id":20,"name":"Away"}}}
        with patch.multiple(a,KEYS=["mock"],SB="https://example.invalid",SK="fake"), patch.object(a,"db_paused",return_value=False), \
             patch.object(a.requests,"get",side_effect=[Mock(ok=True,json=lambda:{"response":[fx]}),self.page([],402)]) as get, \
             patch.object(a,"fetch_players") as details,patch.object(a,"post_with_retry") as write:
            with self.assertRaises(a.MarkerInventoryError):
                a.run()
        self.assertEqual(get.call_count,2)
        details.assert_not_called()
        write.assert_not_called()


class CapacityPreflightTests(unittest.TestCase):
    def test_hard_capacity_write_failure_is_not_retried(self):
        with patch.object(a.requests,"post",return_value=Mock(status_code=503,json=lambda:{"code":"53100"})) as post, patch.object(a.time,"sleep") as sleep:
            self.assertEqual(a.post_with_retry("https://example.invalid",[],{}).status_code,503)
            post.assert_called_once()
            sleep.assert_not_called()

    def test_denial_or_unknown_capacity_never_calls_provider(self):
        statuses=(401,402,403,429,500,404)
        for code in statuses:
            with self.subTest(code=code),patch.multiple(a,KEYS=["fake"],SB="https://example.invalid",SK="fake"), \
                 patch.object(a.requests,"post",return_value=Mock(status_code=code,json=lambda:{"code":"OTHER"})) as post, \
                 patch.object(a.requests,"get") as get, patch("builtins.print"):
                self.assertEqual(a.run(),0)
                post.assert_called_once()
                get.assert_not_called()
        for value in (None,True,float("nan"),-1):
            with patch.object(a.requests,"post",return_value=Mock(status_code=200,json=lambda:{"mb":value})), patch("builtins.print"):
                self.assertTrue(a.db_paused())

    def test_only_explicit_legacy_rpc_missing_fallback_and_real_capacity(self):
        for code in ("PGRST202","42883"):
            with patch.object(a.requests,"post",return_value=Mock(status_code=404,json=lambda:{"code":code})),patch("builtins.print"):
                self.assertFalse(a.db_paused())
        for size,expected in ((100,False),(a.BULK_PAUSE_MB,True)):
            with patch.object(a.requests,"post",return_value=Mock(status_code=200,json=lambda:{"mb":size})),patch("builtins.print"):
                self.assertEqual(a.db_paused(),expected)


class RecentShotRepairTests(unittest.TestCase):
    fixture = DailyIdentityTests.fixture
    block = DailyIdentityTests.block
    blocks = DailyIdentityTests.blocks
    setUp = DailyIdentityTests.setUp
    def stored(self, pid=1000, shots=None, **extra):
        return dict(fixture_id=5, player_id=pid, league_id=39, match_date=self.day,
                    team="Home", minutes=90, shots_on=0, shots=shots, **extra)

    def envelope(self, rows, key, val, **extra):
        body={"response": rows,"parameters":{key:str(val)},"results":len(rows),
              "paging":{"current":1,"total":1}}
        body.update(extra)
        return Mock(ok=True, json=lambda:body)

    def responses(self, stored, blocks=None, fixture=None):
        blocks=blocks if blocks is not None else self.blocks()
        for b in blocks:
            for p in b["players"]:
                s=p["statistics"][0]
                if s.get("shots",{}).get("on") is None:
                    s["shots"]["on"]=0
        return [Mock(status_code=200,json=lambda:stored),
                self.envelope([fixture or self.fixture()],"id",5),
                self.envelope(blocks,"fixture",5)]

    def invoke(self, responses, patch_result, budget=10):
        quota=[budget]
        with patch.multiple(a,SB="https://example.invalid",SK="fake"), \
             patch.object(a,"repair_scan_windows",return_value=[(self.day,self.day)]), \
             patch.object(a.requests,"get",side_effect=responses) as get, \
             patch.object(a.requests,"patch",return_value=patch_result) as write:
            count=a.repair_recent_shots({},datetime.now(timezone.utc).date(),quota)
        return count,get,write,quota

    def test_only_exact_explicit_zero_and_returned_row_counts(self):
        row=self.stored()
        count,get,write,quota=self.invoke(self.responses([row]),Mock(status_code=200,json=lambda:[dict(row,shots=0)]))
        self.assertEqual((count,get.call_count,quota),(1,3,[8]))
        write.assert_called_once()
        self.assertEqual(write.call_args.kwargs["json"],{"shots":0})
        self.assertEqual(write.call_args.kwargs["params"],{
            "fixture_id":"eq.5","player_id":"eq.1000","league_id":"eq.39","match_date":"eq."+self.day,
            "team":"eq.Home","minutes":"eq.90","shots_on":"eq.0","shots":"is.null","select":a.SHOT_REPAIR_FIELDS})
        self.assertEqual(write.call_args.kwargs["headers"]["Prefer"],"return=representation")
        self.assertEqual(get.call_args_list[0].kwargs["params"]["limit"],a.SHOT_REPAIR_SCAN)

    def test_unknown_not_inferred_from_sot_and_identity_conflicts_never_write(self):
        for bad in ("unknown","negative","sot","minutes","team","league","partial","foreign","echo"):
            with self.subTest(bad=bad):
                row=self.stored(); payload=self.blocks(); fx=self.fixture()
                stats=payload[0]["players"][0]["statistics"][0]
                if bad=="unknown": stats["shots"]["total"]=None
                if bad=="negative": stats["shots"]["total"]=-1
                if bad=="sot": stats["shots"]["on"]=1
                if bad=="minutes": stats["games"]["minutes"]=89
                if bad=="team": row["team"]="Other"
                if bad=="league": fx["league"]["id"]=40
                if bad=="partial": payload[1]["players"].pop()
                if bad=="foreign": payload[0]["players"][0]["player"]["id"]=99
                responses=self.responses([row],payload,fx)
                if bad=="echo": responses[-1]=self.envelope(payload,"fixture",6)
                count,get,write,quota=self.invoke(responses,Mock())
                self.assertEqual(count,0)
                write.assert_not_called()

    def test_lost_race_and_ambiguous_readback_stops_without_retry(self):
        row=self.stored()
        for returned in ([], [{"fixture_id":5,"shots":0}], [dict(row,shots=1)]):
            count,get,write,quota=self.invoke(self.responses([row]),Mock(status_code=200,json=lambda:returned))
            self.assertEqual(count,0)
            write.assert_called_once()

    def test_quota_and_denial_no_provider_or_patch(self):
        count,get,write,quota=self.invoke([],Mock(),budget=1)
        self.assertEqual((count,quota),(0,[1]))
        get.assert_not_called(); write.assert_not_called()
        count,get,write,quota=self.invoke([Mock(status_code=402)],Mock())
        self.assertEqual(count,0); get.assert_called_once(); write.assert_not_called()
        count,get,write,quota=self.invoke(self.responses([self.stored(shots=1)]),Mock())
        self.assertEqual(count,0); get.assert_called_once(); write.assert_not_called()

    def test_patch_attempt_cap_counts_empty_race_results(self):
        with patch.object(a,"SHOT_REPAIR_ROWS",1):
            count,get,write,quota=self.invoke(self.responses([self.stored(),self.stored(pid=1001)]),
                                              Mock(status_code=200,json=lambda:[]))
        self.assertEqual(count,0); write.assert_called_once()

    def test_actual_run_only_scheduled_flag_and_remaining_budget(self):
        with patch.multiple(a,KEYS=["fake"],SB="https://example.invalid",SK="fake",MAX_REQ=3), \
             patch.object(a,"db_paused",return_value=False), \
             patch.object(a.requests,"get",return_value=Mock(ok=True,json=lambda:{"response":[]})), \
             patch.object(a,"repair_recent_shots") as repair:
            with patch.dict(a.os.environ,{"APIF_REPAIR_RECENT_SHOTS":"0"}):
                self.assertEqual(a.run(),0)
                repair.assert_not_called()
            with patch.dict(a.os.environ,{"APIF_REPAIR_RECENT_SHOTS":"1"}):
                self.assertEqual(a.run(),0)
                repair.assert_called_once()
                self.assertEqual(repair.call_args.args[2],[2])

    def test_daily_retry_charges_actual_provider_attempts(self):
        err=Mock(ok=False,status_code=429)
        ok=Mock(ok=True,json=lambda:{"response":[]})
        quota=[2]
        with patch.object(a.requests,"get",side_effect=[err,ok]) as get,patch.object(a.time,"sleep"):
            self.assertEqual(a.fetch_players({},5,budget=quota),[])
        self.assertEqual(quota,[0]); self.assertEqual(get.call_count,2)
        quota=[1]
        with patch.object(a.requests,"get",return_value=err) as get,patch.object(a.time,"sleep"):
            with self.assertRaises(RuntimeError):
                a.fetch_players({},5,budget=quota)
        self.assertEqual(quota,[0]); get.assert_called_once()

    def test_rotating_windows_cover_exact_recent_days_and_move_priority(self):
        today = datetime.now(timezone.utc).date()
        priorities=[]
        for shift in range(14):
            cycle = today + timedelta(days=shift)
            windows = a.repair_scan_windows(cycle)
            first = datetime.fromisoformat(windows[0][0]).date()
            priorities.append((first - (cycle-timedelta(days=14))).days)
            all_days=[]
            for lo,hi in windows:
                lo=datetime.fromisoformat(lo).date(); hi=datetime.fromisoformat(hi).date()
                all_days.extend(lo+timedelta(days=i) for i in range((hi-lo).days+1))
            self.assertEqual(sorted(all_days),[cycle-timedelta(days=d) for d in range(14,0,-1)])
        self.assertEqual(set(priorities),set(range(14)))
        self.assertNotEqual(priorities[0],priorities[1])

    def test_actual_candidate_scan_wraps_at_most_twice_with_shared_row_cap(self):
        old=(datetime.fromisoformat(self.day).date()-timedelta(days=1)).isoformat()
        row=self.stored(); row["match_date"]=old
        fx=self.fixture(day=old)
        responses=[Mock(status_code=200,json=lambda:[])]+self.responses([row],fixture=fx)
        quota=[2]
        with patch.multiple(a,SB="https://example.invalid",SK="fake"), \
             patch.object(a,"repair_scan_windows",return_value=[(self.day,self.day),(old,old)]), \
             patch.object(a.requests,"get",side_effect=responses) as get, \
             patch.object(a.requests,"patch",return_value=Mock(status_code=200,json=lambda:[dict(row,shots=0)])) as write:
            self.assertEqual(a.repair_recent_shots({},datetime.now(timezone.utc).date(),quota),1)
        self.assertEqual(get.call_count,4)
        self.assertEqual(quota,[0]); write.assert_called_once()
        self.assertEqual(get.call_args_list[0].kwargs["params"]["and"],f"(match_date.gte.{self.day},match_date.lte.{self.day})")
        self.assertEqual(get.call_args_list[1].kwargs["params"]["and"],f"(match_date.gte.{old},match_date.lte.{old})")


    def test_provider_error_text_never_logged_or_retried(self):
        row=self.stored()
        responses=self.responses([row])
        responses[1]=Mock(ok=True,json=lambda:{"errors":{"SECRET_PROVIDER_KEY":"sensitive"}, "response":[]})
        with patch("builtins.print") as output:
            count,get,write,quota=self.invoke(responses,Mock())
        self.assertEqual(count,0)
        self.assertEqual(get.call_count,2)
        write.assert_not_called()
        self.assertNotIn("SECRET_PROVIDER_KEY",str(output.call_args_list))
        self.assertIn("provider response rejected",str(output.call_args_list))

    def test_daily_unknown_provider_error_is_not_propagated(self):
        response=Mock(ok=True,json=lambda:{"errors":{"SECRET_PROVIDER_KEY":"secret"},"response":[]})
        with patch.multiple(a,KEYS=["fake"],SB="https://example.invalid",SK="fake"), \
             patch.object(a,"db_paused",return_value=False), \
             patch.object(a.requests,"get",return_value=response) as get:
            with self.assertRaisesRegex(RuntimeError,"^API-Football fixture-list response rejected$"):
                a.run()
            get.assert_called_once()

    def test_patch_quota_denial_no_retry_and_bounded_reason(self):
        row=self.stored()
        with patch("builtins.print") as output:
            count,get,write,quota=self.invoke(self.responses([row]),Mock(status_code=402,json=lambda:{"sensitive":"secret"}))
        self.assertEqual(count,0)
        write.assert_called_once()
        self.assertIn("PATCH HTTP 402",str(output.call_args_list))
        self.assertNotIn("secret",str(output.call_args_list))


class QuotaWrapperPolicyTests(unittest.TestCase):
    def test_actual_quota_wrapper_off_and_zero_retries_each_send_once(self):
        # Exercise real wrapper implementation with transport mocked below Session.send.
        import netrattler_quota_retry as q
        for enabled in ("0","1"):
            for method in ("GET","PATCH"):
                with self.subTest(enabled=enabled,method=method), \
                     patch.dict(q.os.environ,{"NETRATTLER_QUOTA_RETRY":enabled,"NETRATTLER_QUOTA_RETRIES":"0"}), \
                     patch.object(q,"_INSTALLED",False), patch.object(q,"_FAILED_ROUNDS",0), \
                     patch.object(q.time,"sleep") as sleep, \
                     patch.object(a.requests.sessions.Session,"send",return_value=Mock(status_code=402)) as transport:
                    self.assertEqual(q.install(),enabled=="1")
                    request=Mock(method=method,url="https://example.invalid/rest/v1/apif_player_match")
                    response=a.requests.sessions.Session().send(request)
                    self.assertEqual(response.status_code,402)
                    transport.assert_called_once()
                    sleep.assert_not_called()
