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
