"""Altbestand mit Cent-/US-Quoten (189 statt 1.89) darf Profit/ROI nicht verzerren."""
import ast

import netrattler_settlement_v16_final as s


def _row(status, odds, profit, group="over25", tid="t"):
    return {"tip_id": tid, "settlement_id": tid, "market_group": group, "status": status,
            "odds": odds, "stake": 3.0, "profit": profit, "tip_date": s.TODAY_S,
            "settled_at": "2026-12-03T10:00:00", "tip_payload": {}}


def test_plausible_ticket_odds():
    assert s.plausible_ticket_odds("over25", 1.89)
    assert not s.plausible_ticket_odds("over25", 189.0)
    assert not s.plausible_ticket_odds("over15_ht", 5.0)
    assert s.plausible_ticket_odds("combo_multi", 150.0)
    assert not s.plausible_ticket_odds("btts", None)


def test_summary_excludes_implausible_odds_from_roi_but_counts_result():
    rows = [_row("win", "189.0", 564.0, tid="a"), _row("loss", "1.9", -3.0, tid="b"),
            _row("win", "2.0", 3.0, tid="c")]
    st = s.summary(rows, "over25", "today")
    assert st["bets"] == 3 and st["wins"] == 2
    assert st["priced"] == 2
    assert st["profit"] == 0.0


def _bot_real_odds():
    tree = ast.parse(open("btts_bot.py", encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_ntr_real_odds")
    g = {}
    exec(compile(ast.Module([fn], []), "x", "exec"), g)
    return g["_ntr_real_odds"]


def test_bot_footer_ignores_cent_odds():
    f = _bot_real_odds()
    assert f({"odds": "189.0", "market": "over25"}) == 0.0
    assert f({"odds": "1.89", "market": "over25"}) == 1.89
    assert f({"odds": "150", "market": "combo_multi"}) == 150.0
    assert f({"odds": "5.0", "market": "over15_ht"}) == 0.0
