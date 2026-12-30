from netrattler_builder_engine import builder_pool_quote_counts, run_builder_engine

def model_rows():
    return [dict(player=f'p{i}',team='A',match='A vs B',market='Fouls 1+',category='fouls',line=1,odds=0,source='model_line_fouls',probability=80,hit_rate=80,games=15) for i in range(10)]

def test_ten_model_only_legs_never_reach_card_gate():
    rows=model_rows(); logs=[]; card=[]
    def send(*args):
        raise AssertionError('unexpected send')
    assert builder_pool_quote_counts(rows)==dict(model_only=10,missing_or_unverified_receipt=0,receipt_fields_present=0)
    assert run_builder_engine(rows,send,logger=logs.append,leg_filter=lambda p:card.append(p),match_date='2099-11-26')==(0,[])
    assert card==[]
    assert any('missing_quote=10' in x and 'unrecognized_bookmaker=10' in x and 'normalize_rejected=10' in x for x in logs)

def test_quote_field_counts_are_not_eligibility():
    rows=model_rows(); observed=dict(rows[0],source='pinnacle',odds=1.8,fixture_id='f1',home_id='h1',away_id='a1',player_id='p1',player_team_id='h1',quote_id='q1',quote_observed_at='2099-11-26T18:00:00Z',quote_observed=True,odds_observed=True,price_estimated=False)
    bad=[dict(observed,quote_id=''),dict(observed,price_estimated=True),dict(observed,home_id='a1'),dict(observed,source='untrusted'),dict(observed,odds=float('nan')),dict(observed,quote_observed=False),dict(observed,odds_observed=False),dict(observed,synthetic=True)]
    assert builder_pool_quote_counts(rows+[observed]+bad)==dict(model_only=10,missing_or_unverified_receipt=8,receipt_fields_present=1)


def _window_input(**extra):
    return dict(dict(player="Example Player", team="Western Sydney", match="Western Sydney vs Newcastle",
        market="Player shots Over 1.5", category="shots", line=1.5, odds=1.8, source="kambi_ub",
        fixture_provider="apifootball", fixture_id="1593726", home_id="7", away_id="8", player_id="9",
        player_team_id="7", quote_id="q-1", quote_observed_at="2099-12-25T15:51:00Z",
        quote_observed=True, odds_observed=True, price_estimated=False,
        kickoff="2099-12-26T08:40:00Z", hit_rate=80, games=15), **extra)


def _cohort(rows, contexts=()):
    from netrattler_builder_engine import select_builder_window_cohort
    return select_builder_window_cohort(rows, contexts, "2099-12-25",
        "2099-12-25T19:00:00Z", "2099-12-26T11:00:00Z", now="2099-12-25T15:52:00Z")


def test_builder_next_day_cohort_exact_window_only():
    next_leg = _window_input()
    local_offset = _window_input(quote_id="q-2", player_id="10", kickoff="2099-12-26T09:40:00+01:00")
    outside = _window_input(fixture_id="80", quote_id="q-3", kickoff="2099-12-26T11:00:00Z")
    anonymous = dict(next_leg, quote_id="")
    day, eligible, context = _cohort([next_leg, local_offset, outside, anonymous], [{"match":next_leg["match"]}])
    assert day == "2099-12-26" and eligible == [next_leg, local_offset] and context == []
    assert eligible[0] is next_leg  # never rewrite source receipts
    for invalid in (_window_input(kickoff="2099-12-26T08:40:00"),
                    _window_input(kickoff="", quote_id="q-4"),
                    _window_input(commence_time="2099-12-26T08:41:00Z"),
                    _window_input(player_team_id="foreign"),
                    _window_input(fixture_provider=""),
                    _window_input(quote_observed_at="2099-12-25T15:53:00Z"),
                    _window_input(quote_observed_at="2099-12-25T15:51:00"),
                    ):
        rows = [next_leg, invalid]
        assert _cohort(rows) == ("2099-12-25", rows, ())
    conflicting = _window_input(kickoff="2099-12-26T08:41:00Z")
    rows = [next_leg, conflicting]
    assert _cohort(rows) == ("2099-12-25", rows, ())


def test_builder_window_keeps_today_legacy_and_mixed_receipt_pool():
    today = _window_input(fixture_id="50", kickoff="2099-12-25T20:00:00Z")
    for rows in ([today, _window_input()], [today], [_window_input(quote_id="")], model_rows(),
                 [_window_input(kickoff="2099-12-26T11:00:00Z")]):
        ctx = [{"match":"original"}]
        assert _cohort(rows, ctx) == ("2099-12-25", rows, ctx)


def test_next_day_engine_entry_and_real_card_date(monkeypatch):
    import netrattler_builder_engine as engine
    import netrattler_visual_gate as gate
    from types import SimpleNamespace
    from unittest.mock import Mock
    rows = [_window_input()]
    day, pool, contexts = _cohort(rows)
    assert day == "2099-12-26"
    # Real normalized PropLeg reaches original Swiss-day card gate, not a
    # rewritten kickoff; stub only history/transport-dependent services.
    monkeypatch.setattr(gate, "kickoff_for_match", lambda *a, **k: "")
    neon = SimpleNamespace(_stat_series=lambda *a: [2] * 15, _number=float)
    cards = SimpleNamespace(_player_photo=lambda *a: b"x", _badge_bytes=lambda *a: b"x")
    monkeypatch.setattr(gate, "_real_player_photo", lambda p: True)
    monkeypatch.setattr(gate, "_picture_ok", lambda p: True)
    leg = engine.normalize_prop(pool[0])
    assert leg is not None
    assert gate._check_leg(leg, day, neon, engine, cards, cheap_first=True)[1] == set()
    assert gate._check_leg(leg, "2099-12-25", neon, engine, cards, cheap_first=True)[1] == {"missing_confirmed_kickoff"}
    build = Mock(return_value=[])
    monkeypatch.setattr(engine, "build_builder_picks", build)
    send = Mock(side_effect=AssertionError("no dispatch"))
    assert engine.run_builder_engine(pool, send, match_contexts=contexts, match_date=day) == (0, [])
    build.assert_called_once_with(pool, contexts, day)
    send.assert_not_called()


def test_regular_builder_call_keeps_one_shared_engine_budget():
    import ast
    from pathlib import Path
    parsed = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(parsed) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "run_builder_engine"
             and any(k.arg == "raw_props" for k in n.keywords)]
    assert len(calls) == 1
    keywords = {k.arg: k.value for k in calls[0].keywords}
    assert isinstance(keywords["raw_props"], ast.Name) and keywords["raw_props"].id == "_builder_rows"
    assert isinstance(keywords["match_date"], ast.Name) and keywords["match_date"].id == "_builder_day"
    # No new cap parameter, extra engine call or duplicate budget.
    assert "max_builders" not in keywords


def _enrichment_receipt(**changes):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return dict(dict(player="Example Player", team="Arsenal", match="Arsenal vs Chelsea",
        market="Example Player Shots Over 1.5", category="shots", line=2, odds=1.8,
        source="kambi_ub", fixture_provider="apifootball", fixture_id="100",
        home_id="10", away_id="11", player_id="21", player_team_id="10",
        quote_id="kambi:ub:40:41:42:43", quote_observed=True, odds_observed=True,
        price_estimated=False, quote_observed_at=(now-timedelta(minutes=1)).isoformat(),
        kickoff=(now+timedelta(hours=1)).isoformat(), games=0), **changes)


def _legacy_enrichment(player, **changes):
    return dict(dict(player=player, team="Arsenal", match="Arsenal vs Chelsea",
        market="Shots Over 1.5", category="shots", odds=2, line=2, source="pinnacle",
        games=20), **changes)


def test_enrichment_cap_preserves_exact_provider_identity():
    from netrattler_builder_engine import select_player_enrichment_candidates
    base = _enrichment_receipt()
    alternative = dict(base, quote_id="kambi:ub:40:41:44:43", odds=1.85)
    duplicate = dict(base)
    unproven = _legacy_enrichment(base["player"])
    other = _legacy_enrichment("Other Player")
    rows = [unproven, other, base, duplicate, alternative]
    selected = select_player_enrichment_candidates(rows, 2, str.lower)
    assert len(selected) == 2
    assert selected[0] is alternative and selected[1] is base
    assert select_player_enrichment_candidates(rows, 0, str.lower) == []
    assert all(r.get("model_prob") is None for r in rows)


def test_unproven_receipt_and_homonym_cannot_displace_legacy(monkeypatch):
    monkeypatch.setenv("NETRATTLER_QUOTE_MAX_AGE_MIN", "720")
    from datetime import datetime, timedelta, timezone
    from netrattler_builder_engine import select_player_enrichment_candidates
    legacy = _legacy_enrichment("Top Player")
    exact = _enrichment_receipt()
    for bad in (dict(exact, quote_id="unverified"), dict(exact, player_team_id="999"),
                dict(exact, odds_observed=False), dict(exact, market="Shots Over 2"),
                dict(exact, quote_observed_at=(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()),
                dict(exact, quote_observed_at=(datetime.now(timezone.utc)-timedelta(hours=13)).isoformat()),
                dict(exact, bookmaker="kambi_other"),
                dict(exact, fixture_provider="unverified"), dict(exact, price_estimated=True)):
        assert select_player_enrichment_candidates([legacy, bad], 1, str.lower) == [legacy]
    # A valid issued observation can remain fresh under the final card age.
    still_fresh = dict(exact, quote_observed_at=(datetime.now(timezone.utc)-timedelta(minutes=20)).isoformat())
    assert select_player_enrichment_candidates([legacy, still_fresh], 1, str.lower) == [still_fresh]
    # Same display name with two independently resolved athlete IDs is unsafe
    # for the existing name-keyed model. Keep the old order for that key.
    different = dict(exact, player_id="88", quote_id="kambi:ub:40:41:42:84")
    assert select_player_enrichment_candidates([legacy, exact, different], 1, str.lower) == [legacy]
    anon = _legacy_enrichment("Anon Player", games=1)
    anon_duplicate = dict(anon, games=99)
    assert select_player_enrichment_candidates([anon, anon_duplicate, legacy], 2, str.lower) == [legacy, anon]


def test_existing_sgo_native_receipt_remains_prioritized():
    from netrattler_builder_engine import select_player_enrichment_candidates
    exact = _enrichment_receipt(source="sgo_example", bookmaker="sgo_example",
        fixture_provider="sportsgameodds", quote_id="eventX:outcomeY:example",
        fixture_id="eventX", home_id="homeA", away_id="awayB", player_id="playerX",
        player_team_id="homeA", market="shots Over 1.5")
    legacy = _legacy_enrichment("Top Player")
    assert select_player_enrichment_candidates([legacy, exact], 1, str.lower) == [exact]
    assert select_player_enrichment_candidates(
        [legacy, dict(exact, bookmaker="sgo_other")], 1, str.lower) == [legacy]


def test_actual_ml_enrichment_keeps_existing_cap_and_source_receipt(monkeypatch):
    """Run the actual production caller, stubbing only data/model I/O."""
    import ast
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import Mock
    tree = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    func = next(x for x in tree.body if isinstance(x, ast.FunctionDef)
                and x.name == "_ntr_enrich_prop_pool_with_player_ml")
    exact = _enrichment_receipt()
    anonymous = _legacy_enrichment(exact["player"])
    other = _legacy_enrichment("Other Player")
    model_load = Mock(return_value=1)
    predict = Mock(return_value=.65)
    empirical = Mock(return_value=.65)
    neutral_context = Mock(side_effect=AssertionError("unmarked legacy model must not use neutral role override"))
    monkeypatch.setitem(sys.modules, "netrattler_ml_player", SimpleNamespace(
        load_player_models=model_load, predict_player_prop=predict,
        empirical_player_prop_probability=empirical, model_for=lambda *a: "test_model",
        _LINE_MODELS={"shots": {1.5: "test_model"}}, player_model_load_status=lambda: {},
        model_uses_neutral_elo=Mock(return_value=False), neutral_elo_model_context=neutral_context))
    monkeypatch.setitem(sys.modules, "netrattler_role_context", SimpleNamespace(
        load_team_elo=Mock(), team_elo=lambda *a: 1500, favorite=lambda *a: None))
    import netrattler_builder_engine as engine
    monkeypatch.setattr(engine, "LEG_HISTORY", {})
    get_logs = Mock()
    values = dict(shots={"avg": 2, "games": 15, "series": [2]*15})
    get_avg = Mock(return_value=values)
    ns = dict(SUPABASE_URL="TEST", SUPABASE_KEY="TEST",
        env=lambda k, default=None: "1" if k=="NETRATTLER_FAST_PLAYER_ML_CAP" else default,
        normalize_team_name=str.lower, _supabase_game_log_stats=get_logs,
        get_supabase_player_avg_stats=get_avg, _GL_DEBUG={})
    exec(compile(ast.Module(body=[func],type_ignores=[]), "<actual-entrypoint>", "exec"), ns)
    before = dict(exact)
    result = ns[func.name]([anonymous, other, exact])
    neutral_context.assert_not_called()
    assert result["eligible"] == result["enriched"] == 1
    assert result["receipt_candidates"] == result["receipt_selected"] == 1
    assert exact["games"] == 15 and exact["model_prob"] == .65
    assert exact["probability_source"] == "player_ml+history"
    assert "model_prob" not in anonymous and "model_prob" not in other
    assert all(exact[k] == before[k] for k in before if k != "games")
    model_load.assert_called_once()
    get_logs.assert_called_once_with([exact["player"]])
    get_avg.assert_called_once_with(exact["player"])
    predict.assert_called_once()
    empirical.assert_called_once()
    assert predict.call_args.args[1:3] == ("shots", 1.5)
    assert empirical.call_args.args[1:3] == ("shots", 2.0)
    assert result["native_model_lines"] == result["native_exact_candidates"] == 1
    assert model_load.call_args.kwargs["model_names"] == ["test_model"]


def test_same_native_quote_price_variants_still_use_engine_dedupe(monkeypatch):
    from netrattler_builder_engine import select_player_enrichment_candidates, deduplicate_props
    monkeypatch.setenv("NETRATTLER_BUILDER_STRICT_EDGE","false")
    monkeypatch.setenv("NETRATTLER_BUILDER_ALLOW_UNMODELLED","1")
    base = _enrichment_receipt(games=15, model_prob=.65, probability=.65, hit_rate=.65)
    other_price = dict(base, odds=1.9)
    # Same native quote ID, time, player/category/line: different prices are
    # not exact duplicate observations and must not be collapsed at enrichment.
    candidates = select_player_enrichment_candidates([base, other_price], 2, str.lower)
    assert len(candidates)==2 and {r["odds"] for r in candidates}=={1.8,1.9}
    expected = deduplicate_props([base, other_price])
    assert len(expected)==1
    assert deduplicate_props(candidates)==expected
    assert expected[0].odds in (1.8,1.9)
    assert expected[0].quote_id == base["quote_id"]
    assert expected[0].quote_observed_at == base["quote_observed_at"]


def test_native_halfpoint_lookup_requires_exact_count_contract():
    from netrattler_builder_engine import select_player_enrichment_candidates
    good = _enrichment_receipt()
    lookup = {}
    assert select_player_enrichment_candidates([good], 1, str.lower, model_lines=lookup) == [good]
    assert lookup == {id(good):1.5}
    assert all((count >= good["line"]) == (count > lookup[id(good)]) for count in range(30))
    for changes in (
        {"market":"Example Player Shots Over 2"},
        {"market":"Example Player Shots on Target Over 1.5"},
        {"market":"Example Player Shots from Outside the Box Over 1.5"},
        {"market":"Example Player Tackles Won Over 1.5","category":"tackles_committed"},
        {"market":"Example Player Fouls Drawn Over 1.5","category":"fouls"},
        {"market":"Example Player Fouls Over 1.5","category":"fouls"},
        {"market":"Example Player Anytime Goalscorer Over 0.5","category":"score","line":1},
        {"market":"Example Player Yellow Card Over 0.5","category":"yellow_cards","line":1},
        {"source":"pinnacle"}, {"line":3}, {"quote_observed":False},
        {"quote_id":"unverified"}, {"market":"Example Player Shots Over 1.25","line":2},
    ):
        row = dict(good, **changes)
        select_player_enrichment_candidates([row], 1, str.lower, model_lines=lookup)
        assert lookup == {}, changes
    sgo = _enrichment_receipt(source="sgo_example", bookmaker="sgo_example",
        fixture_provider="sportsgameodds", quote_id="ev:outcome:example",
        fixture_id="ev", home_id="h", away_id="a", player_id="p",
        player_team_id="h", market="shots Over 1.5")
    select_player_enrichment_candidates([sgo], 1, str.lower, model_lines=lookup)
    assert lookup == {id(sgo): 1.5}
    binary = dict(sgo, market="shots 1+", line=1)
    select_player_enrichment_candidates([binary], 1, str.lower, model_lines=lookup)
    assert lookup == {}


def test_native_provider_halfpoint_round_trip_preserves_original_selection():
    """Real native parser -> mocked official resolver -> actual pool conversion."""
    import ast
    import re
    from pathlib import Path
    from datetime import datetime, timezone, timedelta
    from netrattler_kambi_builder_receipt import native_quote, attach_kambi_receipts
    from netrattler_builder_engine import select_player_enrichment_candidates
    from netrattler_candidate_dispatch import receipt_fields
    now = datetime.now(timezone.utc).replace(microsecond=0)
    seen = (now-timedelta(minutes=2)).isoformat()
    start = (now+timedelta(hours=2)).isoformat()
    event = {"id":101,"homeName":"Arsenal","awayName":"Chelsea","start":start,"state":"NOT_STARTED"}
    outcome = {"id":103,"betOfferId":102,"eventParticipantId":104,"participant":"Fixture Tester",
        "status":"OPEN","changedDate":seen,"label":"Over 1.5","type":"OT_OVER","line":1500,"odds":1800}
    for market, expected in (
        ("Player shots", True),
        ("Player shots (Settled using Opta data)", True),
        ("Tester, Fixture shots (Settled using Opta data)", True),
        ("Player shots (Settled using another data)", False),
        ("Player shots (Settled using Opta data) (Settled using Opta data)", False),
        ("Player shots with left foot (Settled using Opta data)", False),
    ):
        offer = {"id":102,"eventId":101,"criterion":{"label":market},"outcomes":[outcome]}
        args = dict(detail={"events":[event]},brand="ub",observed_at=seen,
                    category="shots",market=market,player="Fixture Tester",line=1.5,odds=1.8)
        native = native_quote(event,offer,outcome,**args)
        assert native["_kambi_observation"]["line"] == 1.5
        assert native_quote(event,offer,dict(outcome,line=2000,label="Over 2"),**dict(args,line=2)) == {}
        row = dict(native,source="kambi_ub",match="Arsenal vs Chelsea",player="Fixture Tester",
                  line=1.5,odds=1.8,market=market,category="shots")
        fixture = {"fixture":{"id":801,"date":start,"status":{"short":"NS"}},
                   "teams":{"home":{"id":802,"name":"Arsenal"},"away":{"id":803,"name":"Chelsea"}}}
        calls=[]
        def get(path,params):
            calls.append(path)
            if path=="/fixtures": return [fixture]
            tid=params["team"]
            return [{"team":{"id":int(tid)},"players":[{"id":901,"name":"Fixture Tester"}]
                     if tid=="802" else [{"id":902,"name":"Other Player"}]}]
        assert attach_kambi_receipts([row],get=get,same_club=lambda a,b:a.casefold()==b.casefold(),
                                      now=now)["resolved"]==1
        assert len(calls)==3
        tree=ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
        names={"_ntr_market_line","_ntr_collect_prop","_ntr_ingest_provider_prop","run_pinnacle_props_bot"}
        defs={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names}
        converter=next(n for n in ast.walk(defs.pop("run_pinnacle_props_bot"))
                       if isinstance(n,ast.FunctionDef) and n.name=="_convert_extra_prop")
        pool=[]
        ns={"re":re,"receipt_fields":receipt_fields,"_NTR_BUILDER_PROP_POOL":pool,
            "_ntr_pool_norm":str.lower}
        exec(compile(ast.Module(body=[*defs.values(),converter],type_ignores=[]),"<actual pool>","exec"),ns)
        converted=ns["_convert_extra_prop"](row)
        converted["_cat"]="shots"
        ns["_ntr_ingest_provider_prop"](converted)
        assert len(pool)==1 and pool[0]["line"]==2
        before=dict(pool[0])
        lookup={}
        select_player_enrichment_candidates(pool,1,str.lower,now=now,model_lines=lookup)
        assert lookup==({id(pool[0]):1.5} if expected else {}), market
        assert pool[0]==before and pool[0]["quote_id"]==row["quote_id"]
        assert pool[0]["odds"]==row["odds"] and len(calls)==3
        assert pool[0]["market"]==f"Fixture Tester {market} Over 1.5"
        for unsupported in ("Player shots outside the box (Settled using Opta data)",
                            "Player shots including extra time (Settled using Opta data)"):
            assert native_quote(event,dict(offer,criterion={"label":unsupported}),outcome,**dict(args,market=unsupported))=={}
        for unsafe in (dict(pool[0],source="pinnacle"),dict(pool[0],quote_observed=False)):
            select_player_enrichment_candidates([unsafe],1,str.lower,now=now,model_lines=lookup)
            assert lookup=={}


def _run_model_plan(monkeypatch, rows, *, model_for, line_models, loaded, cap):
    import ast
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import Mock
    import netrattler_builder_engine as engine
    tree=ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef)
            and n.name=="_ntr_enrich_prop_pool_with_player_ml")
    load=Mock(return_value=loaded)
    predict=Mock(return_value=None)
    empirical=Mock(return_value=.60)
    neutral_context=Mock(side_effect=AssertionError("unmarked legacy model must not use neutral role override"))
    monkeypatch.setitem(sys.modules,"netrattler_ml_player",SimpleNamespace(
        load_player_models=load,predict_player_prop=predict,
        empirical_player_prop_probability=empirical,model_for=model_for,
        _LINE_MODELS=line_models,player_model_load_status=lambda:{},
        model_uses_neutral_elo=Mock(return_value=False),neutral_elo_model_context=neutral_context))
    monkeypatch.setitem(sys.modules,"netrattler_role_context",SimpleNamespace(
        load_team_elo=Mock(),team_elo=lambda *a:1500,favorite=lambda *a:None))
    monkeypatch.setattr(engine,"LEG_HISTORY",{})
    history=Mock()
    ns=dict(SUPABASE_URL="TEST",SUPABASE_KEY="TEST",
        env=lambda k, default=None: str(cap) if k=="NETRATTLER_FAST_PLAYER_ML_CAP" else default,
        normalize_team_name=str.lower,_supabase_game_log_stats=history,
        get_supabase_player_avg_stats=lambda p:{"shots":{"avg":2,"games":15}},_GL_DEBUG={})
    exec(compile(ast.Module(body=[fn],type_ignores=[]),"<actual planner>","exec"),ns)
    report=ns[fn.name](rows)
    neutral_context.assert_not_called()
    return report,load,predict,empirical,history


def test_history_only_plan_does_not_fetch_all_models_or_truncate(monkeypatch):
    from unittest.mock import Mock
    rows=[_legacy_enrichment("Player "+str(i)) for i in range(30)]
    model_for=Mock(return_value=None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={},loaded=17,cap=30)
    assert report["required_models"]==0 and report["models_loaded"]==0
    assert report["eligible"]==report["enriched"]==report["empirical"]==30
    load.assert_not_called()
    predict.assert_not_called()
    assert empirical.call_count==30
    history.assert_called_once()
    assert len(history.call_args.args[0])==30


def test_untrained_native_halfpoint_never_borrows_nearest_model(monkeypatch):
    from unittest.mock import Mock
    row=_enrichment_receipt(market="Example Player Shots Over 3.5",line=4)
    nearest=Mock(return_value="nearest_not_exact")
    report,load,predict,empirical,_=_run_model_plan(monkeypatch,[row],
        model_for=nearest,line_models={"shots":{2.5:"nearest_not_exact"}},loaded=1,cap=1)
    assert report["native_model_lines"]==1 and report["native_exact_candidates"]==0
    assert report["enriched"]==1 and report["required_models"]==0
    nearest.assert_not_called()
    load.assert_not_called()
    predict.assert_not_called()
    empirical.assert_called_once()
    assert empirical.call_args.args[1:3]==("shots",4.0)


def test_genuine_model_load_failure_keeps_existing_small_fallback(monkeypatch):
    from unittest.mock import Mock
    exact=_enrichment_receipt()
    rows=[exact]+[_legacy_enrichment("Player "+str(i)) for i in range(39)]
    model_for=Mock(side_effect=lambda cat,line:"exact" if line==1.5 else None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={"shots":{1.5:"exact"}},loaded=0,cap=40)
    load.assert_called_once()
    assert load.call_args.kwargs["model_names"]==["exact"]
    assert report["required_models"]==report["native_exact_candidates"]==1
    assert report["eligible"]==report["enriched"]==24
    assert report["receipt_selected"]==1
    assert empirical.call_count==24
    history.assert_called_once()
    assert len(history.call_args.args[0])==24


def test_name_keyed_enrichment_quarantines_resolved_native_homonyms():
    from netrattler_builder_engine import select_player_enrichment_candidates
    first = _enrichment_receipt()
    homonym = dict(first, player_id="88", quote_id="kambi:ub:40:41:42:84")
    anon = _legacy_enrichment(first["player"])
    unrelated = _legacy_enrichment("Other Player")
    stats = {}
    selected = select_player_enrichment_candidates([first, homonym, anon, unrelated],
                                                    4, str.lower, stats=stats)
    assert selected == [unrelated]
    assert stats["ambiguous_native_name"] == 3
    same_player_second_fixture = dict(first, fixture_id="101", quote_id="kambi:ub:50:51:52:43")
    selected = select_player_enrichment_candidates([first, same_player_second_fixture, anon], 3, str.lower)
    assert len(selected) == 2
    assert first in selected and same_player_second_fixture in selected


def test_actual_enrichment_removes_ambiguous_rows_before_downstream_builder(monkeypatch):
    from unittest.mock import Mock
    first = _enrichment_receipt(model_prob=.8, probability_source="model", games=15)
    homonym = dict(first, player_id="88", quote_id="kambi:ub:40:41:42:84")
    anonymous = _legacy_enrichment(first["player"], model_prob=.8, probability_source="model")
    rows = [first, homonym, anonymous]
    report, load, predict, empirical, history = _run_model_plan(
        monkeypatch, rows, model_for=Mock(return_value="test"), line_models={}, loaded=1, cap=3)
    assert rows == []
    assert report["ambiguous_native_name"] == 3
    assert report["eligible"] == report["enriched"] == 0
    for call in (load, predict, empirical, history):
        call.assert_not_called()


def _fallback_prefix_rows(verified, legacy):
    exact=[]
    for i in range(verified):
        player="Verified Player "+str(i)
        suffix=" (Settled using Opta data)" if i%2==0 else ""
        exact.append(_enrichment_receipt(player=player,player_id=str(100+i),
            quote_id=f"kambi:ub:40:41:42:{1000+i}",
            market=f"{player} Shots{suffix} Over 1.5"))
    anonymous=[_legacy_enrichment("Anonymous Player "+str(i),line=1.5) for i in range(legacy)]
    # Anonymous rows have larger histories and initially precede receipts.
    return anonymous+exact,exact,anonymous


def test_failed_load_keeps_all_preselected_verified_receipt_prefix(monkeypatch):
    from unittest.mock import Mock
    from netrattler_builder_engine import select_player_enrichment_candidates
    rows,exact,anonymous=_fallback_prefix_rows(32,10)
    stats={}
    chosen=select_player_enrichment_candidates(rows,40,str.lower,stats=stats)
    assert stats["receipt_selected"]==32 and len(chosen)==40
    assert all(row in exact for row in chosen[:32])
    assert all(row in anonymous for row in chosen[32:])
    model_for=Mock(side_effect=lambda cat,line:"exact" if line==1.5 else None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={"shots":{1.5:"exact"}},loaded=0,cap=40)
    load.assert_called_once()
    assert load.call_args.kwargs["model_names"]==["exact"]
    assert report["receipt_candidates"]==report["receipt_selected"]==32
    assert report["eligible"]==report["enriched"]==32
    assert empirical.call_count==predict.call_count==32
    history.assert_called_once()
    assert history.call_args.args[0]==[r["player"] for r in chosen[:32]]
    assert all(row["probability_source"]=="player_history" for row in exact)
    assert all("model_prob" not in row for row in anonymous)


def test_failed_load_prefix_does_not_increase_anonymous_cap(monkeypatch):
    from unittest.mock import Mock
    rows,exact,anonymous=_fallback_prefix_rows(20,20)
    model_for=Mock(side_effect=lambda cat,line:"exact" if line==1.5 else None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={"shots":{1.5:"exact"}},loaded=0,cap=40)
    load.assert_called_once()
    assert report["receipt_selected"]==20
    assert report["eligible"]==report["enriched"]==24
    assert empirical.call_count==24
    assert len(history.call_args.args[0])==24
    assert all(row["probability_source"]=="player_history" for row in exact)
    assert sum("model_prob" in row for row in anonymous)==4


def test_failed_legacy_only_load_preserves_original_24_cap(monkeypatch):
    from unittest.mock import Mock
    rows,exact,anonymous=_fallback_prefix_rows(0,40)
    model_for=Mock(side_effect=lambda cat,line:"exact" if line==1.5 else None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={"shots":{1.5:"exact"}},loaded=0,cap=40)
    load.assert_called_once()
    assert report["receipt_selected"]==0 and report["eligible"]==report["enriched"]==24
    assert empirical.call_count==24
    assert len(history.call_args.args[0])==24
    assert sum("model_prob" in row for row in anonymous)==24


def test_successful_load_keeps_all_original_selected_candidates(monkeypatch):
    from unittest.mock import Mock
    rows,exact,anonymous=_fallback_prefix_rows(32,10)
    before=[dict(r) for r in exact]
    model_for=Mock(side_effect=lambda cat,line:"exact" if line==1.5 else None)
    report,load,predict,empirical,history=_run_model_plan(monkeypatch,rows,
        model_for=model_for,line_models={"shots":{1.5:"exact"}},loaded=1,cap=40)
    load.assert_called_once()
    assert report["receipt_selected"]==32
    assert report["eligible"]==report["enriched"]==40
    assert empirical.call_count==predict.call_count==40
    history.assert_called_once()
    assert len(history.call_args.args[0])==40
    assert sum("model_prob" in row for row in anonymous)==8
    assert all(row[k]==old[k] for row,old in zip(exact,before)
               for k in ("market","line","odds","quote_id","quote_observed_at"))


def _native_coverage_rows():
    # Distinct exact synthetic quote IDs and players; no live source material.
    rows = []
    cases = [
        ("shots", "Shots (Settled using Opta data)", 2),
        ("shots", "Shots", 4),
        ("fouls", "Fouls", 2),
        ("saves", "Saves", 1),
        ("sot", "Shots on target", 1),
    ]
    for index, (category, label, count) in enumerate(cases):
        player = f"Synthetic Player {index}"
        rows.append(_enrichment_receipt(player=player, player_id=str(50+index),
            quote_id=f"kambi:ub:40:41:{70+index}:{80+index}", category=category,
            line=count, market=f"{player} {label} Over {count-.5:g}"))
    rows.append(_enrichment_receipt(player="Synthetic Other", category="shots",
        market="shots 1+", line=1, source="sgo_example", bookmaker="sgo_example",
        fixture_provider="sportsgameodds", quote_id="ev:outcome:example",
        fixture_id="ev", home_id="h", away_id="a", player_id="p",player_team_id="h"))
    rows.append(_legacy_enrichment("Synthetic Anonymous", odds=2, games=30))
    return rows


def test_native_coverage_only_counts_selected_receipts_and_fixed_contracts():
    from netrattler_builder_engine import select_player_enrichment_candidates
    import copy
    rows = _native_coverage_rows()
    old = copy.deepcopy(rows)
    stats, model_lines = {}, {}
    selected = select_player_enrichment_candidates(rows, 6, str.lower, stats=stats,
                                                    model_lines=model_lines)
    assert selected == rows[:6]
    assert rows == old
    assert stats["receipt_candidates"] == stats["receipt_selected"] == 6
    assert model_lines == {id(rows[0]):1.5, id(rows[1]):3.5, id(rows[4]):.5}
    assert stats["native_model_coverage"] == {
        "selected_shots_line_2":1, "selected_shots_line_4":1,
        "selected_fouls_line_2":1, "selected_saves_line_1":1,
        "selected_sot_line_1":1, "selected_shots_line_1":1,
        "translated_exact_native_line":3,
        "translation_kambi_label_not_supported":1,
        "translation_kambi_unsupported_name_prefixed":1,
        "translation_kambi_unsupported_contract_other_form":1,
        "translation_category_not_supported":1,
        "translation_over_contract_not_supported":1,
    }
    assert "Synthetic" not in str(stats["native_model_coverage"])
    assert "kambi:" not in str(stats["native_model_coverage"])


def test_native_coverage_plan_preserves_exact_trained_and_untrained_model_paths(monkeypatch):
    from unittest.mock import Mock
    rows = _native_coverage_rows()
    model_for = Mock(side_effect=lambda category, line:
        "trained_shot" if (category, line) == ("shots", 1.5)
        else "not_exact" if (category, line) == ("sot", .5) else None)
    report, load, predict, empirical, history = _run_model_plan(monkeypatch, rows,
        model_for=model_for,
        line_models={"shots":{1.5:"trained_shot",2.5:"another"}, "sot":{.5:"trained_sot"}},
        loaded=1, cap=6)
    coverage = report["native_model_coverage"]
    assert coverage["translated_exact_native_line"] == 3
    assert coverage["translated_line_not_trained"] == 1
    assert coverage["translated_exact_model_not_selected"] == 1
    assert coverage["translated_exact_model_selected"] == 1
    assert report["required_models"] == report["native_exact_candidates"] == 1
    assert report["eligible"] == report["enriched"] == report["receipt_selected"] == 6
    load.assert_called_once()
    assert load.call_args.kwargs["model_names"] == ["trained_shot"]
    predict.assert_called_once()
    assert predict.call_args.args[1:3] == ("shots",1.5)
    assert empirical.call_count == 6
    history.assert_called_once()


def test_exact_kambi_surname_first_residual_requires_same_receipt_bound_player():
    from netrattler_builder_engine import select_player_enrichment_candidates
    good=_enrichment_receipt(player="Florian Lejeune", category="sot",
        market="Florian Lejeune Lejeune, Florian shots on target (Settled using Opta data) Over 1.5")
    before=dict(good); lookup={}; stats={}
    assert select_player_enrichment_candidates([good],1,str.lower,model_lines=lookup,stats=stats)==[good]
    assert lookup=={id(good):1.5} and good==before
    assert stats["native_model_coverage"]["translation_kambi_exact_surname_first"]==1
    assert stats["native_model_coverage"]["translated_exact_native_line"]==1
    for changes in (
        {"market":"Florian Lejeune Lejeune, Other shots on target (Settled using Opta data) Over 1.5"},
        {"market":"Florian Lejeune Lejeune, Florian shots outside the box (Settled using Opta data) Over 1.5"},
        {"market":"Florian Lejeune Lejeune, Florian shots on target including extra time Over 1.5"},
        {"market":"Florian Lejeune Lejeune, Florian shots on target (Settled using Opta data) (Settled using Opta data) Over 1.5"},
        {"market":"Florian Lejeune Lejeune, Florian shots Over 1.5"},
        {"market":"Lejeune, Florian shots on target Over 1.5"},
        {"market":"Florian Lejeune Lejeune, Florian shots on target Over 2.5"},
        {"player":"Florian de Lejeune","market":"Florian de Lejeune Lejeune, Florian de shots on target Over 1.5"},
        {"source":"pinnacle"}, {"quote_observed":False}, {"quote_id":"unverified"}, {"player_team_id":"999"},
    ):
        row=dict(good,**changes); snapshot=dict(row)
        select_player_enrichment_candidates([row],1,str.lower,model_lines=lookup,stats=stats)
        assert lookup=={} and row==snapshot,changes
        assert not stats["native_model_coverage"].get("translation_kambi_exact_surname_first")
    other=dict(good,player_id="99",quote_id="kambi:ub:40:41:42:84")
    assert select_player_enrichment_candidates([good,other],2,str.lower,model_lines=lookup)==[]
    assert lookup=={}
