from unittest.mock import Mock, patch

import netrattler_apif_result_transport as m


class Clock:
    value = 0.0
    def now(self):
        return self.value

    def sleep(self, delay):
        self.value += delay


def response(left, *, status=False, rows=None, minute=449):
    r = Mock(ok=True, status_code=200, headers={
        'x-ratelimit-requests-limit': '75000',
        'x-ratelimit-requests-remaining': str(left),
        'x-ratelimit-limit': '450', 'x-ratelimit-remaining': str(minute)})
    r.json.return_value = ({'get':'status', 'errors':[], 'response':{
        'requests': {'current':75000-left, 'limit_day':75000},
        'subscription':{'active':True}}} if status else {'errors':[], 'response':rows or []})
    return r


def transport(cap=10):
    clock = Clock()
    return m.ResultTransport('test-key', cap, guard=m.HistoryQuotaGuard(clock.now, clock.sleep)), clock


def test_status_and_data_count_against_existing_cap():
    t, _ = transport(2)
    with patch.object(m.requests, 'get', side_effect=[response(70000,status=True),response(69999,rows=[1])]) as get:
        assert t.fetch('/fixtures',{}) == [1]
        assert t.fetch('/fixtures',{}) == []
        assert t.calls == get.call_count == 2
        assert [x.args[0].rsplit('/',1)[1] for x in get.call_args_list] == ['status','fixtures']
        assert all(x.kwargs['allow_redirects'] is False for x in get.call_args_list)
        assert all(x.kwargs['headers'] == {'x-apisports-key':'test-key'} for x in get.call_args_list)


def test_no_data_if_budget_or_reserve_cannot_cover_request():
    t, _ = transport(1)
    with patch.object(m.requests,'get') as get:
        assert t.fetch('/fixtures',{}) == [] and not get.called
    t, _ = transport()
    with patch.object(m.requests,'get',return_value=response(10000,status=True)) as get:
        assert t.fetch('/fixtures',{}) == []
        assert t.fetch('/fixtures',{}) == []
        assert get.call_count == t.calls == 1 and t.guard.stopped == 'daily_reserve'


def test_equal_or_increasing_counter_sticky_preserves_prior_rows():
    for anomalous in (69999,70000):
        t, _ = transport()
        with patch.object(m.requests,'get',side_effect=[response(70000,status=True),response(69999,rows=[1]),response(anomalous,rows=[2])]) as get:
            assert t.fetch('/fixtures',{}) == [1]
            assert t.fetch('/fixtures/players',{}) == []
            assert t.fetch('/fixtures/statistics',{}) == []
            assert t.calls == get.call_count == 3 and t.guard.stopped


def test_status_refresh_counts_and_is_bound_by_same_cap():
    t, clock = transport(4)
    with patch.object(m.requests, 'get',side_effect=[response(70000,status=True),response(69999,rows=[1]),response(69999,status=True),response(69998,rows=[2])]) as get:
        assert t.fetch('/fixtures',{}) == [1]
        clock.value += 61
        assert t.fetch('/fixtures',{}) == [2]
        assert t.fetch('/fixtures',{}) == [] and get.call_count == 4
    t, clock = transport(3)
    with patch.object(m.requests, 'get',side_effect=[response(70000,status=True),response(69999,rows=[1])]) as get:
        assert t.fetch('/fixtures',{}) == [1]
        clock.value += 61
        assert t.fetch('/fixtures',{}) == [] and get.call_count == 2


def test_missing_headers_and_transport_error_are_sticky():
    t, _ = transport()
    r = response(70000,status=True)
    r.headers = {}
    with patch.object(m.requests,'get',return_value=r) as get:
        assert t.fetch('/fixtures',{}) == []
        assert t.fetch('/fixtures',{}) == [] and get.call_count == 1
    t, _ = transport()
    with patch.object(m.requests,'get',side_effect=m.requests.RequestException('private')) as get:
        assert t.fetch('/fixtures',{}) == []
        assert t.fetch('/fixtures',{}) == [] and get.call_count == 1


def guarded_get(fake_get, trace=None, *, anomaly_at=None):
    """Give actual raw-parser tests valid synthetic quota transport receipts."""
    from types import SimpleNamespace
    remaining = 70000
    count = 0
    def get(url, **kw):
        nonlocal remaining, count
        if url != m.BASE + '/status' and not url.startswith(m.BASE + '/fixtures'):
            return fake_get(url, **kw)
        if trace is not None:
            trace.append(url)
        assert kw['allow_redirects'] is False
        if url == m.BASE + '/status':
            body = {'get':'status','errors':[],'response':{
                'requests':{'current':75000-remaining,'limit_day':75000},
                'subscription':{'active':True}}}
            r = SimpleNamespace(json=lambda:body,status_code=200,ok=True,raise_for_status=lambda:None)
        else:
            r = fake_get(url, **kw)
            count += 1
            if count != anomaly_at:
                remaining -= 1
            if not hasattr(r,'status_code'):
                r.status_code=200
            if not hasattr(r,'ok'):
                r.ok=200<=r.status_code<300
        r.headers={'x-ratelimit-requests-limit':'75000','x-ratelimit-requests-remaining':str(remaining),
            'x-ratelimit-limit':'450','x-ratelimit-remaining':str(449-count)}
        return r
    return get

def test_strict_raw_preserves_envelope_for_parser_and_sticky_pause():
    t, _ = transport()
    original=response(69999,rows=[{'fixture':{'id':1}}])
    with patch.object(m.requests,'get',side_effect=[response(70000,status=True),original,response(69999,rows=[])]) as get:
        assert t.fetch_response('/fixtures',{'date':'2020-01-01'}) is original
        try:
            t.fetch_response('/fixtures',{'date':'2020-01-02'})
        except m.HistoryQuotaPaused as exc:
            assert str(exc)=='quota_changed_reset_or_stale'
        else:
            raise AssertionError('strict transport must propagate a quota stop')
        assert t.fetch('/fixtures',{})==[]
        assert get.call_count==t.calls==3
