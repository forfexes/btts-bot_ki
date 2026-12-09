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
