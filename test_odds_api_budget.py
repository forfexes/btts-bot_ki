import netrattler_odds_api_budget as b
from unittest.mock import Mock, patch
import requests


def _reset(used=0, rem=None):
    b._STATE.update({"used": used, "remaining": rem, "loaded": True, "dirty": False, "date": b._today(), "load_verified": True})


def test_is_paid():
    assert b.is_paid("https://api.the-odds-api.com/v4/sports/soccer_epl/odds/?x=1")
    assert b.is_paid("https://api.the-odds-api.com/v4/sports/x/events/1/odds")
    assert not b.is_paid("https://api.the-odds-api.com/v4/sports")
    assert not b.is_paid("https://api.the-odds-api.com/v4/sports/x/events")
    assert not b.is_paid("https://example.com/odds")


def test_cap_and_reserve(monkeypatch=None):
    _reset(used=14); assert b.blocked() == ""
    _reset(used=15); assert "Tageslimit" in b.blocked()
    _reset(used=0, rem=25); assert "Restkontingent" in b.blocked()
    _reset(used=0, rem=26); assert b.blocked() == ""


def test_record_reads_headers():
    _reset()
    b.record({"x-requests-last": "3", "x-requests-remaining": "400"})
    assert b._STATE["used"] == 3 and b._STATE["remaining"] == 400 and b._STATE["dirty"]


def test_reserved_cost_uses_proven_day_cap_and_remaining_reserve():
    _reset(used=6, rem=100)
    assert not b._allow_reserved_cost(10,100)
    _reset(used=5, rem=100)
    assert b._allow_reserved_cost(10,100)
    assert not b._allow_reserved_cost(10,34)
    assert b._allow_reserved_cost(10,35)
    b._STATE["load_verified"]=False
    assert not b._allow_reserved_cost(10,100)


def test_installed_wrapper_consumes_reservation_and_records_exact_or_worst_case():
    with patch.object(requests.sessions.Session,"request") as native, \
         patch.object(b.atexit,"register"), patch.object(b,"_INSTALLED",False):
        _reset(used=5, rem=100)
        assert b.install()
        assert b.reserve_player_prop_cost(10,100)
        r=requests.models.Response()
        r.status_code=200
        r.headers["x-requests-last"]="0"
        r.headers["x-requests-remaining"]="100"
        native.return_value=r
        response=requests.get("https://api.the-odds-api.com/v4/sports/soccer_epl/events/offline/odds")
        assert response.status_code==200 and native.call_count==1
        assert b._STATE["used"]==5  # confirmed no debit must not consume 1
        assert b.reserve_player_prop_cost(10,100)
        r.headers.clear()  # unmeasured charge reserves worst-case cost.
        requests.get("https://api.the-odds-api.com/v4/sports/soccer_epl/events/offline/odds")
        assert b._STATE["used"]==15 and native.call_count==2
        assert not b.reserve_player_prop_cost(10,100)


def test_wrapper_rechecks_reserved_cost_before_transport():
    with patch.object(requests.sessions.Session,"request") as native, \
         patch.object(b.atexit,"register"), patch.object(b,"_INSTALLED",False):
        _reset(used=5, rem=100)
        assert b.install() and b.reserve_player_prop_cost(10,100)
        b._STATE["used"]=6  # another in-process call consumed credits.
        response=requests.get("https://api.the-odds-api.com/v4/sports/soccer_epl/events/offline/odds")
        assert response.status_code==429
        native.assert_not_called()
        assert b._STATE["used"]==6


def test_harvester_stops_on_local_budget_without_counting_provider_http():
    import netrattler_odds_harvester as h
    blocked = Mock(status_code=429, headers={"x-netrattler-budget": "blocked"},
                   text='{"message":"netrattler budget: reserve"}')
    diag = {"calls": 1, "status": {"200": 1}, "remaining": "22", "last_error": "",
            "local_budget_blocks": 0}
    with patch.object(h, "ODDS_API_DIAG", diag), patch.object(h, "ODDS_API_EXHAUSTED", False), \
         patch.object(h, "_keys", return_value=["offline-a", "offline-b"]), \
         patch.object(h, "_soccer_sport_keys", return_value=["soccer_a", "soccer_b"]), \
         patch.object(h, "ODDS_API_MAX_SPORTS", 2), patch.object(h.requests, "get", return_value=blocked) as get:
        assert h.collect_the_odds_api("2026-12-30") == []
        assert h._odds_api_get("sports/soccer_c/odds/", {}, ["offline-b"]) == (None, None)
        assert get.call_count == 1
        assert h.ODDS_API_EXHAUSTED is True
        assert diag["calls"] == 1 and diag["status"] == {"200": 1}
        assert diag["remaining"] == "22" and diag["local_budget_blocks"] == 1


def test_harvester_does_not_mislabel_real_provider_429_as_local():
    import netrattler_odds_harvester as h
    refused = Mock(status_code=429, headers={}, text="quota", ok=False)
    available = Mock(status_code=200, headers={"x-requests-remaining": "50"}, ok=True)
    available.json.return_value = ["offline"]
    diag = {"calls": 0, "status": {}, "remaining": None, "last_error": "", "local_budget_blocks": 0}
    with patch.object(h, "ODDS_API_DIAG", diag), patch.object(h, "ODDS_API_EXHAUSTED", False), \
         patch.object(h.requests, "get", side_effect=[refused, available]) as get:
        assert h._odds_api_get("sports/soccer_a/odds/", {}, ["offline-a", "offline-b"]) == (["offline"], "offline-b")
        assert get.call_count == 2
        assert diag["calls"] == 2 and diag["status"] == {"429": 1, "200": 1}
        assert diag["local_budget_blocks"] == 0
