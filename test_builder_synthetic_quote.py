"""Builder-ROI: Produktquoten, die nie spielbar waren, zaehlen nicht (Fix 2026-12-09)."""
import netrattler_settlement_v16_final as s


def _row(legs, odds, status="win", tid="nb_x"):
    stake = 0.5
    return {
        "tip_id": tid, "market_group": "builder", "status": status, "odds": odds, "stake": stake,
        "profit": (odds - 1) * stake if status == "win" else -stake, "tip_date": s.TODAY_S,
        "tip_payload": {"legs": legs},
    }


def _leg(player, match, odds, source="kambi"):
    return {"player": player, "match": match, "market": "shots Over 0.5", "line": 1, "odds": odds, "source": source}


def test_same_game_product_is_excluded_from_roi_but_counted_in_win_loss():
    same = _row([_leg("A", "X vs Y", 2.0), _leg("B", "X vs Y", 3.0)], 6.0, tid="1")
    cross = _row([_leg("C", "K vs L", 2.0), _leg("D", "M vs N", 1.5)], 3.0, status="loss", tid="2")
    assert s.synthetic_builder_quote(same) is True
    assert s.synthetic_builder_quote(cross) is False
    stats = s.summary([same, cross], "builder", "month")
    assert (stats["bets"], stats["wins"], stats["priced"]) == (2, 1, 1)
    assert (stats["profit"], stats["stake"], stats["roi"]) == (-0.5, 0.5, -100.0)


def test_mixed_bookmakers_cannot_be_one_ticket():
    row = _row([_leg("C", "K vs L", 2.0, "kambi"), _leg("D", "M vs N", 1.5, "1xbet")], 3.0)
    assert s.synthetic_builder_quote(row) is True


def test_observed_combined_quote_and_single_leg_stay_priced():
    observed = _row([_leg("A", "X vs Y", 2.0), _leg("B", "X vs Y", 3.0)], 4.8)
    single = _row([_leg("A", "X vs Y", 2.0)], 2.0)
    assert s.synthetic_builder_quote(observed) is False
    assert s.synthetic_builder_quote(single) is False


def test_result_text_shows_no_invented_profit():
    row = _row([_leg("A", "X vs Y", 2.0), _leg("B", "X vs Y", 3.0)], 6.0)
    row.update(result_label="✅ WIN", legs_payload=[], reason="2/2")
    text = s.format_settlement(row)
    assert "Nicht im ROI" in text and "Profit:" not in text
