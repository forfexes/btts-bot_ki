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
