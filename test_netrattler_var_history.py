from datetime import date
from netrattler_var_history import LEAGUES, MAX_CALLS, MAX_FIXTURES, history


def test_bounded_history_preserves_unknown_absence():
    calls=[]
    def api(path,params):
        calls.append((path,params))
        if path=='/leagues':
            return [{'league':{'id':params['id']},'seasons':[{'year':2026,'coverage':{'fixtures':{'events':True}}}]}]
        if path=='/fixtures':
            return [{'fixture':{'id':params['league'],'date':'2026-11-01T12:00:00Z','status':{'short':'FT'}},'league':{'id':params['league']},'teams':{}}]
        return [{'type':'Var','detail':'Goal cancelled'}] if params['fixture']==39 else []
    result=history(api,date(2026,11,4),2)
    assert len(calls)==2 * len(LEAGUES) + 2 and result['fixture_count']==2 and result['var_events']==1
    assert all(not r['no_var_inferred'] and not r['tip_eligible'] for r in result['fixtures'])
    assert {r['fixture_id'] for r in result['fixtures']}=={39,140}


def test_missing_event_coverage_skips_fixture_downloads():
    calls=[]
    def api(path,params):
        calls.append(path)
        return []
    result=history(api,date(2026,11,5))
    assert calls==['/leagues']*len(LEAGUES)
    assert result['fixture_count']==0
    assert not any(c['events_available'] for c in result['league_coverage'].values())

def test_swiss_super_league_requests_own_metadata_and_keeps_absence_unknown():
    calls = []

    def api(path, params):
        calls.append((path, params))
        if path == '/leagues':
            return [{'league': {'id': 207}, 'seasons': [{'year': 2026, 'coverage': {
                'fixtures': {'events': True},
            }}]}] if params['id'] == 207 else []
        if path == '/fixtures':
            assert params['league'] == 207
            return [{
                'fixture': {'id': 1234, 'status': {'short': 'FT'}, 'date': '2026-11-05T19:30:00Z'},
                'league': {'id': 207},
            }]
        assert path == '/fixtures/events' and params['fixture'] == 1234
        return []

    result = history(api, date(2026, 11, 6))
    assert result['league_coverage']['207'] == {
        'events_available': True, 'var_coverage': 'unverified',
    }
    row, = result['fixtures']
    assert row['league']['id'] == 207 and row['events'] == []
    assert not row['no_var_inferred'] and not row['tip_eligible']
    assert MAX_CALLS == 2 * len(LEAGUES) + MAX_FIXTURES == 56


def test_provider_limit_pauses_instead_of_failing(monkeypatch, capsys):
    import netrattler_var_history as var
    for message in ('API-Football plan limit (request outside plan window)',
                    'API-Football provider error (account suspended; fields: access)'):
        def boom(message=message):
            raise RuntimeError(message)
        monkeypatch.setattr(var, 'main', boom)
        var.run()
        assert 'PAUSED:' in capsys.readouterr().out


def test_other_errors_still_fail(monkeypatch):
    import pytest
    import netrattler_var_history as var
    def boom():
        raise RuntimeError('API-Football response list missing')
    monkeypatch.setattr(var, 'main', boom)
    with pytest.raises(RuntimeError):
        var.run()
