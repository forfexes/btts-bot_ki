from datetime import date, timedelta
from netrattler_corner_history import team_corner_profile


def rows():
    return [{'Date': str(date.today()-timedelta(days=i+1)), 'HomeTeam': 'Arsenal', 'AwayTeam': 'Chelsea',
             'HC': '6', 'AC': '4', 'FTHG': '1', 'FTAG': '0'} for i in range(20)]


def test_uses_last_15_dated_measured_games_and_correct_side():
    h = team_corner_profile(rows(), 'Arsenal')
    a = team_corner_profile(rows(), 'Chelsea')
    assert h['games'] == 15 and h['avg_corners_for'] == 6 and h['avg_corners_against'] == 4
    assert a['avg_corners_for'] == 4 and a['avg_corners_against'] == 6


def test_measured_api_rows_can_be_used_without_csv_transformation():
    from datetime import date, timedelta
    observed = [
        {'match_date': (date.today()-timedelta(days=i+1)).isoformat(),
         'home_team': 'Arsenal', 'away_team': 'Chelsea', 'home_corners': 5,
         'away_corners': 3, 'home_goals': 1, 'away_goals': 1, 'source': 'api-football'}
        for i in range(6)
    ]
    profile = team_corner_profile(observed, 'Arsenal')
    assert profile and profile['games'] == 6
    assert profile['avg_corners_for'] == 5
    assert profile['source'] == 'api-football'
    assert team_corner_profile([{**x, 'home_goals': None} for x in observed], 'Arsenal') is None


def test_missing_zero_future_duplicates_and_unrelated_team():
    r = rows()[:5]
    assert team_corner_profile(r+[dict(r[0], HC='')], 'Arsenal')['games'] == 5
    assert team_corner_profile([dict(x, HC='0') for x in r], 'Arsenal')['avg_corners_for'] == 0
    assert team_corner_profile(r*3, 'Arsenal')['games'] == 5
    assert team_corner_profile(r, 'Manchester City') is None
    assert team_corner_profile([dict(x, Date=str(date.today()+timedelta(days=1))) for x in r], 'Arsenal') is None
    assert team_corner_profile([dict(x, FTHG='') for x in r], 'Arsenal') is None


def test_corner_bot_works_without_api_ids_from_measured_history(monkeypatch):
    import btts_bot as b
    monkeypatch.setenv('NETRATTLER_CORNER_REQUIRE_TEAM_STATS', 'true')
    monkeypatch.setattr(b, '_fd_co_uk_load_csv', lambda league: rows())
    monkeypatch.setattr(b, '_ntr_observed_corner_quotes', lambda *args: {7.5: (1.60, 'bookmaker')})
    tip = b.analyze_corners_tip({'home': 'Arsenal', 'away': 'Chelsea'}, 'Premier League')
    assert tip and tip['odds'] == 1.6 and tip['corner_history_home_games'] == 15
    monkeypatch.setattr(b, '_ntr_observed_corner_quotes', lambda *args: {})
    assert b.analyze_corners_tip({'home': 'Arsenal', 'away': 'Chelsea'}, 'Premier League') is None


def test_target_date_matches_swiss_window_at_midnight_and_dst():
    from datetime import datetime, timezone
    import btts_bot as b
    assert str(b._ntr_target_date(datetime(2026, 10, 29, 23, 30, tzinfo=timezone.utc))) == '2026-10-30'
    assert str(b._ntr_target_date(datetime(2026, 7, 1, 22, 30, tzinfo=timezone.utc))) == '2026-07-02'
    assert str(b._ntr_target_date(datetime(2026, 10, 29, 12, 0, tzinfo=timezone.utc))) == '2026-10-29'


def test_corner_criterion_rejects_team_and_combined_markets():
    from netrattler_prop_sources import is_full_match_corner_criterion as valid
    for text in ('Total Corners', 'Total Corners - Over/Under', 'Corner Kicks', 'Number of Corners'):
        assert valid(text)
    for text in ('Total Corners by Arsenal', 'Arsenal Total Corners', 'Total Corners & Goals',
                 '1st Half Total Corners', 'Asian Total Corners', 'Corners - Handicap'):
        assert not valid(text)


def test_team_corner_quote_cannot_replace_full_match_quote(monkeypatch):
    import netrattler_prop_sources as p
    monkeypatch.setattr(p, '_KAMBI_LIST_CACHE', {})
    monkeypatch.setattr(p, '_KAMBI_OFFER_CACHE', {})
    monkeypatch.setattr(p, '_KAMBI_HOSTS', ['https://example.invalid'])
    def fake(url, **kwargs):
        if 'listView' in url:
            return {'events': [{'event': {'id': 1, 'homeName': 'Arsenal', 'awayName': 'Chelsea'}}]}
        def offer(label, odds):
            return {'criterion': {'label': label}, 'outcomes': [{'label': 'Over 7.5', 'line': 7500, 'odds': odds}]}
        return {'betOffers': [offer('Total Corners', 1700), offer('Total Corners by Arsenal', 3800)]}
    monkeypatch.setattr(p, '_get_json', fake)
    result = p.fetch_kambi_match_corners('Arsenal', 'Chelsea')
    assert len(result) == 1 and result[0]['odds'] == 1.7


def test_only_observed_supported_half_lines():
    from netrattler_corner_history import observed_corner_lines
    assert observed_corner_lines({6.5: (), 12.5: (), 14.5: (), 7: (), 7.25: (),
                                  15.5: (), float('nan'): (), 'bad': ()}) == [6.5, 12.5, 14.5]
    assert observed_corner_lines({}) == []


def test_observed_65_corner_line_is_not_silently_dropped(monkeypatch):
    import btts_bot as b
    monkeypatch.setenv('NETRATTLER_CORNER_REQUIRE_TEAM_STATS', 'true')
    monkeypatch.setattr(b, '_fd_co_uk_load_csv', lambda league: rows())
    monkeypatch.setattr(b, '_ntr_observed_corner_quotes', lambda *args: {6.5: (1.60, 'bookmaker')})
    tip = b.analyze_corners_tip({'home': 'Arsenal', 'away': 'Chelsea'}, 'Premier League')
    assert tip and tip['line'] == 6.5 and tip['odds'] == 1.6
    monkeypatch.setattr(b, '_ntr_observed_corner_quotes', lambda *args: {6.5: (1.01, 'bookmaker')})
    assert b.analyze_corners_tip({'home': 'Arsenal', 'away': 'Chelsea'}, 'Premier League') is None


def test_card_corner_history_requires_full_measured_venue_windows():
    from netrattler_corner_history import corner_card_history
    r = rows()[:15]
    for i, game in enumerate(r):
        if i >= 10:
            game["HC"], game["AC"] = "0", "7"
        if i >= 12:
            game["HomeTeam"], game["AwayTeam"] = game["AwayTeam"], game["HomeTeam"]
            game["HC"], game["AC"] = game["AC"], game["HC"]
    result = corner_card_history(r, "Arsenal", "Chelsea")
    assert result == {
        "home_corners_l10": 6, "home_corners_l15": 4,
        "away_corners_l10": 4, "away_corners_l15": 5,
        "home_venue_corners_l10": 6, "away_venue_corners_l10": 4,
        "h2h_matches": 15, "h2h_avg_corners": 9,
    }


def test_card_corner_history_omits_same_day_conflict_unplayed_and_unmeasured():
    from netrattler_corner_history import corner_card_history
    r = rows()[:10]
    conflicted = dict(r[0], HC="5")
    missing = dict(rows()[10], AC=None)
    unplayed = dict(rows()[11], status="PST")
    impossible = dict(rows()[12], HC=2.5)
    future = dict(rows()[13], Date=str(date.today()))
    assert corner_card_history(r + [conflicted, missing, unplayed, impossible, future, r[1]],
                               "Arsenal", "Chelsea") == {
        "h2h_matches": 9, "h2h_avg_corners": 10,
    }
    assert corner_card_history(r, "Arsenal", "Tottenham") == {
        "home_corners_l10": 6, "home_venue_corners_l10": 6,
    }


def test_live_corner_tip_carries_measured_grid_windows(monkeypatch):
    import btts_bot as b
    monkeypatch.setenv("NETRATTLER_CORNER_REQUIRE_TEAM_STATS", "true")
    monkeypatch.setenv("NETRATTLER_ORIGINAL_ONLY", "0")
    monkeypatch.setattr(b, "_ntr_corner_history", lambda league: rows(), raising=False)
    monkeypatch.setattr(b, "_ntr_observed_corner_quotes", lambda *args: {7.5: (1.60, "bookmaker")})
    tip = b.analyze_corners_tip({"home": "Arsenal", "away": "Chelsea"}, "Premier League")
    assert tip and tip["home_corners_l10"] == tip["home_venue_corners_l15"] == 6
    assert tip["away_corners_l15"] == tip["away_venue_corners_l10"] == 4
    assert tip["h2h_matches"] == 15 and tip["h2h_avg_corners"] == 10
    assert tip["odds"] == 1.6 and tip["expected_corners"] == 10


def test_measured_history_counts_conflicts_and_ambiguous_keys_without_changing_profile():
    from netrattler_corner_history import corner_card_history
    base = rows()[:3]
    collision = dict(base[0], HC='5')
    alias = dict(base[1], AwayTeam='Chelsea City')
    cohort = base + [base[0], collision, alias]
    diagnostics = {}
    profile = team_corner_profile(cohort, 'Arsenal', min_games=1,
                                  context_teams=('Arsenal', 'Chelsea'), diagnostics=diagnostics)
    assert profile == team_corner_profile(cohort, 'Arsenal', min_games=1,
                                          context_teams=('Arsenal', 'Chelsea'))
    assert profile['games'] == 1
    assert diagnostics == dict(measured_history_cohorts=1,
                               measured_history_candidate_keys=4,
                               measured_history_conflict_keys=1,
                               measured_history_ambiguous_keys=2,
                               measured_history_accepted_keys=1)
    assert corner_card_history(cohort, 'Arsenal', 'Chelsea') == {
        'h2h_matches': 1, 'h2h_avg_corners': 10,
    }


def test_corner_model_counts_one_final_cohort_per_call(monkeypatch):
    import btts_bot as b
    monkeypatch.setenv('NETRATTLER_ORIGINAL_ONLY', '0')
    monkeypatch.setattr(b, '_ntr_corner_history', lambda league: rows(), raising=False)
    monkeypatch.setattr(b, '_ntr_observed_corner_quotes', lambda *args: {7.5: (1.60, 'bookmaker')})
    monkeypatch.setattr(b.analyze_corners_tip, 'diagnostics', {}, raising=False)
    fixture = {'home': 'Arsenal', 'away': 'Chelsea'}
    a = b.analyze_corners_tip(fixture, 'Premier League')
    assert a and a['odds'] == 1.6
    d = b.analyze_corners_tip.diagnostics
    assert d['measured_history_cohorts'] == 1
    assert d['measured_history_candidate_keys'] == d['measured_history_accepted_keys'] == 20
    assert d['measured_history_conflict_keys'] == d['measured_history_ambiguous_keys'] == 0
    monkeypatch.setattr(b, 'API_FOOTBALL_LEAGUES', {})
    assert b.analyze_corners_tip(fixture, 'Premier League') == a
    assert d['measured_history_cohorts'] == 2
    assert d['measured_history_candidate_keys'] == d['measured_history_accepted_keys'] == 40
