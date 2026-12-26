"""Selected native Pinnacle matchup scalar binding; no network, no bot import."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

SRC = Path(__file__).with_name("btts_bot.py")
TREE = ast.parse(SRC.read_text(encoding="utf-8"))


def namespace():
    names = {"_normalize_name", "get_pinnacle_match_odds", "_ntr_selected_primary_pinnacle_odds", "fetch_pinnacle_match_odds", "_pin_btts_kind"}
    nodes = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = dict(datetime=datetime, timezone=timezone, Dict=Dict, Optional=Optional)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SRC), "exec"), ns)
    return ns


WHEN = datetime(2026,12,26,17,30,tzinfo=timezone.utc)
MEN = {"match_id": 102, "home": "Adelaide United", "away": "Central Coast Mariners",
       "league_name": "Australia A League", "starts": WHEN.isoformat()}
WOMEN = dict(MEN, match_id=101, league_name="Australia A League Women")
YESTERDAY = dict(MEN, match_id=100, starts="2026-12-25T17:30:00+00:00")


def test_old_name_lookup_uses_wrong_competition_or_date_new_exact_id_once():
    for misleading in (WOMEN, YESTERDAY):
        ns = namespace()
        requested = []
        ns["fetch_pinnacle_matchups"] = lambda: [misleading, MEN]
        def fetch(mid):
            requested.append(mid)
            return {"match_id":mid, "over_25":1.90 if mid==102 else 2.40}
        ns["fetch_pinnacle_match_odds"] = fetch
        old = ns["get_pinnacle_match_odds"](MEN["home"],MEN["away"],MEN["league_name"])
        assert old["match_id"] == misleading["match_id"]
        assert requested == [misleading["match_id"]]
        requested.clear()
        ns["fetch_pinnacle_matchups"] = lambda: (_ for _ in ()).throw(AssertionError("no second inventory call"))
        new = ns["_ntr_selected_primary_pinnacle_odds"](MEN,WHEN)
        assert requested == [102]
        assert new == {"match_id":102,"over_25":1.90,"pinnacle_home":MEN["home"],
                       "pinnacle_away":MEN["away"],"league":MEN["league_name"]}


def test_same_valid_native_scalar_fields_preserved_and_cache_immutable():
    ns = namespace()
    original = {"match_id":102, "over_25":1.90, "btts_yes":1.92,
                "btts_yes_ht":3.00,"over_15_ht":2.20,"home_win":1.8}
    ns["fetch_pinnacle_match_odds"] = lambda i: original
    new = ns["_ntr_selected_primary_pinnacle_odds"](MEN,WHEN)
    assert new is not original
    assert all(new[k]==v for k,v in original.items())
    assert "league" not in original and "pinnacle_home" not in original
    assert ns["_ntr_selected_primary_pinnacle_odds"](dict(MEN, starts="2026-12-26T18:30:00+01:00"),WHEN)==new


def test_invalid_native_source_and_fixture_no_request():
    ns = namespace()
    ns["fetch_pinnacle_match_odds"] = lambda i: (_ for _ in ()).throw(AssertionError("invalid request"))
    for bad in (
        dict(MEN, match_id=True),dict(MEN, match_id=102.0),dict(MEN, match_id="102"),
        dict(MEN, match_id=0),dict(MEN, source="oddspapi_recovery"),
        dict(MEN, _pinnacle_id=102),dict(MEN, starts=""),dict(MEN, starts="not-a-time"),
        dict(MEN, starts=YESTERDAY["starts"]),dict(MEN,league_name=""),dict(MEN,home=""),
    ):
        assert ns["_ntr_selected_primary_pinnacle_odds"](bad,WHEN) is None
    assert ns["_ntr_selected_primary_pinnacle_odds"](MEN,None) is None


def test_failed_or_conflicting_scalar_never_substituted():
    for r in (None, {}, {"match_id":101}, {"match_id":True}, {"match_id":102.0},
              {"match_id":102,"league":WOMEN["league_name"]},
              {"match_id":102,"pinnacle_home":MEN["away"]},
              {"match_id":102,"starts":YESTERDAY["starts"]},
              {"match_id":102,"startTime":"invalid"}):
        ns=namespace()
        requests=[]
        ns["fetch_pinnacle_matchups"] = lambda: (_ for _ in ()).throw(AssertionError("no fuzzy fallback"))
        def fetch(mid):
            requests.append(mid)
            return r
        ns["fetch_pinnacle_match_odds"] = fetch
        assert ns["_ntr_selected_primary_pinnacle_odds"](MEN,WHEN) is None
        assert requests == [102]


def test_actual_main_primary_branch_uses_only_native_selected_helper():
    main = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name=="main")
    switch = next(n for n in ast.walk(main) if isinstance(n, ast.If)
                  and ast.unparse(n.test)=="pm.get('source') == 'oddspapi_recovery'")
    assert len(switch.orelse)==1
    assert ast.unparse(switch.orelse[0])=="ro = _ntr_selected_primary_pinnacle_odds(pm, match_dt)"
    assert "get_pinnacle_match_odds(home, away)" in ast.unparse(switch.body[-1])


class Response:
    ok = True
    def __init__(self, payload):
        self.payload = payload
    def json(self):
        return self.payload


def decoder(responses):
    ns = namespace()
    calls = []
    cache = {}
    class Request:
        def get(self, url, **kwargs):
            calls.append(url)
            assert responses, "unexpected extra provider request"
            return Response(responses.pop(0))
    ns.update(requests=Request(), PINNACLE_BASE="mock", PINNACLE_HEADERS={},
              _PIN_ODDS_CACHE=cache, _cache_get=lambda c,k:c.get(k),
              _cache_set=lambda c,k,v:c.__setitem__(k,v))
    return ns["fetch_pinnacle_match_odds"], calls


def total(mid=102, price=1.9, **kw):
    return dict(matchupId=mid, type="total", period=0,
                prices=[{"designation":"over","points":2.5,"price":price}], **kw)


def test_actual_decoder_ignores_foreign_missing_boolean_closed_alternate():
    rows=[total(), total(901,9.1), total(902,9.2),
          total(True,8.3), total("102",8.4), total(102.0,8.5),
          total(price=8.6,status="closed"), total(price=8.7,isAlternate=True)]
    missing=total(price=8.8)
    missing.pop("matchupId")
    rows.append(missing)
    rows.append({"matchupId":102,"type":"moneyline","period":0,
                 "prices":[{"designation":"home","price":2.2}]})
    rows.append({"matchupId":903,"type":"moneyline","period":0,
                 "prices":[{"designation":"home","price":8.9}]})
    for ordered in (rows, list(reversed(rows))):
        fetch,calls=decoder([ordered,[]])
        result=fetch(102)
        assert result=={"match_id":102,"over_25":1.9,"home_win":2.2}
        assert len(calls)==2
        result["over_25"]=99
        assert fetch(102)["over_25"]==1.9
        assert len(calls)==2


def test_actual_decoder_no_recognized_native_base_no_child_lookup():
    for rows in ([total(901,9.1)], [total(price=9.1,status="closed")],
                 [total(price=9.1,isAlternate=True)], [total(price=float("nan"))], []):
        fetch,calls=decoder([rows])
        assert fetch(102) is None and len(calls)==1
    fetch,calls=decoder([])
    for bad in (True,102.0,"102",0,None):
        assert fetch(bad) is None
    assert calls==[]


def test_actual_decoder_conflicts_order_independent_and_valid_other_keys_retained():
    ht={"matchupId":102,"type":"total","period":1,
        "prices":[{"designation":"over","points":1.5,"price":2.1}]}
    for rows in ([total(),total(price=1.91),total(),ht],
                 [ht,total(),total(price=1.91),total()]):
        fetch,calls=decoder([rows,[]])
        assert fetch(102)=={"match_id":102,"over_15_ht":2.1}
        assert len(calls)==2
    fetch,calls=decoder([[total(),total()],[]])
    assert fetch(102)=={"match_id":102,"over_25":1.9}


def test_actual_decoder_explicit_related_parent_and_child_market_identity():
    children=[{"id":201,"parentId":102,"special":{"description":"Both Teams to Score"}},
              {"id":202,"parentId":103,"special":{"description":"Both Teams to Score"}},
              {"id":203,"special":{"description":"Both Teams to Score"}},
              {"id":204,"parentId":102,"parent":{"id":103},"special":{"description":"Both Teams to Score"}}]
    prices=[{"matchupId":201,"type":"moneyline","period":0,"prices":[{"designation":"yes","price":1.85}]},
            {"matchupId":999,"type":"moneyline","period":0,"prices":[{"designation":"yes","price":9.85}]},
            {"matchupId":201,"type":"moneyline","period":0,"status":"closed","prices":[{"designation":"yes","price":9.75}]}]
    fetch,calls=decoder([[total()],children,prices])
    assert fetch(102)=={"match_id":102,"over_25":1.9,"btts_yes":1.85}
    assert len(calls)==3 and calls[-1].endswith("/201/markets/straight")
