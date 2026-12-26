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
    monkeypatch.setitem(sys.modules, "netrattler_ml_player", SimpleNamespace(
        load_player_models=model_load, predict_player_prop=predict,
        empirical_player_prop_probability=empirical, model_for=lambda *a: "test_model",
        player_model_load_status=lambda: {}))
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
