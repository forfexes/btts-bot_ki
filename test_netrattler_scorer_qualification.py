import ast
import math
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from netrattler_scorer_qualification import qualifies


@pytest.fixture(autouse=True)
def policy():
    with patch.dict(os.environ, {'NETRATTLER_SCORER_MIN_PROB':'0.26',
                                'NETRATTLER_SCORER_MIN_ODDS':'1.55',
                                'NETRATTLER_SCORER_MIN_EDGE':'0.005'}):
        yield


def test_existing_configuration_is_honoured():
    assert qualifies(4.0, 26, 'kambi_ub')[0]
    assert not qualifies(4.0, 25, 'kambi_ub')[0]
    assert not qualifies(3.9, 26, 'kambi_ub')[0]  # insufficient configured edge
    with patch.dict(os.environ, {'NETRATTLER_SCORER_MIN_PROB':'35'}):
        assert not qualifies(4.0, 26, 'kambi_ub')[0]


def test_no_synthetic_or_implausible_quotes():
    for odds, probability, source in [(30,38,'pinnacle'), (7.5,42,'pinnacle'),
        (4,26,'model'),(4,26,''),(float('nan'),30,'kambi_ub')]:
        assert not qualifies(odds,probability,source)[0]


def analyze(scorers, props):
    tree=ast.parse(Path('btts_bot.py').read_text())
    fn=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='analyze_scorer_tips')
    history={x['name']:{'goals':{'series':([1]*3+[0]*7 if x['goals_per_game']<.4 else [1]*6+[0]*4)}} for x in scorers}
    ctx={'normalize_team_name':lambda s: s.lower().replace(' ',''), 'requests':None,'os':os,
         'get_supabase_player_avg_stats':lambda name:history.get(name,{})}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'<scorer>','exec'),ctx)
    adjust=SimpleNamespace(load=lambda *a,**k:None,adjusted_prob_pct=lambda n,p:p)
    with patch.dict('sys.modules', {'netrattler_finishing_adjust':adjust}):
        return ctx['analyze_scorer_tips']({'home':'Home','away':'Away','home_id':1,'away_id':2},
                                         'League',scorers,props)


def test_real_analysis_rejects_candidate_below_26_after_market_shrink():
    scorers=[{'name':'Player Alpha','team':'Home','team_id':1,'goals_per_game':0.31}]
    props=[{'player':'Player Alpha','market':'Anytime Goalscorer','odds':4.0,
            'home':'Home','away':'Away','source':'kambi_ub'}]
    tips=analyze(scorers,props)
    assert tips == []  # final probability falls below configured minimum


def test_invalid_top_three_do_not_crowd_out_valid_scorer():
    names=['Player Alpha','Player Bravo','Player Charlie','Player Delta']
    scorers=[{'name':n,'team':'Home','team_id':1,'goals_per_game':0.6} for n in names]
    props=[{'player':n,'market':'Anytime Goalscorer','odds':9 if i<3 else 3,
            'home':'Home','away':'Away','source':'kambi_ub'} for i,n in enumerate(names)]
    tips=analyze(scorers,props)
    assert [t['player'] for t in tips]==['Player Delta']
    assert tips[0]['probability'] >= 26


def _tip_persistence_entrypoints():
    tree = ast.parse(Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8"))
    helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in
               {"_ntr_tip_receipt_source", "_ntr_tip_persistence_fields"}]
    saves = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "save_to_supabase"]
    assert len(helpers) == 2 and len(saves) == 2
    for save in saves:
        sent, learned = [], []
        def post(url, **kwargs):
            sent.append(kwargs["json"])
            return SimpleNamespace(ok=True)
        ns = {"SUPABASE_URL":"https://example.test", "SUPABASE_KEY":"offline",
              "requests":SimpleNamespace(post=post),
              "log":lambda *a: None,
              "log_tip_for_ml":lambda *a: learned.append(a)}
        exec(compile(ast.Module(body=helpers + [save], type_ignores=[]),
                     "btts_bot.py", "exec"), ns)
        yield ns, sent, learned


def _observed_tip_for_persistence(**changes):
    row = {"market":"scorer", "tip_id":"qa", "match":"QA Home vs QA Away",
           "fixture_id":"801", "fixture_provider":"api-football", "home_id":"802",
           "away_id":"803", "kickoff":"2099-11-26T19:00:00Z",
           "quote_observed_at":"2099-11-26T18:00:00Z",
           "quote_id":"801:31:99:QA Athlete", "quote_observed":True,
           "odds_observed":True, "price_estimated":False,
           "bookmaker":"QA Book", "_source":"QA Book", "odds":2.5}
    row.update(changes)
    return row


def test_persistence_preserves_receipt_source_not_fixture_namespace():
    for ns, sent, learned in _tip_persistence_entrypoints():
        for market in ("scorer","corners"):
            tip = _observed_tip_for_persistence(market=market)
            original = dict(tip)
            assert ns["save_to_supabase"](tip)
            assert sent[-1]["source"] == "QA Book"
            assert "match_id" not in sent[-1] and "fixture_id" not in sent[-1]
            assert tip == original
            assert learned[-1] == (tip,market)
        explicit = _observed_tip_for_persistence(source="calculated_combo_leg_product",
                                                market="combo_multi")
        assert ns["save_to_supabase"](explicit)
        assert sent[-1]["source"] == explicit["source"]


def test_persistence_rejects_unproved_source_or_native_id_inference():
    for ns, sent, _ in _tip_persistence_entrypoints():
        for changes in ({"_source":"different book"}, {"quote_observed":False},
                        {"price_estimated":True}, {"fixture_id":""},
                        {"kickoff":"2099-11-26T17:00:00Z"},
                        {"market":"btts"}, {"_source":"observed","bookmaker":"observed"},
                        {"match_id":"model-generated", "quote_id":""}):
            tip = _observed_tip_for_persistence(**changes)
            assert ns["save_to_supabase"](tip)
            assert "source" not in sent[-1] and "match_id" not in sent[-1]


def test_regular_persistence_only_copies_explicit_source_not_raw_match_id():
    tree = ast.parse(Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8"))
    for send in [n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="send_top_tips"]:
        nodes = [n for n in ast.walk(send)
                 if (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="_persist_source" for t in n.targets))
                 or (isinstance(n,ast.If) and ast.unparse(n.test) == "_persist_source is not None")]
        assert len(nodes) == 2
        for ns, _, _ in _tip_persistence_entrypoints():
            for source, expected in ((None,{}), ("real_explicit_label",{"source":"real_explicit_label"})):
                ns.update({"r":{"_source":"pinnacle","match_id":"generated", "source":source},
                           "tip_data":{}})
                exec(compile(ast.Module(body=nodes,type_ignores=[]),"btts_bot.py","exec"),ns)
                assert ns["tip_data"] == expected
