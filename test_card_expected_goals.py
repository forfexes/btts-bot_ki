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


def test_card_form_and_expected_goals_exclude_future_target_and_conflicts(monkeypatch):
    def row(day, h, a, hg, ag):
        return dict(match_date=day, home_team=h, away_team=a, home_score=hg, away_score=ag)

    played = [row(f"2026-03-0{i}", club, f"Opponent {i}", 1, 0)
              for i in range(1, 4) for club in ("Tottenham Hotspur", "Fulham")]
    anomalies = [
        row("2026-03-04", "Tottenham", "Fulham", 22, 32),
        row("2026-03-04", "Tottenham Hotspur", "Fulham FC", 34, 24),
        row("2026-03-05", "Tottenham", "Fulham", 20, 9),
        row("2026-03-06", "Fulham", "Tottenham Hotspur", 2, 9),
    ]
    monkeypatch.setattr(c, "_load_results", lambda: played + anomalies)
    monkeypatch.setattr(c, "_load_github_matches", lambda log: [])
    monkeypatch.setattr(c, "_load_history_from_supabase", lambda log: [])
    tip = {"match": "Tottenham Hotspur vs Fulham FC"}
    assert c.attach_history_context({"1x2": [tip]}, log=lambda *_: None, target_date="2026-03-05") == 1
    assert (tip["homeForm"], tip["awayForm"]) == ("WWW", "WWW")
    assert (tip["avg_goals_home"], tip["avg_goals_away"]) == (1, 1)
    assert (tip["btts_rate_home"], tip["btts_rate_away"]) == (0, 0)
    assert "h2h_recent" not in tip


def test_history_reads_routed_v2_but_results_remain_on_main(monkeypatch):
    from types import SimpleNamespace
    import requests
    import netrattler_table_router as router

    monkeypatch.setenv("SUPABASE_URL", "https://main.example.test")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "dummy-main")
    monkeypatch.setenv("V2_SUPABASE_URL", "https://v2.example.test")
    monkeypatch.setenv("V2_SUPABASE_SERVICE_KEY", "dummy-v2")
    monkeypatch.setenv("NETRATTLER_ROUTE_TABLES", "player_match_stats,netrattler_match_history")
    monkeypatch.setattr(router, "_INSTALLED", False)

    calls = []

    def fixture_request(_sess, method, url, *args, **kwargs):
        assert method == "get"
        calls.append((url, kwargs["headers"]["apikey"]))
        rows = ([
            dict(match_date="2026-03-01", home_team="Fulham", away_team="Tottenham", ft_home=2, ft_away=1),
            dict(match_date="2026-03-05", home_team="Tottenham", away_team="Fulham", ft_home=1, ft_away=1),
        ] if url.endswith("/netrattler_match_history") else [])
        return SimpleNamespace(ok=True, json=lambda: rows)

    monkeypatch.setattr(requests.sessions.Session, "request", fixture_request)
    monkeypatch.setattr(c, "_load_github_matches", lambda *_: [])
    assert router.install()
    tip = {"match": "Tottenham Hotspur vs Fulham FC"}
    assert c.attach_history_context({"1x2": [tip]}, log=lambda *_: None, target_date="2026-03-05") == 1
    assert tip["h2h_recent"] == [{"date": "2026-03-01", "home_goals": 1, "away_goals": 2}]
    assert calls == [
        ("https://main.example.test/rest/v1/match_results", "dummy-main"),
        ("https://v2.example.test/rest/v1/netrattler_match_history", "dummy-v2"),
    ]


def test_original_settlement_snapshot_keeps_only_verified_card_evidence(monkeypatch):
    from types import SimpleNamespace
    import netrattler_stadium_portrait as stadium

    tip = dict(
        match="Tottenham Hotspur vs Fulham FC",
        commence_time="2026-03-05T20:00:00+00:00",
        card_template_version=stadium.VERSION,
        h2h_matches=1, h2h_source="verified_history", h2h_btts="1/1", h2h_avg_goals=3,
        h2h_recent=[
            dict(date="2026-03-01", home_goals=1, away_goals=2, ignored={"x": 1}),
            dict(date="2026-03-05", home_goals=1, away_goals=1),
            dict(date="2026-03-02", home_goals=True, away_goals=0),
        ],
        verified_card_form=["WLDWW", "DWWLD"],
        raw_provider_info={"not_in_snapshot": True},
    )
    seen = []
    monkeypatch.setattr(c, "_sb", lambda: ("https://supabase.example.test/match_cards", {}))
    monkeypatch.setattr(c.requests, "post", lambda *args, **kwargs: (
        seen.append(kwargs["json"]) or SimpleNamespace(ok=True)))
    assert c.save_card("chat", 31, [("1x2", tip)], "2026-03-05")
    snapshot = seen[0]["entries"][0][1]
    assert snapshot["h2h_recent"] == [{"date": "2026-03-01", "home_goals": 1, "away_goals": 2}]
    assert snapshot["verified_card_form"] == ["WLDWW", "DWWLD"]
    assert snapshot["card_template_version"] == stadium.VERSION
    assert stadium._verified_h2h(snapshot)["recent"] == [("01.03.26", "1:2")]
    assert "raw_provider_info" not in snapshot
    assert c.save_card("chat", 32, [("1x2", {**tip, "h2h_source": "unverified"})], "2026-03-05")
    assert "h2h_recent" not in seen[1]["entries"][0][1]
