"""_ntr_collect_prop: Duplikate werden zusammengefuehrt, Namen nur einmal normalisiert (Hard-Watchdog 2026-12-08)."""
import btts_bot as bot


def _add(player, line=1, odds=1.8, category="fouls", match="FC Alpha vs Beta"):
    bot._ntr_collect_prop(player, "", match, "L", "m", category=category, line=line,
                          odds=odds, probability=50, source="s")


def test_duplicates_merge_and_distinct_rows_stay(monkeypatch):
    monkeypatch.setattr(bot, "_NTR_BUILDER_PROP_POOL", [])
    _add("José Pérez")
    _add("jose perez", odds=2.1)
    _add("jose perez", line=2)
    _add("jose perez", category="sot")
    _add("jose perez", match="Gamma vs Delta")
    pool = bot._NTR_BUILDER_PROP_POOL
    assert len(pool) == 4
    assert pool[0]["odds"] == 2.1


def test_names_are_normalized_once_not_per_comparison(monkeypatch):
    monkeypatch.setattr(bot, "_NTR_BUILDER_PROP_POOL", [])
    bot._ntr_pool_norm.cache_clear()
    calls = []
    original = bot.normalize_team_name
    monkeypatch.setattr(bot, "normalize_team_name", lambda n: calls.append(n) or original(n))
    for i in range(300):
        _add(f"Player {i}")
    bot._ntr_pool_norm.cache_clear()
    assert len(calls) == 301  # 300 Spieler + 1 Spiel


def test_native_receipts_cannot_merge_conflicting_or_partial_identities(monkeypatch):
    monkeypatch.setattr(bot, "_NTR_BUILDER_PROP_POOL", [])
    receipt = dict(fixture_provider="apifootball", fixture_id="100", home_id="10", away_id="11",
                   player_id="21", player_team_id="10", kickoff="2026-12-27T12:00:00+00:00",
                   quote_id="kambi:ub:40:41:42:43", quote_observed_at="2026-12-26T12:00:00Z",
                   quote_observed=True, odds_observed=True, price_estimated=False)

    def add(proof, probability=0, games=0):
        bot._ntr_collect_prop("Example Player", "Arsenal", "Arsenal vs Chelsea", "L",
                              "Shots Over 1.5", category="shots", line=2, odds=1.8,
                              probability=probability, games=games, source="kambi_ub",
                              source_receipt=proof)

    for other in (dict(receipt, fixture_id="101", kickoff="2026-12-28T12:00:00+00:00"),
                  dict(receipt, player_id="22"), dict(receipt, fixture_provider="other"),
                  dict(receipt, home_id="11", away_id="10"), {"fixture_id":"101","player_id":"21"},
                  {"fixture_id":"100","player_id":"21"}, {}):
        for first, second in ((receipt, other), (other, receipt)):
            bot._NTR_BUILDER_PROP_POOL.clear()
            add(first, probability=.7, games=15)
            add(second)
            assert len(bot._NTR_BUILDER_PROP_POOL) == 2
            assert bot._NTR_BUILDER_PROP_POOL[1]["games"] == 0
            assert bot._NTR_BUILDER_PROP_POOL[1]["probability"] == 0
            for actual, original in zip(bot._NTR_BUILDER_PROP_POOL, (first, second)):
                assert actual.get("fixture_id") == original.get("fixture_id")
                assert actual.get("player_id") == original.get("player_id")
                assert actual.get("quote_id") == original.get("quote_id")

    bot._NTR_BUILDER_PROP_POOL.clear()
    add(receipt, probability=.7, games=15)
    add(dict(receipt, kickoff="2026-12-27T13:00:00+01:00", quote_id="kambi:ub:40:41:44:43"))
    assert len(bot._NTR_BUILDER_PROP_POOL) == 1
    assert bot._NTR_BUILDER_PROP_POOL[0]["quote_id"] == "kambi:ub:40:41:44:43"
    assert bot._NTR_BUILDER_PROP_POOL[0]["games"] == 15
