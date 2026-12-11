from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import netrattler_api_corner_store as store


def test_capped_pages_and_cache(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://offline.invalid")
    monkeypatch.setenv("SUPABASE_KEY", "offline")
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    rows = [dict(match_date="2026-01-01", home_team=f"H{i}", away_team="A",
                 home_corners=4, away_corners=5, home_goals=1, away_goals=2)
            for i in range(1201)]
    offsets = []

    def fetch(url, **kwargs):
        params = kwargs["params"]
        offset = int(params["offset"])
        offsets.append(offset)
        assert params["order"] == "match_date.desc,fixture_id.desc"
        assert params["match_date"] == "gte." + (date.today() - timedelta(days=540)).isoformat()
        # Simulate a server-side maximum below the requested page size.
        response = Mock()
        response.json.return_value = rows[offset:offset + 500]
        return response

    monkeypatch.setattr(store.requests, "get", fetch)
    bot = SimpleNamespace(_fd_co_uk_load_csv=lambda league: [{"Date": "csv"}],
                          API_FOOTBALL_LEAGUES={"L": 1}, log=Mock())
    store.install(bot)
    result = bot._ntr_corner_history("L")
    assert len(result) == 1202
    assert offsets == [0, 500, 1000, 1201]
    assert result[0]["HC"] == 4 and result[-1]["Date"] == "csv"
    assert bot._ntr_corner_history("L") == result
    assert len(offsets) == 4


def test_error_uses_csv_only(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://offline.invalid")
    monkeypatch.setenv("SUPABASE_KEY", "offline")
    fetch = Mock(side_effect=store.requests.RequestException("offline"))
    monkeypatch.setattr(store.requests, "get", fetch)
    bot = SimpleNamespace(_fd_co_uk_load_csv=lambda league: [{"Date": "csv"}],
                          API_FOOTBALL_LEAGUES={"L": 1}, log=Mock())
    store.install(bot)
    assert bot._ntr_corner_history("L") == [{"Date": "csv"}]
    bot.log.assert_called_once()

def _inline_fixture(fid, *, home_count=0, away_count=3, status='FT',
                    league_id=39, team_id=42, date_string='2026-12-01'):
    def stats(team, value):
        return {'team': {'id': team}, 'statistics': [{'type': 'Corner Kicks', 'value': value}]}
    return {'fixture': {'id': fid, 'date': date_string + 'T12:00:00+00:00',
                        'status': {'short': status}},
            'league': {'id': league_id, 'season': 2026},
            'teams': {'home': {'id': team_id}, 'away': {'id': 50}},
            'statistics': [stats(team_id, home_count), stats(50, away_count)]}


def test_measured_inline_rejects_missing_fabricated_and_unpaired_corners():
    today = date(2026, 12, 11)
    five = [_inline_fixture(i) for i in range(1, 6)]
    assert store._measured_inline_profile(five, 42, 39, 2026, today=today) == {
        'avg_corners_for': 0.0, 'avg_corners_against': 3.0, 'games': 5, 'source': 'api-football'}
    for invalid in (_inline_fixture(5, home_count=None), _inline_fixture(5, away_count=None),
                    _inline_fixture(5, home_count=True), _inline_fixture(5, away_count=31),
                    _inline_fixture(5, status='AET'), _inline_fixture(5, league_id=40),
                    _inline_fixture(5, team_id=43), _inline_fixture(5, date_string='2026-12-11')):
        assert store._measured_inline_profile(five[:4] + [invalid], 42, 39, 2026, today=today) is None
    assert store._measured_inline_profile(five + [_inline_fixture(1, away_count=4)],
                                          42, 39, 2026, today=today) is None
    assert store._measured_inline_profile(five[:4] * 3, 42, 39, 2026, today=today) is None


def test_real_installer_replaces_legacy_estimates_with_measured_fallback():
    rows = [_inline_fixture(i, away_count=None, date_string='2020-01-01') for i in range(1, 6)]
    api = Mock(return_value=rows)
    guessed = Mock(return_value={'avg_corners_for': 0, 'avg_corners_against': 4.5})
    bot = SimpleNamespace(_fd_co_uk_load_csv=lambda league: [],
                          _af_request=api, get_team_corner_stats=guessed)
    store.install(bot)
    assert bot.get_team_corner_stats(42, 39, 2026) is None
    assert bot.get_team_corner_stats(42, 39, 2026) is None
    guessed.assert_not_called()
    api.assert_called_once_with('/fixtures', {'team': 42, 'league': 39, 'season': 2026, 'last': 10})
