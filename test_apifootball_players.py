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
            fid = kwargs["params"]["fixture"]
            seen.append(fid)
            blocks = self.blocks() if fid==1 else self.blocks()[:1]
            return Mock(ok=True,json=lambda:{"response":blocks,"parameters":{"fixture":str(fid)},"results":len(blocks)})
        with patch.multiple(a,KEYS=["fake"],SB="https://example.invalid",SK="fake",MAX_REQ=100), \
             patch.object(a,"db_paused",return_value=False), patch.object(a.requests,"get",side_effect=get) as transport, \
             patch.object(a,"get_with_retry",return_value=Mock(json=lambda:[{"fixture_id":3}])) as existing, \
             patch.object(a,"post_with_retry",return_value=Mock(status_code=201)) as write, patch("builtins.print") as output:
            self.assertEqual(a.run(),22)
        self.assertEqual(seen,[1,2])
        self.assertEqual(transport.call_count,3)
        existing.assert_called_once()
        self.assertIn("fixture_id=in.(1,2,3)",existing.call_args.args[0])
        write.assert_called_once()
        rows=write.call_args.args[1]
        self.assertEqual(len(rows),22)
        self.assertTrue(all(r["fixture_id"]==1 for r in rows))
        self.assertIn("historical completeness unverified",str(output.call_args_list))
        self.assertIn("incomplete or invalid player blocks",str(output.call_args_list))
