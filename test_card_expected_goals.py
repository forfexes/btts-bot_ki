import netrattler_stats_match_cards as c

def test_history_fills_expected_goals(monkeypatch):
    rows = []
    for i in range(6):
        d = f"2026-09-{10+i:02d}"
        rows.append({"match_date": d, "home_team": "Lazio", "away_team": f"X{i}", "home_score": 3, "away_score": 1})
        rows.append({"match_date": d, "home_team": f"Y{i}", "away_team": "Parma", "home_score": 2, "away_score": 0})
    monkeypatch.setattr(c, "_load_results", lambda: rows)
    monkeypatch.setattr(c, "_load_github_matches", lambda log: rows)
    tip = {"match": "Lazio vs Parma", "tip": "x"}
    assert c.attach_history_context({"over25": [tip]}, log=lambda *a: None) == 1
    assert tip["avg_goals_home"] == 3.0 and tip["avg_conceded_home"] == 1.0
    assert tip["avg_conceded_away"] == 2.0
    assert tip["exp_goals_home"] == 2.5 and tip["exp_goals_away"] == 0.5


def test_over25_research_card_requires_consistent_goal_context():
    tip = {"match": "Independiente vs Riestra", "source": "pinnacle", "odds": 2.88,
           "probability": 0.59, "exp_goals_home": 0.9, "exp_goals_away": 0.6}
    assert c.select_cards({"over25": [tip]}) == []
    tip["probability"] = 0.19
    assert len(c.select_cards({"over25": [tip]})) == 1
    tip.pop("exp_goals_home")
    # Missing extra xG context must not suppress a real-priced pick. The
    # renderer shows "–" for data that cannot be verified.
    assert len(c.select_cards({"over25": [tip]})) == 1
    tip["exp_goals_home"] = -1
    assert c.select_cards({"over25": [tip]}) == []


def test_1x2_history_keeps_form_and_uses_verified_deduped_past_results(monkeypatch):
    def row(day, h, a, hg, ag):
        return {"match_date": day, "home_team": h, "away_team": a, "home_score": hg, "away_score": ag}

    older = row("2025-11-29", "Tottenham", "Fulham", 1, 2)
    recent = row("2026-03-01", "Fulham", "Tottenham", 2, 1)
    monkeypatch.setattr(c, "_load_results", lambda: [
        older, row("2026-12-03", "Tottenham", "Fulham", 5, 6),
        row("2026-11-01", "Tottenham U21", "Fulham U21", 8, 8),
        row("2026-11-10", "Tottenham", "Fulham", 5, 6),
    ])
    monkeypatch.setattr(c, "_load_github_matches", lambda log: [older, recent])
    monkeypatch.setattr(c, "_load_history_from_supabase", lambda log, **kwargs: [
        row("2026-03-01", "Fulham FC", "Tottenham Hotspur", 2, 1),
        row("2026-11-10", "Tottenham Hotspur", "Fulham FC", 1, 2),
    ])
    tip = {"match": "Tottenham Hotspur vs Fulham FC", "homeForm": "WDLWW", "awayForm": "DDLDW",
           "odds": 2.0, "selection": "1"}
    assert c.attach_history_context({"1x2": [tip]}, log=lambda *_: None, target_date="2026-12-03") == 1
    assert (tip["homeForm"], tip["awayForm"], tip["odds"], tip["selection"]) == ("WDLWW", "DDLDW", 2.0, "1")
    assert (tip["h2h_matches"], tip["h2h_btts"], tip["h2h_avg_goals"], tip["h2h_source"]) == (2, "2/2", 3.0, "verified_history")
    assert tip["h2h_recent"] == [
        {"date": "2026-03-01", "home_goals": 1, "away_goals": 2},
        {"date": "2025-11-29", "home_goals": 1, "away_goals": 2},
    ]


def test_history_does_not_fuzzy_merge_a_youth_team(monkeypatch):
    monkeypatch.setattr(c, "_load_results", lambda: [])
    monkeypatch.setattr(c, "_load_github_matches", lambda log: [
        {"match_date": "2026-03-01", "home_team": "Fulham", "away_team": "Tottenham",
         "home_score": 2, "away_score": 1},
    ])
    monkeypatch.setattr(c, "_load_history_from_supabase", lambda log, **kwargs: [])
    tip = {"match": "Tottenham U21 vs Fulham"}
    assert c.attach_history_context({"1x2": [tip]}, log=lambda *_: None, target_date="2026-12-03") == 0
    assert "h2h_source" not in tip and "h2h_recent" not in tip


def test_main_tip_delivery_receives_1x2_context_before_card_dispatch():
    # The direct per-market production send is earlier than the optional
    # gallery send: moving the verified context back down recreates the bug.
    from pathlib import Path
    source = (Path(__file__).parent / "btts_bot.py").read_text(encoding="utf-8")
    main_dispatch = source.index('    _ntr_mark("before_send_top_tips")')
    early = source.rindex('    if _early_history_markets:', 0, main_dispatch)
    assert 'attach_history_context(tips_by_market, log=log, target_date=target_date)' in source[early:main_dispatch]
    assert '"1x2","over25"' in source[early-220:early]
    assert 'attach_h2h_api(_early_history_markets,' in source[early:main_dispatch]
    assert main_dispatch < source.index('    send_top_tips(tips_by_market, target_date)', main_dispatch)
