import btts_bot


def test_failed_fbref_scrape_is_attempted_once_per_league():
    mgr = btts_bot.AdvancedPropsManager.__new__(btts_bot.AdvancedPropsManager)
    mgr._cache = {}
    calls = []
    mgr._scrape_fbref_advanced_stats_once = lambda league: calls.append(league) or {}
    for _ in range(500):
        assert mgr.scrape_fbref_advanced_stats("Serie A") == {}
    assert calls == ["Serie A"]
