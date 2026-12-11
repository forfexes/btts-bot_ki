"""Hardtest genuine form input, historical layout, and mock production transport."""
from datetime import date
from unittest.mock import Mock, patch

import netrattler_card_team_form as form
import netrattler_one_x_two_card as layout
import netrattler_stats_match_cards as cards
import netrattler_stadium_portrait as stadium
import netrattler_premium_telegram_adapter as adapter
import netrattler_strict_delivery as gate
from test_netrattler_stadium_portrait import _crest_bytes, _sample


def match(day, hs, aws, home="QA HOME", away="QA AWAY", status="finished"):
    return dict(match_date=day, home_team=home, away_team=away,
                home_score=hs, away_score=aws, status=status)


def test_scores_sorted_deduplicated_oriented_and_cut_off():
    rows = [
        match("2026-12-09", 8, 1), match("2026-12-08", 0, 1, "OTHER", "QA HOME"),
        match("2026-12-07", 0, 0), match("2026-12-07", 0, 0),
        match("2026-12-06", 0, 1), match("2026-12-06", 1, 1),
        match("2026-12-05", False, 0), match("2026-12-04", 2, 1, status="scheduled"),
        match("2026-12-03", 0, 1), match("2026-12-02", 1, 0, "QA HOME U21"),
        match("2026-11-30", 1, 0), match("2026-11-29", 0, 0), match("2026-07-01", 9, 0),
    ]
    assert form.snapshot(rows, "QA HOME", date(2026, 12, 9)) == "SNUS"
    assert form.snapshot(rows, "QA AWAY", date(2026, 12, 9)) == "NNSU"


def test_same_day_alias_and_adjacent_day_duplicates_are_not_counted_twice():
    rows = [match("2026-12-08", 1, 2, away="Tokyo Verdy 1969"),
            match("2026-12-09", 1, 2, away="Tokyo Verdy"),
            match("2026-12-07", 3, 1, away="Fagiano Okayama FC"),
            match("2026-12-07", 3, 1, away="Fagiano Okayama")]
    assert form.snapshot(rows, "QA HOME", date(2026, 12, 9)) == "S"


def test_real_single_sender_snapshots_and_renders_form_next_to_h2h(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    sample = {**_sample(), "selection": "1", "tip_eligible": True,
              "commence_time": "2099-12-09T10:00:00Z",
              "h2h_source": "verified_history", "h2h_evidence_order": ["QA HOME", "QA AWAY"],
              "h2h_recent": [{"date": f"2099-11-{day}", "home_goals": 3, "away_goals": 1}
                             for day in (21, 22, 23)]}
    listed = [match("2099-12-06", 3, 0), match("2099-12-08", 0, 0)]
    response = Mock(ok=True)
    response.json.return_value = listed
    sink = Mock()
    sink._send_photo.return_value = 42
    sink.render_card.side_effect = lambda entries, day: adapter.render(entries, day, crest_provider=_crest_bytes)
    with patch.object(cards, "_sb", return_value=("https://unit.test/rest/v1/netrattler_match_cards", {})), \
         patch.object(cards.requests, "get", return_value=response) as get, \
         patch.object(layout, "_text", wraps=layout._text) as labels:
        assert gate.send_regular(sink, "OFFLINE", "OFFLINE", "1x2", sample, "2099-12-09") == 42
    params = get.call_args.kwargs["params"]
    assert get.call_args.args[0].endswith("/match_results")
    assert params["status"] == "eq.finished" and "match_date.lte.2099-12-09" in params["and"]
    persisted = sink.save_card.call_args.args[2][0][1]
    assert persisted[form.HOME_FORM] == "SU" and persisted[form.AWAY_FORM] == "NU"
    words = [call.args[2] for call in labels.call_args_list]
    assert words.count("3:1") == 3 and words.count("2/5") == 2
    assert {"S", "U", "N", "AUSWERTUNG", "@prophunter"} <= set(words)
    assert gate.verified_regular_payload(sink._send_photo.call_args.args[3])


def test_unavailable_is_not_padded_and_historical_layout_is_not_upgraded(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    sample = {**_sample(), "selection": "1", "tip_eligible": True}
    with patch.object(cards, "_sb", return_value=(None, None)):
        row = form.attach({**sample, form.HOME_FORM: "SSSSS"})
    assert row[form.HOME_FORM] == row[form.AWAY_FORM] == ""
    result = {"marks": {"0": "won"}, "ft": "2-1"}
    for version, expected in ((stadium.STAMPED_1X2, 0), (stadium.ONE_X_TWO_VERSION, 2)):
        assert stadium.can_edit_regular_layout("1x2", version)
        with patch.object(layout, "_text", wraps=layout._text) as labels:
            adapter.render([("1x2", {**row, "card_template_version": version})],
                           "2026-11-25", crest_provider=_crest_bytes, result=result)
        words = [call.args[2] for call in labels.call_args_list]
        assert words.count("KEINE FORM BELEGT") == expected


def _new_market_case(market):
    # Actual receipt spellings; all dates/score input below are offline test fixtures.
    home, away = {"btts": ("Hapoel Beer Sheva", "Juventus"),
                  "over25": ("Freiburg", "Panathinaikos")}[market]
    tip = {**_sample(), "match": f"{home} vs {away}", "tip": "YES", "selection": "YES",
           "market": market, "_source": "pinnacle", "tip_eligible": True,
           "commence_time": "2099-12-10T10:00:00Z"}
    rows = [match("2099-12-07", 3, 0, home, "QA OTHER"),
            match("2099-12-08", 0, 0, "SC Freiburg" if home == "Freiburg" else home, "QA OTHER"),
            match("2099-12-08", 4, 1, "QA OTHER", away),
            match("2099-12-10", 8, 1, home, away)]
    response = Mock(ok=True)
    response.json.return_value = rows
    return tip, away, response


def _assert_new_form_panel(boxes, labels, payload):
    assert gate.verified_regular_payload(payload)
    words = [str(call.args[2]) for call in labels.call_args_list]
    assert "FORM · LETZTE BELEGTE SPIELE" in words
    assert {"2/5", "1/5", "S", "U", "N", "QUOTE UND MODELL", "@prophunter"} <= set(words)
    model_y = next(c.args[1][1] for c in labels.call_args_list if c.args[2] == "QUOTE UND MODELL")
    form_y = next(c.args[1][1] for c in labels.call_args_list if c.args[2] == "FORM · LETZTE BELEGTE SPIELE")
    panels = [c.args[1] for c in boxes.call_args_list]
    model, new_form = (next(r for r in panels if r[1] < y < r[3]) for y in (model_y, form_y))
    assert model[3] < new_form[1] < new_form[3] < 1180


def test_btts_and_over25_strict_cards_persist_proven_form_not_same_day(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    for market in ("btts", "over25"):
        tip, away, response = _new_market_case(market)
        sink = Mock()
        sink._send_photo.return_value = 42
        crest = lambda name: _crest_bytes("QA AWAY" if name == away else "QA HOME")
        sink.render_card.side_effect = lambda entries, day: adapter.render(entries, day, crest_provider=crest)
        with patch.object(cards, "_sb", return_value=("https://unit.test/rest/v1/netrattler_match_cards", {})), \
             patch.object(cards.requests, "get", side_effect=[Mock(ok=True, json=lambda: []), response]) as get, \
             patch.object(layout, "_box", wraps=layout._box) as boxes, \
             patch.object(layout, "_text", wraps=layout._text) as labels:
            assert gate.send_regular(sink, "OFFLINE", "OFFLINE", market, tip, "2099-12-10") == 42
            _assert_new_form_panel(boxes, labels, sink._send_photo.call_args.args[3])
            assert {"H2H · DIREKTE DUELLE", "KEINE FRÜHEREN DUELLE BELEGT"} <= {c.args[2] for c in labels.call_args_list}
            assert get.call_args_list[0].kwargs["params"]["match_date"] == "lt.2099-12-10"
            assert get.call_args_list[0].kwargs["params"]["or"].count("and(") == 2
            assert "web_verified" in get.call_args_list[0].kwargs["params"]["source"]
            assert "apifootball" not in get.call_args_list[0].kwargs["params"]["source"]
            assert get.call_count == 2
            if market == "over25":
                assert 'home_team.eq."SC Freiburg"' in get.call_args_list[1].kwargs["params"]["or"]
                assert 'away_team.eq."Freiburg"' in get.call_args_list[1].kwargs["params"]["or"]
            row = sink.save_card.call_args.args[2][0][1]
            assert row["card_template_version"] == stadium.regular_card_version(market)
            assert row[form.HOME_FORM] == "SU" and row[form.AWAY_FORM] == "N"
            assert row[form.DIRECT_H2H] == "[]"
            labels.reset_mock()
            result = {"marks": {"0":"won"}, "ft":"3-1"}
            adapter.render([(market,row)], "2099-12-10", crest_provider=crest, result=result)
            assert "FORM · LETZTE BELEGTE SPIELE" in [c.args[2] for c in labels.call_args_list]
            assert get.call_count == 2  # settlement doesn't refresh the original form
            labels.reset_mock()
            legacy = {**row, "card_template_version":stadium.LEGACY_FORMLESS[market]}
            assert stadium.can_edit_regular_layout(market, legacy["card_template_version"])
            adapter.render([(market,legacy)], "2099-12-10", crest_provider=crest, result=result)
            assert not any("FORM" in c.args[2] or "H2H" in c.args[2] for c in labels.call_args_list)
            labels.reset_mock()
            form_only = {**row, "card_template_version":stadium.FORM_BEFORE_H2H[market]}
            assert stadium.can_edit_regular_layout(market, form_only["card_template_version"])
            adapter.render([(market,form_only)], "2099-12-10", crest_provider=crest, result=result)
            assert any("FORM" in c.args[2] for c in labels.call_args_list)
            assert not any("H2H" in c.args[2] for c in labels.call_args_list)


def test_btts_and_over25_stats_cards_use_same_snapshot_before_render(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "1")
    monkeypatch.setenv("STATS_MATCH_CARDS_SEND_DELAY_SEC", "0")
    monkeypatch.setenv("CREST_PREFETCH_BUDGET_SEC", "0")
    monkeypatch.setenv("SUPABASE_URL", "")
    for market in ("btts", "over25"):
        tip, away, response = _new_market_case(market)
        crest = lambda name: _crest_bytes("QA AWAY" if name == away else "QA HOME")
        home = tip["match"].split(" vs ")[0]
        direct = [{**match("2099-11-18", 2, 0, home, away), "source":"web_verified"}]
        with patch.object(cards, "_sb", return_value=("https://unit.test/rest/v1/netrattler_match_cards", {})), \
             patch.object(cards.requests, "get", side_effect=[Mock(ok=True, json=lambda: direct), response]) as get, \
             patch.object(cards, "_crest_cache_load"), patch.object(cards, "_crest_cache_save"), \
             patch.object(cards, "_existing_card_signatures", return_value=set()), \
             patch.object(cards, "_badge_bytes", side_effect=crest), \
             patch.object(cards, "_prime_exact_crest_cache"), \
             patch.object(cards, "_send_photo", return_value=43) as send, \
             patch.object(cards, "save_card") as save, \
             patch.object(layout, "_box", wraps=layout._box) as boxes, \
             patch.object(layout, "_text", wraps=layout._text) as labels:
            assert cards.send_cards({market:[tip]}, "2099-12-10", "OFFLINE", "OFFLINE") == 1
            assert get.call_count == 2
            row = save.call_args.args[2][0][1]
            assert row[form.HOME_FORM] == "SU" and row[form.AWAY_FORM] == "N"
            assert form.h2h_panel(row) == [("18.11.2099", "2:0")]
            _assert_new_form_panel(boxes, labels, send.call_args.args[3])
            assert {"18.11.2099", "2:0", "H2H · DIREKTE DUELLE"} <= {c.args[2] for c in labels.call_args_list}


def test_explicit_freiburg_alias_is_deduplicated_and_excludes_reserves():
    rows = [match("2026-12-05", 1, 1, "SC Freiburg", "TSG Hoffenheim"),
            match("2026-12-05", 1, 1, "Freiburg", "TSG Hoffenheim"),
            match("2026-11-29", 2, 2, "RB Leipzig", "SC Freiburg"),
            match("2026-12-08", 2, 0, "SC Freiburg II", "OTHER"),
            match("2026-12-07", 2, 0, "Freiburg U21", "OTHER")]
    assert form.snapshot(rows, "Freiburg", date(2026, 12, 10)) == "UU"
    assert form.snapshot(rows, "SC Freiburg", date(2026, 12, 10)) == "UU"


def test_completed_direct_meetings_are_oriented_prior_deduplicated_and_capped():
    rows = [match("2026-12-10", 8, 1, "SC Freiburg", "Panathinaikos"),
            match("2026-12-09", 2, 0, "Freiburg", "Panathinaikos", "scheduled"),
            match("2026-12-08", 1, 3, "Panathinaikos", "SC Freiburg"),
            match("2026-12-08", 3, 1, "Freiburg", "Panathinaikos"),
            match("2026-12-07", 9, 0, "Freiburg U21", "Panathinaikos"),
            match("2026-12-06", 1, 1, "SC Freiburg", "Panathinaikos"),
            match("2026-12-06", 0, 1, "SC Freiburg", "Panathinaikos"),
            match("2026-12-04", 0, 0, "SC Freiburg", "Panathinaikos"),
            match("2026-12-02", 2, 1, "SC Freiburg", "Panathinaikos")]
    for row in rows:
        row["source"] = "web_verified"
    rows.append({**match("2026-12-09", 2, 0, "SC Freiburg", "Panathinaikos"), "source":"unreviewed"})
    assert form.direct_snapshot(rows, "Freiburg", "Panathinaikos", date(2026, 12, 10)) == [
        ("2026-12-08", "3:1"), ("2026-12-04", "0:0")]


def test_direct_score_form_and_lookup_failure_draw_distinct_messages(monkeypatch):
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    tip, away, response = _new_market_case("over25")
    crest = lambda name: _crest_bytes("QA AWAY" if name == away else "QA HOME")
    sink = Mock()
    sink._send_photo.return_value = 42
    sink.render_card.side_effect = lambda entries, day: adapter.render(entries, day, crest_provider=crest)
    verified = Mock(ok=True)
    verified.json.return_value = [{**match("2099-11-18", 2, 0, "SC Freiburg", away),
                                   "source": "web_verified"}]
    for h2h, expect in ((verified, {"18.11.2099", "2:0"}),
                        (Mock(ok=False), {"H2H-DATEN NICHT VERFÜGBAR"})):
        with patch.object(cards, "_sb", return_value=("https://unit.test/rest/v1/netrattler_match_cards", {})), \
             patch.object(cards.requests, "get", side_effect=[h2h, response]), \
             patch.object(layout, "_text", wraps=layout._text) as labels:
            assert gate.send_regular(sink, "OFFLINE", "OFFLINE", "over25", tip, "2099-12-10") == 42
            words = {c.args[2] for c in labels.call_args_list}
            assert expect <= words
            assert "KEINE FRÜHEREN DUELLE BELEGT" not in words
            assert "FORM · LETZTE BELEGTE SPIELE" in words
