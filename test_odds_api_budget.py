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
