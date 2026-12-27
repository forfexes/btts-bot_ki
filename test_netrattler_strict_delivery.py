import ast
from io import BytesIO
from PIL import ImageDraw
from netrattler_stadium_portrait import load_master
from pathlib import Path
from unittest.mock import Mock
from test_netrattler_goal_corner_names import GoalCornerNamesOnlyTests
from netrattler_strict_delivery import send_regular,scorer_eligible,verified_regular_payload

def test_wrong_player_and_post_shrink_probability():
    assert not scorer_eligible({"match":"Bolton Wanderers FC vs West Bromwich Albion FC","player":"Felix Horn Myhre","team":"","odds":5.2,"probability":22,"_source":"Pinnacle"})[0]
    assert not scorer_eligible({"match":"Bolton Wanderers FC vs West Bromwich Albion FC","player":"QA ONLY","team":"Bolton Wanderers FC","odds":5.2,"probability":22,"_source":"Pinnacle"})[0]

def test_missing_source_or_kickoff_never_sends():
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"probability":56,"time":"21:50"}
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    assert send_regular(cards,"QA","QA","over25",{**tip,"bookmaker":"Pinnacle"},"2099-11-25") is None
    cards.render_card.assert_not_called()
    cards._send_photo.assert_not_called()

def test_photo_receipt_only():
    cards=Mock()
    cards.render_card.return_value=_master_png(tight=True,bright=True)
    cards._send_photo.return_value=123
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle","commence_time":"2099-11-25T18:00:00Z"}
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25")==123
    cards.save_card.assert_called_once()
    cards._send_photo.return_value=True
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None

def test_actual_bot_has_no_original_mode_text_fallback():
    source=Path("btts_bot.py").read_text()
    tree=ast.parse(source)
    for node in (n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="send_top_tips"):
        code=ast.get_source_segment(source,node)
        assert "msg_id = send_regular" in code
    assert 'if not _smid and env("NETRATTLER_ORIGINAL_ONLY", "0") != "1"' in source
    assert "_cmid = send_telegram(_cmsg, group_corners)" not in source
    assert 'an_drop_post_shrink_' in source


def _master_png(alter_header=False, blank=False, incomplete=False, tight=False, bright=False, alter_side=False):
    if bright:
        from netrattler_bright_background import load_bright_master
        image=load_bright_master().convert("RGB")
    else:
        image=load_master()
    if tight:
        from netrattler_stadium_portrait import TIGHT_DIMENSIONS
        image=image.crop((0,0,*TIGHT_DIMENSIONS))
    if not blank:
        draw=ImageDraw.Draw(image)
        draw.rectangle((250,450,350,550),fill=(255,0,255))
        if not incomplete:
            if tight:
                draw.rectangle((250,590,350,650),fill=(255,0,255))
                draw.rectangle((250,975,350,1005),fill=(255,0,255))
            else:
                draw.rectangle((250,850,350,950),fill=(255,0,255))
    if alter_header:
        ImageDraw.Draw(image).rectangle((0,0,50,50),fill=(255,0,255))
    if alter_side:
        ImageDraw.Draw(image).rectangle((0,320,4,330),fill=(255,0,255))
    out=BytesIO()
    image.save(out,format="PNG")
    return out.getvalue()

def test_outgoing_invalid_or_altered_png_never_sends():
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T18:00:00Z"}
    assert verified_regular_payload(_master_png())
    assert verified_regular_payload(_master_png(tight=True))
    for payload in (b"not PNG",_master_png(True),_master_png(blank=True),_master_png(incomplete=True),
                    _master_png(True,tight=True),_master_png(blank=True,tight=True),
                    _master_png(incomplete=True,tight=True)):
        assert not verified_regular_payload(payload)
        cards.render_card.return_value=payload
        assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    cards.render_card.return_value=_master_png()  # valid old layout, wrong for new Over 2.5 sends
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    cards._send_photo.assert_not_called()
    cards.save_card.assert_not_called()


def test_already_started_fixture_never_renders_or_sends():
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2000-01-01T18:00:00Z"}
    assert send_regular(cards,"QA","QA","over25",tip,"2000-01-01") is None
    cards.render_card.assert_not_called()
    cards._send_photo.assert_not_called()
    cards.save_card.assert_not_called()


def test_conflicting_kickoff_evidence_blocks_before_render():
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T18:00:00Z",
         "kickoff_utc":"2099-11-25T19:00:00Z"}
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    cards.render_card.assert_not_called()
    cards._send_photo.assert_not_called()

def test_equivalent_timezone_offsets_do_not_conflict():
    cards=Mock()
    cards.render_card.return_value=_master_png(tight=True,bright=True)
    cards._send_photo.return_value=123
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T18:00:00Z",
         "kickoff_utc":"2099-11-25T19:00:00+01:00"}
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25")==123


def test_wrong_fixture_day_blocks_before_render():
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T23:30:00Z"}
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    cards.render_card.assert_not_called()
    cards._send_photo.assert_not_called()
    cards.render_card.return_value=_master_png(tight=True,bright=True)
    cards._send_photo.return_value=123
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-26")==123


def test_builder_pool_keeps_complete_quote_and_club_evidence():
    import ast
    from pathlib import Path
    source = Path("btts_bot.py").read_text()
    tree = ast.parse(source)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in {"_ntr_pool_norm", "_ntr_collect_prop"}]
    ns = {"_NTR_BUILDER_PROP_POOL": [], "normalize_team_name": lambda x: str(x or "").lower(),
          "functools": __import__("functools")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<pool>", "exec"), ns)
    collect = ns["_ntr_collect_prop"]
    evidence = dict(fixture_id="f1", home_id="h1", away_id="a1",
                    player_id="p1", player_team_id="h1", quote_id="q1",
                    quote_observed_at="2099-11-26T18:00:00Z",
                    quote_observed=True, odds_observed=True, price_estimated=False)
    args = ("QA Player", "QA Home", "QA Home vs QA Away", "QA", "Shots 2+")
    collect(*args, category="shots", line=2, odds=1.8, source="Pinnacle",
            kickoff="2099-11-26T19:00:00Z", source_receipt=evidence)
    collect(*args, category="shots", line=2, odds=2.1, source="anonymous",
            probability=.9, hit_rate=.8, games=15)
    row, anonymous = ns["_NTR_BUILDER_PROP_POOL"]
    assert row["odds"] == 1.8 and row["source"] == "Pinnacle"
    assert all(row[k] == v for k, v in evidence.items())
    assert row["probability"] == row["hit_rate"] == row["games"] == 0
    assert anonymous["odds"] == 2.1 and anonymous.get("quote_id") is None
    assert (anonymous["probability"], anonymous["hit_rate"], anonymous["games"]) == (.9, .8, 15)
    collect("QA Player", "QA Away", "QA Home vs QA Away", "QA", "Shots 2+",
            category="shots", line=2, odds=1.9, source="Pinnacle")
    assert len(ns["_NTR_BUILDER_PROP_POOL"]) == 3
    assert row["team"] == "QA Home"

    # Run the same real production entrypoint against complete native tuple
    # conflicts, partial claims, both arrival orders, and a true duplicate.
    native = dict(evidence, fixture_provider="apifootball",
                  kickoff="2099-11-26T19:00:00Z")
    for other in (dict(native, fixture_id="f2", kickoff="2099-11-27T19:00:00Z"),
                  dict(native, player_id="p2"), dict(native, fixture_provider="other"),
                  dict(native, home_id="a1", away_id="h1"),
                  {"fixture_id":"f2", "player_id":"p1"},
                  {"fixture_id":"f1", "player_id":"p1"}, {}):
        for first, second in ((native, other), (other, native)):
            ns["_NTR_BUILDER_PROP_POOL"].clear()
            collect(*args, category="shots", line=2, odds=1.8, source="Pinnacle",
                    probability=.7, games=15, source_receipt=first)
            collect(*args, category="shots", line=2, odds=2.1, source="Pinnacle",
                    source_receipt=second)
            first_row, second_row = ns["_NTR_BUILDER_PROP_POOL"]
            assert second_row["probability"] == second_row["games"] == 0
            assert first_row["probability"] == .7 and first_row["games"] == 15
            for actual, original in ((first_row, first), (second_row, second)):
                assert all(actual.get(k) == original.get(k)
                           for k in ("fixture_id", "player_id", "quote_id"))

    ns["_NTR_BUILDER_PROP_POOL"].clear()
    collect(*args, category="shots", line=2, odds=1.8, source="Pinnacle",
            games=15, source_receipt=native)
    collect(*args, category="shots", line=2, odds=1.9, source="Pinnacle",
            source_receipt=dict(native, kickoff="2099-11-26T20:00:00+01:00", quote_id="q2"))
    duplicate, = ns["_NTR_BUILDER_PROP_POOL"]
    assert duplicate["quote_id"] == "q2" and duplicate["games"] == 15


def test_builder_normalization_prefers_original_receipt(monkeypatch):
    from netrattler_builder_engine import normalize_prop, deduplicate_props
    monkeypatch.setenv("NETRATTLER_BUILDER_STRICT_EDGE", "false")
    base = dict(player="QA Athlete", team="QA Home", match="QA Home vs QA Away",
                market="Shots 2+", category="shots", line=2, odds=1.8,
                source="Pinnacle", probability=0.8)
    verified = dict(base, fixture_id="f1", home_id="h1", away_id="a1",
                    player_id="p1", player_team_id="h1", quote_id="q1",
                    quote_observed_at="2099-11-26T18:00:00Z",
                    commence_time="2099-11-26T19:00:00Z", odds_observed=True)
    leg = normalize_prop(verified)
    assert leg is not None and leg.player_team_id == "h1"
    assert leg.kickoff == verified["commence_time"]
    selected, = deduplicate_props([verified, dict(base, odds=2.1)])
    assert selected.quote_id == "q1" and selected.odds == 1.8


def test_corner_photo_failure_never_sends_legacy_text(monkeypatch):
    import sys
    from types import SimpleNamespace
    source = Path("btts_bot.py").read_text()
    tree = ast.parse(source)
    branches = [n for n in ast.walk(tree) if isinstance(n, ast.If)
                and ast.unparse(n.test) == "corners_tips and group_corners"]
    assert len(branches) == 1
    block = compile(ast.Module(body=branches, type_ignores=[]), "<corner-transport>", "exec")
    for original_only in ("0", "1"):
        monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", original_only)
        for failed in (False, True):
            send = Mock(side_effect=RuntimeError("render failed") if failed else None,
                        return_value=None)
            monkeypatch.setitem(sys.modules, "netrattler_corner_cards",
                                SimpleNamespace(send_corner_card=send))
            tip = {"match": "Watford FC vs Blackburn Rovers FC", "time": "Zeit nicht bestätigt"}
            namespace = dict(corners_tips=[tip], group_corners="QA",
                             TELEGRAM_TOKEN="QA", target_date="2099-11-26",
                             log=Mock(), send_telegram=Mock(), mark_tip_sent=Mock(),
                             format_corners_message=Mock(), save_to_supabase=Mock())
            exec(block, namespace)
            send.assert_called_once()
            for name in ("send_telegram", "mark_tip_sent", "format_corners_message", "save_to_supabase"):
                namespace[name].assert_not_called()
            assert tip["time"] == "Zeit nicht bestätigt"


def test_new_1x2_send_stamps_compact_layout_version_before_and_after_send():
    from netrattler_stadium_portrait import ONE_X_TWO_VERSION, can_edit_regular_layout
    cards=Mock()
    cards.render_card.return_value=_master_png(bright=True)
    cards._send_photo.return_value=123
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T18:00:00Z","selection":"1"}
    assert send_regular(cards,"QA","QA","1x2",tip,"2099-11-25")==123
    entries=cards.render_card.call_args.args[0]
    assert entries[0][1]["card_template_version"]==ONE_X_TWO_VERSION+"-bright-20261224"
    assert can_edit_regular_layout("1x2", ONE_X_TWO_VERSION)
    assert can_edit_regular_layout("1x2", entries[0][1]["card_template_version"])
    assert cards.save_card.call_args.args[2]==entries
    assert "card_template_version" not in tip

def test_bright_regular_gate_rejects_blank_old_corrupt_or_incomplete_photo():
    from netrattler_stadium_portrait import TIGHT_DIMENSIONS
    cards=Mock()
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":"2099-11-25T18:00:00Z"}
    good=_master_png(tight=True,bright=True)
    assert verified_regular_payload(good,expected_dimensions=TIGHT_DIMENSIONS,bright=True)
    for bad in (_master_png(tight=True),_master_png(tight=True,bright=True,blank=True),
                _master_png(tight=True,bright=True,incomplete=True),
                _master_png(tight=True,bright=True,alter_header=True),
                _master_png(tight=True,bright=True,alter_side=True),
                _master_png(bright=True)):
        assert not verified_regular_payload(bad,expected_dimensions=TIGHT_DIMENSIONS,bright=True)
        cards.render_card.return_value=bad
        assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25") is None
    cards._send_photo.assert_not_called()
    cards.save_card.assert_not_called()
    cards.render_card.return_value=good
    cards._send_photo.return_value=123
    assert send_regular(cards,"QA","QA","over25",tip,"2099-11-25")==123

def test_stats_bright_send_and_edit_reject_wrong_or_blank_card():
    from unittest.mock import patch
    from netrattler_stadium_portrait import regular_card_version
    import netrattler_stats_match_cards as cards
    import os
    day="2099-11-25"
    tip={"match":"QA HOME vs QA AWAY","oddsYes":2.56,"bookmaker":"Pinnacle",
         "commence_time":day+"T18:00:00Z","selection":"YES"}
    good=_master_png(tight=True,bright=True)
    bad=(_master_png(tight=True),_master_png(tight=True,bright=True,blank=True))
    with patch.dict(os.environ,{"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1",
                               "NETRATTLER_ORIGINAL_ONLY":"0","ENABLE_STATS_MATCH_CARDS":"1",
                               "STATS_MATCH_CARDS_SEND_DELAY_SEC":"0","CREST_PREFETCH_BUDGET_SEC":"0",
                               "SUPABASE_URL":"","SUPABASE_KEY":"","SUPABASE_SERVICE_ROLE_KEY":""}), \
         patch.object(cards,"select_cards",return_value=[[("over25",tip)]]), \
         patch.object(cards,"_crest_cache_load"),patch.object(cards,"_crest_cache_save"), \
         patch.object(cards,"_existing_card_signatures",return_value=set()), \
         patch.object(cards,"render_card") as render,patch.object(cards,"_send_photo",return_value=123) as send, \
         patch.object(cards,"save_card") as save:
        for payload in bad:
            render.return_value=payload
            assert cards.send_cards({"over25":[tip]},day,"QA","QA")==0
        send.assert_not_called();save.assert_not_called()
        render.return_value=good
        assert cards.send_cards({"over25":[tip]},day,"QA","QA")==1
        entries=render.call_args.args[0]
        assert entries[0][1]["card_template_version"]==regular_card_version("over25")
        assert save.call_args.args[2]==entries
        assert "card_template_version" not in tip
    # Re-render the same saved original message; a failed image gate must
    # not call Telegram or write settlement status.
    record={"card_id":"offline-card", "chat_id":"QA","message_id":123,
            "card_date":day,"match":tip["match"],"entries":entries,"result":{}}
    resp=Mock(ok=True);resp.json.return_value=[record]
    result={"match":tip["match"],"status":"win","tip_date":day,"ft":"2-1"}
    with patch.dict(os.environ,{"NETRATTLER_BLOCK_OVERPAINTED_MASTERS":"1","ENABLE_RESULT_IN_CARD":"1"}), \
         patch.object(cards,"_sb",return_value=("https://test.invalid/netrattler_match_cards",{})), \
         patch.object(cards,"_crest_cache_load"),patch.object(cards,"_result_matches_card_entry",return_value=True), \
         patch.object(cards.requests,"get",return_value=resp),patch.object(cards.requests,"post"), \
         patch.object(cards.requests,"patch") as write,patch.object(cards.time,"sleep"), \
         patch.object(cards,"render_card") as render,patch.object(cards,"_edit_photo",return_value=True) as edit:
        for payload in bad:
            render.return_value=payload
            assert cards.update_cards_with_results("QA",[result])==0
        edit.assert_not_called();write.assert_not_called()
        render.return_value=good
        assert cards.update_cards_with_results("QA",[result])==1
        assert edit.call_args.args[1:3]==("QA",123)
        write.assert_called_once()


def _dedup_source_row(**updates):
    row = dict(player="QA Athlete", team="QA Home", match="QA Home vs QA Away",
               market="Shots 2+", category="shots", line=2, odds=1.8,
               source="Pinnacle", probability=0.8, fixture_provider="apifootball",
               fixture_id="801", home_id="802", away_id="803", player_id="901",
               player_team_id="802", quote_id="q1",
               quote_observed_at="2099-11-26T18:00:00Z",
               commence_time="2099-11-26T19:00:00Z", odds_observed=True)
    row.update(updates)
    return row


def test_builder_dedup_same_proved_athlete_distinct_fixtures_survive():
    from netrattler_builder_engine import deduplicate_props
    a = _dedup_source_row()
    b = _dedup_source_row(fixture_id="804", home_id="805", away_id="806",
                          player_team_id="805", match="QA New vs QA Opponent",
                          team="QA New", quote_id="q2", odds=2.1)
    legs = deduplicate_props([a,b])
    assert {(x.fixture_id,x.player_id,x.quote_id,x.odds) for x in legs} == {
        ("801","901","q1",1.8),("804","901","q2",2.1)}
    assert legs == deduplicate_props([b,a])
    # Alias/UTC-offset spellings of one exact fixture still collapse.
    alias = dict(a, match="QA Home FC vs QA Away", quote_id="q3", odds=2.4,
                 commence_time="2099-11-26T20:00:00+01:00")
    selected, = deduplicate_props([a,alias])
    assert selected.quote_id in {"q1","q3"}


def test_builder_dedup_homonyms_or_unknown_namespace_fail_closed():
    from netrattler_builder_engine import deduplicate_props
    a = _dedup_source_row()
    homonym = _dedup_source_row(fixture_id="804", home_id="805", away_id="806",
                              player_id="999", player_team_id="805",
                              team="QA Other", match="QA Other vs QA Opponent",
                              quote_id="q2", category="sot", market="Shots on target 2+")
    assert not deduplicate_props([a,homonym])
    same_unknown = dict(homonym, player_id="901", category="shots", market="Shots 2+")
    assert not deduplicate_props([dict(a, fixture_provider=""),
                                  dict(same_unknown, fixture_provider="")])
    assert not deduplicate_props([a,dict(same_unknown, fixture_provider="other")])
    # Existing legacy rows still collapse; no proof created.
    unverified = {k:v for k,v in a.items() if k not in {
        "fixture_id","fixture_provider","home_id","away_id","player_id",
        "player_team_id","quote_id","odds_observed","quote_observed_at"}}
    selected, = deduplicate_props([unverified,dict(unverified, odds=2.1)])
    assert not selected.quote_id and selected.odds_observed is None


def test_builder_dedup_conflicting_fixture_or_card_terms_declined():
    from netrattler_builder_engine import deduplicate_props
    a = _dedup_source_row()
    assert not deduplicate_props([a,dict(a, home_id="999")])
    assert not deduplicate_props([a,dict(a, fixture_id="999")])
    booked = dict(a, category="yellow_cards", line=0.5, market="Player to be booked",
                  provider_contract="regular_binary_yes")
    yellow = dict(booked, quote_id="q2", odds=2.2, market="Yellow cards")
    assert not deduplicate_props([booked,yellow])
    assert not deduplicate_props([booked,dict(booked, provider_contract="regular_count_over")])
    assert not deduplicate_props([booked,dict(booked, provider_contract="")])
    identical = dict(booked, quote_id="q3", source="kambi_ub", odds=2.2)
    picked, = deduplicate_props([booked,identical])
    assert picked in deduplicate_props([identical,booked])
    assert (picked.quote_id,picked.source,picked.odds) in {
        ("q1","Pinnacle",1.8),("q3","kambi_ub",2.2)}


def test_card_history_empty_or_complete_candidates_skip_loaders():
    from copy import deepcopy
    from unittest.mock import patch
    import netrattler_stats_match_cards as cards
    complete = {"match":"QA Home vs QA Away", "homeForm":"WDL"}
    for tips in ({}, {"btts":[], "over25":None, "1x2":()},
                 {"btts":[complete, None, {"match":"invalid"}]}):
        original = deepcopy(tips)
        with patch.dict(cards.os.environ, {"ENABLE_CARD_HISTORY":"true"}), \
             patch.dict(cards.STATS, {"history_ctx":99}), \
             patch.object(cards, "_load_results") as results, \
             patch.object(cards, "_load_github_matches") as github, \
             patch.object(cards, "_load_history_from_supabase") as supabase:
            log = Mock()
            assert cards.attach_history_context(tips, log=log) == 0
            assert cards.STATS["history_ctx"] == 0
            log.assert_called_once()
            results.assert_not_called()
            github.assert_not_called()
            supabase.assert_not_called()
        assert tips == original


def test_card_history_eligible_rows_preserve_history_fields_and_single_enrichment():
    from unittest.mock import patch
    import netrattler_stats_match_cards as cards
    row = {"match":"QA Home vs QA Away", "exp_goals_home":2.75}
    already = {"match":"QA Home vs QA Away", "homeForm":"DDD"}
    original = dict(already)
    # Same dict in more than one market must not be enriched twice.
    tips = {"btts":[row], "over25":[row, already]}
    rows = [{"match_date":f"2026-12-{day:02d}", "home_team":"QA Home",
             "away_team":"QA Away", "home_score":2, "away_score":1}
            for day in (1, 2, 3)]
    other = {"match_date":"2026-12-03", "home_team":"Other Home",
             "away_team":"Other Away", "home_score":2, "away_score":3}
    with patch.dict(cards.os.environ, {"ENABLE_CARD_HISTORY":"true"}), \
         patch.dict(cards.STATS, {}), \
         patch.object(cards, "_load_results", return_value=rows) as results, \
         patch.object(cards, "_load_github_matches", return_value=[other]) as github, \
         patch.object(cards, "_load_history_from_supabase", return_value=[]) as supabase:
        assert cards.attach_history_context(tips, log=Mock()) == 1
        results.assert_called_once_with()
        github.assert_called_once()
        supabase.assert_called_once()
        assert cards.STATS["history_ctx"] == 1
    assert row["homeForm"] == "WWW" and row["awayForm"] == "LLL"
    assert row["h2h_matches"] == 3 and row["h2h_btts"] == "3/3"
    assert row["exp_goals_home"] == 2.75 and already == original


def test_card_history_opaque_iterable_not_consumed_by_prefilter():
    from unittest.mock import patch
    import netrattler_stats_match_cards as cards
    row = {"match":"QA Home vs QA Away"}
    rows = [{"match_date":f"2026-12-{day:02d}", "home_team":"QA Home",
             "away_team":"QA Away", "home_score":1, "away_score":0}
            for day in (1, 2, 3)]
    with patch.dict(cards.os.environ, {"ENABLE_CARD_HISTORY":"true"}), \
         patch.dict(cards.STATS, {}), \
         patch.object(cards, "_load_results", return_value=rows), \
         patch.object(cards, "_load_github_matches", return_value=[]), \
         patch.object(cards, "_load_history_from_supabase", return_value=[]):
        assert cards.attach_history_context({"btts":iter([row])}, log=Mock()) == 1
    assert row["homeForm"] == "WWW"


def test_card_history_disabled_preserves_no_load():
    from unittest.mock import patch
    import netrattler_stats_match_cards as cards
    with patch.dict(cards.os.environ, {"ENABLE_CARD_HISTORY":"false"}), \
         patch.object(cards, "_load_results") as results, \
         patch.object(cards, "_load_github_matches") as github, \
         patch.object(cards, "_load_history_from_supabase") as supabase:
        assert cards.attach_history_context({"btts":[{"match":"QA Home vs QA Away"}]}, log=Mock()) == 0
        results.assert_not_called()
        github.assert_not_called()
        supabase.assert_not_called()



def _correlated_tip(*, historical=False):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    kickoff = now - timedelta(hours=2) if historical else now + timedelta(hours=2)
    kickoff = kickoff.replace(microsecond=0)
    tip = dict(match="QA HOME vs QA AWAY", league="OFFLINE QA - KEIN ECHTER TIPP",
               market="combo", tip="BTTS + Over 2.5", selection="YES",
               bookmaker="QA_TEST_SOURCE", odds_observed=True, combined_odds_observed=True,
               quote_id="QA-NATIVE-123", combined_quote_id="QA-NATIVE-123",
               combined_odds=2.56, odds=2.56, oddsYes=2.56,
               quote_market="btts_over_2_5", quote_selection="yes", quote_period=0,
               quote_line=2.5, quote_fixture_id=123, fixture_id=123,
               fixture_provider="QA_NATIVE_FIXTURE", home_id=11, away_id=22,
               quote_observed_at=(kickoff-timedelta(hours=1) if historical
                                  else now-timedelta(minutes=15)).isoformat(),
               commence_time=kickoff.isoformat(), probability=64)
    from zoneinfo import ZoneInfo
    return tip, kickoff.astimezone(ZoneInfo("Europe/Zurich")).date().isoformat()


def test_correlated_actual_layout_delivery_and_original_result(monkeypatch):
    from unittest.mock import patch
    from PIL import Image, ImageChops
    from test_netrattler_stadium_portrait import _crest_bytes
    import netrattler_stats_match_cards as cards
    import netrattler_correlated_combo_card as C
    import netrattler_one_x_two_card as O
    import netrattler_bright_background as B
    import netrattler_stadium_portrait as S
    from netrattler_strict_delivery import send_correlated_combo
    import requests
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    tip, day = _correlated_tip()
    reply = Mock(ok=True)
    reply.json.return_value = {"ok": True, "result": {"message_id": 987}}
    with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=AssertionError("no live traffic")), \
         patch("netrattler_correlated_observation.trusted_correlated_receipt", return_value=True), \
         patch.object(cards, "_badge_bytes", side_effect=_crest_bytes), \
         patch.object(cards, "_prime_exact_crest_cache"), \
         patch.object(cards, "save_card") as save, \
         patch.object(cards.requests, "post", return_value=reply) as post, \
         patch.object(O, "_text", wraps=O._text) as labels:
        assert send_correlated_combo(cards, "QA", "-123", tip, day) == 987
        post.assert_called_once()
        assert post.call_args.args[0].endswith("/sendPhoto")
        saved = save.call_args.args[2][0][1]
        assert saved["card_template_version"] == C.VERSION
        assert saved["combined_quote_id"] == tip["combined_quote_id"]
        assert "card_template_version" not in tip
        words = [str(call.args[2]) for call in labels.call_args_list]
        assert words.count("QUOTE") == 1
        assert words.count("2.56") == 1
        assert {"BTTS + OVER 2.5", "JA · BEIDE TREFFEN + ÜBER 2.5 TORE",
                "QA_TEST_SOURCE", "@prophunter", "OFFEN"} <= set(words)
        raw = cards.render_card([("combo", saved)], day)
        assert C.verified_payload(raw)
        im = Image.open(BytesIO(raw)).convert("RGB")
        assert im.size == S.TIGHT_DIMENSIONS
        bright = B.load_bright_master().convert("RGB")
        for box in (B.HEADER, (0,350,23,900),(1099,350,1122,900)):
            assert not ImageChops.difference(im.crop(box), bright.crop(box)).getbbox()
        # The same geometry/floating crests as ordinary approved BTTS must
        # remain pixel-identical where only title/selection are not drawn.
        btts = dict(saved, market="btts", tip="YES", selection="YES",
                    card_template_version=S.regular_card_version("btts"))
        regular = Image.open(BytesIO(cards.render_card([("btts", btts)], day))).convert("RGB")
        for box in ((0,0,1122,248),(0,350,1122,550),(0,735,1122,1122)):
            assert not ImageChops.difference(im.crop(box), regular.crop(box)).getbbox()

        old, old_day = _correlated_tip(historical=True)
        old["card_template_version"] = C.VERSION
        old["date"] = old_day
        result = dict(match=old["match"], group="combo", fixture_id=123,
                      fixture_provider=old["fixture_provider"], date=old_day,
                      odds=2.56, status="win", ft="2-1")
        settled = cards.render_card([("combo", old)], old_day, {"marks":{"0":"win"},"ft":"2-1"})
        assert C.verified_payload(settled)
        assert "GEWONNEN · 2:1" in [str(call.args[2]) for call in labels.call_args_list]
        assert not C.result_matches(old, dict(result, ft="1-1"))
        assert not C.result_matches(old, dict(result, group="btts"))
        assert not C.result_matches(old, dict(result, fixture_id=333))
        assert not C.result_matches(old, dict(result, fixture_id=None))
        assert not C.result_matches(old, dict(result, fixture_provider=None))
        assert not C.result_matches(old, dict(result, fixture_provider="WRONG_NAMESPACE"))
        assert C.result_matches(old, result)
        # Actual result entrypoint edits only the new version and original ID.
        existing = [{"card_id":1,"chat_id":"-123","message_id":987,"match":old["match"],
                     "card_date":old_day,"entries":[["combo",old]]},
                    {"card_id":2,"chat_id":"-123","message_id":988,"match":old["match"],
                     "card_date":old_day,"entries":[["combo",dict(old,card_template_version="legacy")]]}]
        get_reply = Mock(ok=True); get_reply.json.return_value = existing
        with patch.object(cards,"_sb",return_value=("QA",{})), \
             patch.object(cards,"_crest_cache_load"), \
             patch.object(cards.requests,"get",return_value=get_reply), \
             patch.object(cards.requests,"patch") as persist, \
             patch.object(cards,"_edit_photo",return_value=True) as edit, \
             patch.object(cards.time,"sleep"):
            assert cards.update_cards_with_results("QA",[result]) == 1
            assert edit.call_count == 1 and edit.call_args.args[2] == 987
            assert C.verified_payload(edit.call_args.args[3])
            persist.assert_called_once()


def test_correlated_diagnostic_formula_old_layout_and_wrong_day_never_send(monkeypatch):
    from unittest.mock import patch
    import netrattler_stats_match_cards as cards
    import netrattler_correlated_combo_card as C
    from netrattler_strict_delivery import send_correlated_combo
    from netrattler_correlated_observation import OBSERVATION
    import requests
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    tip, day = _correlated_tip()
    for changes in (
        {"combined_odds_observed":False}, {"combined_quote_id":None},
        {"oddsYes":1.95}, {"combined_quote_calculated":True},
        {"quote_line":3.5}, {"quote_period":1}, {"selection":"NO"},
        {"card_template_version":"legacy"}, {"legs":[{"odds":2.56}]},
        {"quote_id":None, OBSERVATION: {"status":"observed_source_evidence_only_not_public_quote_receipt"}},
    ):
        with patch.object(requests.adapters.HTTPAdapter,"send",side_effect=AssertionError("no network")), \
             patch("netrattler_correlated_observation.trusted_correlated_receipt",return_value=True), \
             patch.object(cards,"render_card") as render, \
             patch.object(cards,"_send_photo") as send, \
             patch.object(cards,"save_card") as save:
            assert send_correlated_combo(cards,"QA","-123",dict(tip,**changes),day) is None
            render.assert_not_called(); send.assert_not_called(); save.assert_not_called()
    fake = Mock()
    # Receipt shape alone is not authorization, even when every scalar exists.
    assert send_correlated_combo(fake,"QA","-123",tip,day) is None
    fake.render_card.assert_not_called()
    with patch.object(cards,"_badge_bytes",side_effect=AssertionError("no assets before authority")):
        try:
            cards.render_card([("combo",dict(tip,card_template_version=C.VERSION))],day)
            raise AssertionError("untrusted direct render succeeded")
        except ValueError as exc:
            assert "authorized correlated quote" in str(exc)
    with patch("netrattler_correlated_observation.trusted_correlated_receipt",return_value=True):
        assert send_correlated_combo(fake,"QA","-123",tip,"2000-01-01") is None
        fake.render_card.assert_not_called()
        fake.render_card.return_value = _master_png(tight=True,bright=True,blank=True)
        assert send_correlated_combo(fake,"QA","-123",tip,day) is None
        fake._send_photo.assert_not_called()
    assert not C.is_version("combo",dict(tip,card_template_version="legacy"))


def test_correlated_transport_one_attempt_only(monkeypatch):
    from unittest.mock import patch
    import requests
    import netrattler_stats_match_cards as cards
    monkeypatch.setenv("STATS_MATCH_CARDS_RETRIES", "4")
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "0")
    with patch.object(requests.adapters.HTTPAdapter,"send",side_effect=AssertionError("no network")), \
         patch.object(cards.requests,"post",side_effect=TimeoutError) as post:
        assert cards._send_photo("QA","-123","",b"mock",lambda _ : None,
                                 max_attempts=1) is False
        post.assert_called_once()
