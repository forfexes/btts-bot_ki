"""1X2 bleibt 1X2; Karten ohne Tipp-Datensatz bekommen ihr Ergebnis ins Bild (2026-12-08)."""
from datetime import date
from unittest.mock import patch

import netrattler_card_only_results as co
import netrattler_settlement_v16_final as s

GOAL_HUNTER_1X2 = {"market": "1x2", "market_name": "\U0001F3C6 Goal Hunter 1X2", "tip": "1",
                   "match": "Leeds United vs Ipswich Town", "date": "2026-12-05"}


def _card(market="btts", tip="YES", msg=12423, result=None, day="2026-12-04", match="Boulogne vs Pau FC"):
    return {"chat_id": "-100", "message_id": msg, "match": match, "card_date": day, "result": result,
            "entries": [[market, {"tip": tip, "odds": 2.1}]]}


def test_goal_hunter_1x2_is_not_a_scorer_market():
    assert s.group_of(GOAL_HUNTER_1X2) == "1x2"
    assert s.group_of({"market": "scorer", "tip": "X to score"}) == "scorer"


def test_old_rows_saved_as_scorer_are_marked_as_1x2():
    row = {"market_group": "scorer", "status": "win", "tip_payload": GOAL_HUNTER_1X2,
           "result_home": 2, "result_away": 1, "tip_date": "2026-12-05"}
    seen = []
    with patch("netrattler_stats_match_cards.update_cards_with_results",
               side_effect=lambda token, results, log=None: seen.extend(results) or 0):
        s.send_result_cards([row])
    assert [(r["group"], r["status"], r["ft"], r["caption"]) for r in seen] == [("1x2", "win", "2-1", None)]


def test_only_delivered_open_uncovered_past_cards_are_selected():
    cards = [_card(), _card(msg=1, result={"marks": {}}), _card(msg=0), _card(msg=2, day="2026-12-08"),
             _card(msg=3, day="2026-11-20"), _card(msg=4, tip="NO"), _card(msg=5, market="corners"),
             _card(msg=6)]
    tips = co.open_card_tips(cards, {("-100", "6")}, date(2026, 12, 8))
    assert [(t["market"], t["date"]) for t in tips] == [("btts", "2026-12-04")]


def test_card_is_graded_only_with_a_real_result():
    results = [{"home_team": "Boulogne", "away_team": "Pau", "home_score": 4, "away_score": 3,
                "match_date": "2026-12-04", "status": "finished"}]
    tips = co.open_card_tips([_card(), _card(msg=7, market="over15_ht"),
                              _card(msg=8, match="Nobody vs Missing")], set(), date(2026, 12, 8))
    rows = co.settle_card_tips(tips, results, s.find_result, s.settle_score_market)
    # over15_ht has no half-time score -> stays open; unknown fixture -> stays open
    assert [(r["market_group"], r["status"]) for r in rows] == [("btts", "win")]


def test_original_card_gets_no_text_caption(monkeypatch):
    monkeypatch.setenv("SETTLEMENT_TG_TEXT_SUMMARY", "0")  # production default (other tests may leave it enabled)
    settlement = {"status": "loss", "tip_date": s.TODAY_S, "market_group": "btts",
                  "tip_payload": {"market": "btts", "telegram_msg_id": 5, "telegram_chat_id": "-1",
                                  "message_text": "never sent text"}}
    card = [{"entries": [["btts", {"card_template_version": "master-background-20261127"}]]}]
    with patch.object(s, "sb_get", return_value=card), patch.object(s, "telegram_edit") as edit, \
         patch("netrattler_stadium_portrait.master_ready", return_value=True):
        assert s.edit_original_tip(settlement) is True
    edit.assert_not_called()
    with patch.object(s, "sb_get", return_value=[]), patch.object(s, "telegram_edit", return_value=True) as edit:
        assert s.edit_original_tip(settlement) is True
    edit.assert_called()


def test_stats_count_old_1x2_rows_under_1x2_not_scorer():
    row = {"market_group": "scorer", "status": "win", "tip_payload": GOAL_HUNTER_1X2,
           "tip_date": s.TODAY_S, "odds": 2.0, "stake": 1, "profit": 1.0, "tip_id": "a"}
    assert s.summary([row], "1x2", "week")["bets"] == 1
    assert s.summary([row], "scorer", "week")["bets"] == 0


def test_tomorrows_fixture_posted_by_tip_route_is_not_posted_again(monkeypatch):
    """2026-12-08: Kashiwa/Vissel (fixture 12-09) were posted twice into the same chat."""
    import netrattler_stats_match_cards as cards
    entry = {"match": "Kashiwa Reysol vs Fagiano Okayama", "tip": "1", "date": "2026-12-09", "odds": 1.671}
    seen_params = {}

    class Reply:
        ok = True

        def json(self):
            return [{"card_date": "2026-12-09", "entries": [["1x2", entry]]}]

    monkeypatch.setattr(cards, "_sb", lambda: ("https://x.invalid/rest/v1/netrattler_match_cards", {}))
    monkeypatch.setattr(cards.requests, "get",
                        lambda url, **kw: seen_params.update(kw["params"]) or Reply())
    seen = cards._existing_card_signatures("2026-12-08", "-1")
    candidate = [("1x2", dict(entry, odds=1.7))]
    assert (cards._card_signature(candidate), cards._fixture_day(candidate, "2026-12-08")) in seen
    assert "card_date.lte.2026-12-11" in seen_params["and"]
    # a later rematch of the same pairing is a different card
    rematch = [("1x2", dict(entry, date="2026-12-11"))]
    assert (cards._card_signature(rematch), "2026-12-11") not in seen


def test_card_only_uses_fixture_day_of_the_entry():
    card = _card(market="1x2", tip="1", day="2026-12-05")
    card["entries"][0][1]["date"] = "2026-12-06"
    assert co.open_card_tips([card], set(), date(2026, 12, 8))[0]["date"] == "2026-12-06"
