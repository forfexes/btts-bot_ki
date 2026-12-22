import netrattler_settlement_v16_final as st


def _row(tid, status="win"):
    return {"tip_id": tid, "market_group": "builder", "status": status, "tip_date": st.TODAY.isoformat(),
            "tip_payload": {"home": "A", "away": "B", "match": "A vs B", "telegram_msg_id": "12", "style": "NATE ALT-LINE"},
            "legs_payload": [
                {"status": "win", "leg": {"player": "X", "market": "2+ Schüsse"}, "reason": "ok · 3 · Linie 2"},
                {"status": "loss", "leg": {"player": "Y", "market": "1+ Fouls"}, "reason": "x · 0 · Linie 1"}]}


def test_format_has_legs_and_no_roi_or_source_names():
    text = st.format_builder_result(_row("t1", "loss"))
    assert "X" in text and "Y" in text and "1/2 Beine" in text
    assert "ROI" not in text and "Profit" not in text and "Nate" not in text and "NATE" not in text


def test_sends_once_and_remembers(monkeypatch):
    sent, marks = [], []
    monkeypatch.setattr(st, "_sent_builder_results", lambda: set())
    monkeypatch.setattr(st, "_remember_builder_results", lambda ids: marks.extend(ids))
    monkeypatch.setattr(st, "telegram_send", lambda chat, text: sent.append(text) or True)
    monkeypatch.setattr(st, "learned_chat", lambda g, rows: "chat")
    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    n = st.send_builder_results([], [_row("t1"), _row("t2", "loss"), {**_row("t3"), "status": "pending"}])
    assert n == 2 and sorted(marks) == ["t1", "t2"] and len(sent) == 1
    assert "RESULT SETTLEMENT · BUILDER" in sent[0]
    # schon gemeldete werden nicht nochmal gesendet
    monkeypatch.setattr(st, "_sent_builder_results", lambda: {"t1", "t2"})
    sent.clear()
    assert st.send_builder_results([], [_row("t1"), _row("t2")]) == 0 and not sent


def test_duplicate_legs_shown_and_counted_once():
    row = _row("t-dup", "loss")
    row["legs_payload"] = row["legs_payload"] + [dict(row["legs_payload"][0])]
    text = st.format_builder_result(row)
    assert text.count("X 2+ Schüsse") == 1
    assert "1/2 Beine" in text
    summary = st.format_settlement({**row, "result_label": "❌", "reason": "r", "profit": None})
    assert summary.count("X 2+ Schüsse") == 1


def test_builder_result_leg_name_uses_card_label_and_collapses_raw_duplicates():
    import netrattler_settlement_v16_final as st
    assert st.builder_result_leg_name({"player": "Jefferson Savarino", "category": "sot", "line": 1.0,
                                       "market": "Jefferson Savarino Total Shots On Target Over 0.5 Over 0.5"}) \
        == "Jefferson Savarino 1+ Shots on Target (Schüsse aufs Tor)"
    assert st.builder_result_leg_name({"player": "X Y", "category": "", "market": "X Y Corners Over 0.5 Over 0.5"}) \
        == "X Y Corners Over 0.5"
    name = st.builder_result_leg_name({"player": "Kenan Yildiz Player's", "category": "weird",
                                       "market": "Kenan Yildiz Player's shots | Player's shots | Line Over 1.5"})
    assert name.count("Player's shots") == 1


def test_part_void_builder_keeps_outcome_but_not_original_payout(monkeypatch):
    def evaluate(states):
        monkeypatch.setattr(st, "group_of", lambda _: "builder")
        monkeypatch.setattr(st, "find_result", lambda *_: None)
        monkeypatch.setattr(st, "legs_of", lambda _: [{"player": str(i)}
                                                     for i in range(len(states))])
        monkeypatch.setattr(st, "odds_of", lambda _: 5.0)
        monkeypatch.setattr(st, "stake_of", lambda _: 1.0)
        monkeypatch.setattr(st, "settle_player_market",
                            lambda leg, *_: (states[int(leg["player"])], "belegt"))
        return st.settle_tip({"tip_id": "fixed-1", "match": "A vs B"}, [], [])

    partial = evaluate(["win", "void"])
    assert partial["status"] == "win"
    assert partial["profit"] is None and partial["profit_units"] is None
    assert "Neuberechnung nicht belegt" in partial["reason"]
    assert [leg["status"] for leg in partial["legs_payload"]] == ["win", "void"]
    assert evaluate(["win", "win"])["profit"] == 4.0
    assert evaluate(["loss", "void"])["profit"] == -1.0
    assert evaluate(["void", "void"])["profit"] == 0.0
    assert evaluate(["win", "pending"])["status"] == "pending"

def test_part_void_priced_combos_keep_sporting_result_without_original_payout(monkeypatch):
    def evaluate(group, states, calculated=False):
        monkeypatch.setattr(st, "group_of", lambda _: group)
        monkeypatch.setattr(st, "find_result", lambda *_: None)
        monkeypatch.setattr(st, "legs_of", lambda _: [{"player": str(i), "category": "score"}
                                                     for i in range(len(states))])
        monkeypatch.setattr(st, "odds_of", lambda _: 5.0)
        monkeypatch.setattr(st, "stake_of", lambda _: 1.0)
        monkeypatch.setattr(st, "settle_player_market",
                            lambda leg, *_: (states[int(leg["player"])], "belegt"))
        payload = {"tip_id": "fixed-combo", "match": "A vs B"}
        if calculated:
            payload["source"] = "calculated_combo_leg_product"
        return st.settle_tip(payload, [], [])

    for group in ("combo", "combo_multi"):
        partial = evaluate(group, ["win", "void"])
        assert partial["status"] == "win"
        assert partial["profit"] is None and partial["profit_units"] is None
        assert "Neuberechnung nicht belegt" in partial["reason"]
        assert [leg["status"] for leg in partial["legs_payload"]] == ["win", "void"]
        assert evaluate(group, ["win", "win"])["profit"] == 4.0
        assert evaluate(group, ["loss", "void"])["profit"] == -1.0
        assert evaluate(group, ["void", "void"])["profit"] == 0.0
        assert evaluate(group, ["win", "pending"])["status"] == "pending"
        formula = evaluate(group, ["win", "void"], calculated=True)
        assert formula["status"] == "win" and formula["profit"] is None
        assert formula["stake"] == 0.0
