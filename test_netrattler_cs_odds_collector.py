from netrattler_cs_odds_collector import parse_books, best_prices

def test_parse_and_best():
    item = {"bookmakers": [
        {"name": "Bet365", "bets": [{"id": 10, "values": [{"value": "1:0", "odd": "6.50"}, {"value": "0:0", "odd": "8"}, {"value": "x", "odd": "2"}]}]},
        {"name": "1xBet", "bets": [{"id": 10, "values": [{"value": "1:0", "odd": "7.10"}, {"value": "2:1", "odd": "1.00"}]},
                                   {"id": 1, "values": [{"value": "Home", "odd": "2"}]}]},
        {"name": "Empty", "bets": []}]}
    books = parse_books(item)
    assert books == {"Bet365": {"1:0": 6.5, "0:0": 8.0}, "1xBet": {"1:0": 7.1}}
    assert best_prices(books) == {"1:0": [7.1, "1xBet"], "0:0": [8.0, "Bet365"]}


def test_upsert_drops_duplicate_fixture_keys(monkeypatch):
    import netrattler_cs_odds_collector as m
    sent = []

    class R:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(m.requests, "post", lambda *a, **kw: sent.append(kw["json"]) or R())
    c = m.Collector.__new__(m.Collector)
    c.sb, c.h = "x", {}
    c.upsert([{"fixture_id": 1, "captured_at": "t", "v": 1},
              {"fixture_id": 1, "captured_at": "t", "v": 2},
              {"fixture_id": 2, "captured_at": "t", "v": 3}])
    assert [x["v"] for x in sent[0]] == [2, 3]


def test_x1_scores_decodes_22bet_group_33():
    from netrattler_cs_odds_collector import x1_scores
    g = {"GE": [{"G": 33, "E": [[{"T": 731, "P": 1, "C": 8}, {"T": 731, "P": 2.001, "C": 8.5},
                                 {"T": 731, "C": 11.6}, {"T": 731, "P": 0.002, "C": 15}, {"T": 3786, "C": 15}]]},
                {"G": 1, "E": [[{"T": 1, "C": 2.1}]]}]}
    assert x1_scores(g) == {"1:0": 8.0, "2:1": 8.5, "0:0": 11.6, "0:2": 15.0}


def test_x1_match_requires_unique_name_and_time():
    from netrattler_cs_odds_collector import x1_match
    rows = [{"home": "Crystal Palace", "away": "Sunderland", "kickoff": "2026-12-16T19:45:00+00:00"}]
    ko = 1797450300  # 2026-12-16 19:45 UTC
    games = [{"I": 1, "O1": "crystal palace", "O2": "sunderland", "S": ko + 600},
             {"I": 2, "O1": "Crystal Palace", "O2": "Sunderland", "S": ko + 86400}]
    pairs = x1_match(rows, games, lambda n: n.lower())
    assert [g["I"] for _, g in pairs] == [1]


def _cs_result_row(fid=1, **overrides):
    return {**dict(fixture_id=fid, kickoff="2020-01-01T15:00:00+00:00",
                   league_id=10, home="Home FC", away="Away FC"), **overrides}


def _cs_provider_result(fid=1, **overrides):
    return {**dict(fixture={"id": fid, "date": "2020-01-01T16:00:00+01:00",
                            "status": {"short": "FT"}},
                   league={"id": 10}, teams={"home": {"name": "Home FC"},
                                             "away": {"name": "Away FC"}},
                   score={"fulltime": {"home": 0, "away": 2}}), **overrides}


def _run_results(monkeypatch, rows, response):
    import netrattler_cs_odds_collector as m
    gets, apis, patches = [], [], []

    class R:
        def raise_for_status(self):
            pass

        headers = {"Content-Range": f"0-{len(rows)-1}/{len(rows)}"}

        def json(self):
            return rows

    monkeypatch.setattr(m.requests, "get", lambda *a, **kw: gets.append(kw) or R())
    monkeypatch.setattr(m.requests, "patch", lambda *a, **kw: patches.append(kw) or R())
    c = m.Collector.__new__(m.Collector)
    c.sb, c.h = "test", {}
    c.api = lambda *a: apis.append(a) or (response(a) if callable(response) else response)
    return c.results(), gets, apis, patches


def test_results_same_fixture_snapshots_patch_only_exact_identity_and_both_null(monkeypatch):
    # Repeated snapshots and differing equivalent timezone renderings are normal.
    rows = [_cs_result_row(), _cs_result_row(kickoff="2020-01-01T15:00:00Z")]
    result, gets, apis, patches = _run_results(monkeypatch, rows, {"response": [_cs_provider_result()]})
    assert result == 1
    assert len(gets) == len(apis) == len(patches) == 1
    assert gets[0]["params"]["select"] == "fixture_id,kickoff,league_id,home,away"
    assert gets[0]["params"]["ft_home"] == gets[0]["params"]["ft_away"] == "is.null"
    assert gets[0]["params"]["limit"] == 2000
    assert apis == [("/fixtures", {"ids": "1"})]
    assert patches[0]["params"] == {"fixture_id": "eq.1", "kickoff": "eq.2020-01-01T15:00:00+00:00",
                                    "league_id": "eq.10", "home": "eq.Home FC", "away": "eq.Away FC",
                                    "ft_home": "is.null", "ft_away": "is.null"}
    assert patches[0]["json"] == {"ft_home": 0, "ft_away": 2}
    assert patches[0]["headers"]["Prefer"] == "return=minimal"


def test_results_conflicting_local_identities_are_not_requested(monkeypatch):
    rows = [_cs_result_row(), _cs_result_row(away="Other"), _cs_result_row(),
            _cs_result_row(2, kickoff="2020-01-01T15:00:00"), _cs_result_row(2),
            _cs_result_row(True), _cs_result_row("3"), _cs_result_row(4, league_id=0)]
    result, gets, apis, patches = _run_results(monkeypatch, rows, {"response": []})
    assert result == 0 and len(gets) == 1 and apis == patches == []


def test_results_never_updates_unrequested_or_duplicate_provider_ids(monkeypatch):
    result, _, apis, patches = _run_results(monkeypatch, [_cs_result_row()],
        {"response": [_cs_provider_result(), _cs_provider_result(),
                      _cs_provider_result(3), _cs_provider_result(True), _cs_provider_result("1")]})
    assert result == 0 and len(apis) == 1 and patches == []


def test_results_rejects_incomplete_non_terminal_and_mismatched_results(monkeypatch):
    bad = [
        _cs_provider_result(fixture={"id": 1, "date": "2020-01-02T15:00:00Z", "status": {"short": "FT"}}),
        _cs_provider_result(fixture={"id": 1, "date": "2020-01-01T15:00:00Z", "status": {"short": "NS"}}),
        _cs_provider_result(league={"id": 11}),
        _cs_provider_result(teams={"home": {"name": "Away FC"}, "away": {"name": "Home FC"}}),
        _cs_provider_result(teams=None),
        _cs_provider_result(score={"fulltime": {"home": None, "away": 2}}),
        _cs_provider_result(score={"fulltime": {"home": "0", "away": 2}}),
        _cs_provider_result(score={"fulltime": {"home": False, "away": 2}}),
        _cs_provider_result(score={"fulltime": {"home": -1, "away": 2}}),
        _cs_provider_result(score={"penalty": {"home": 4, "away": 2}}),
        _cs_provider_result(1.0),
    ]
    for f in bad:
        result, _, apis, patches = _run_results(monkeypatch, [_cs_result_row()], {"response": [f]})
        assert result == 0 and len(apis) == 1 and patches == []


def test_results_bounded_existing_batches_success(monkeypatch):
    rows = [_cs_result_row(fid) for fid in range(1, 22)]

    def response(args):
        ids = [int(x) for x in args[1]["ids"].split("-")]
        return {"errors": [], "response": [_cs_provider_result(fid) for fid in ids]}

    result, gets, apis, patches = _run_results(monkeypatch, rows, response)
    assert result == 21 and len(gets) == 1 and len(apis) == 2 and len(patches) == 21
    assert len(apis[0][1]["ids"].split("-")) == 20
    assert apis[1][1]["ids"] == "21"


def test_results_provider_error_stops_before_second_batch(monkeypatch):
    rows = [_cs_result_row(fid) for fid in range(1, 22)]
    for error in ({"limit": "exceeded"}, ["rate limited"], "unavailable"):
        result, gets, apis, patches = _run_results(monkeypatch, rows,
            {"errors": error, "response": [_cs_provider_result(1)]})
        assert result == 0 and len(gets) == len(apis) == 1 and patches == []


def test_results_error_after_success_preserves_count_and_stops(monkeypatch):
    rows = [_cs_result_row(fid) for fid in range(1, 42)]

    def response(args):
        ids = [int(x) for x in args[1]["ids"].split("-")]
        if ids[0] == 1:
            return {"errors": {}, "response": [_cs_provider_result(1)]}
        return {"errors": {"limit": "exceeded"}, "response": [_cs_provider_result(ids[0])]}

    result, gets, apis, patches = _run_results(monkeypatch, rows, response)
    assert result == 1 and len(gets) == 1 and len(apis) == 2 and len(patches) == 1
    assert patches[0]["params"]["fixture_id"] == "eq.1"


def test_results_malformed_envelope_fails_closed(monkeypatch):
    rows = [_cs_result_row(fid) for fid in range(1, 22)]
    for payload in (None, [], {"response": {}}, {"errors": []}, {"response": None}):
        result, _, apis, patches = _run_results(monkeypatch, rows, payload)
        assert result == 0 and len(apis) == 1 and patches == []


def test_optional_source_hard_denials_stop_before_parse_or_other_requests(monkeypatch):
    import netrattler_cs_odds_collector as m
    from unittest.mock import Mock
    import copy
    hosts = ["https://first.invalid", "https://second.invalid", "https://third.invalid"]
    monkeypatch.setattr(m, "X1_HOSTS", hosts)
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    monkeypatch.setenv("CS_X1", "1")
    monkeypatch.setenv("CS_X1_CHAMPS", "2")
    game = {"I": 1, "O1": "Test Home", "O2": "Test Away", "S": 1797450300}
    game2 = {"I": 2, "O1": "Test Home Two", "O2": "Test Away Two", "S": 1797450300}

    def response(status, value=None):
        r = Mock(status_code=status, headers={"content-type": "application/json"}, text="synthetic")
        r.json.return_value = {"Value": value}
        if status in (401, 402, 403, 406, 429):
            r.json.side_effect = AssertionError("denial body must not be parsed")
        return r

    for status in (401, 402, 403, 406, 429):
        for prefix in ([], [response(200, [game])],
                       [response(200, [game]), response(200, [{"LI": 1, "GC": 2}, {"LI": 2, "GC": 1}])]):
            monkeypatch.setattr(m, "X1_STATE", {"denied": None}, raising=False)
            get = Mock(side_effect=prefix + [response(status)])
            monkeypatch.setattr(m.requests, "get", get)
            assert m.x1_games() == (None, [])
            assert get.call_count == len(prefix) + 1
            assert m.x1_games() == (None, [])
            assert get.call_count == len(prefix) + 1
        c = m.Collector.__new__(m.Collector)
        rows = [{"home": g["O1"], "away": g["O2"], "kickoff": "2026-12-16T19:45:00+00:00",
                 "books": {}, "best": {}} for g in (game, game2)]
        before = copy.deepcopy(rows)
        # Listing was already obtained before the detail denial; no live transport.
        with monkeypatch.context() as detail_patch:
            detail_patch.setattr(m, "X1_STATE", {"denied": None}, raising=False)
            detail_patch.setattr(m, "x1_games", lambda: (hosts[0], [game, game2]))
            get = Mock(side_effect=[response(status)])
            detail_patch.setattr(m.requests, "get", get)
            assert c.add_x1(rows) == 0 and rows == before
            assert get.call_count == 1
            assert c.add_x1(rows) == 0 and rows == before
            assert get.call_count == 1


def _paged_run(monkeypatch, pages):
    import netrattler_cs_odds_collector as m
    from unittest.mock import Mock
    replies = []
    for rows, span in pages:
        reply = Mock(headers={"Content-Range": span})
        reply.json.return_value = rows
        replies.append(reply)
    get, patch = Mock(side_effect=replies), Mock()
    monkeypatch.setattr(m.requests, "get", get)
    monkeypatch.setattr(m.requests, "patch", patch)
    c = m.Collector.__new__(m.Collector)
    c.sb, c.h = "test", {}
    c.api = Mock(return_value={"response": [_cs_provider_result(1), _cs_provider_result(2)]})
    return c.results(), get, c.api, patch


def test_page_cap_does_not_hide_conflicting_identity_or_next_fixture(monkeypatch):
    pages = [([_cs_result_row()] * 1000, "0-999/1002"),
             ([_cs_result_row(away="Changed"), _cs_result_row(2)], "1000-1001/1002")]
    count, get, api, patch = _paged_run(monkeypatch, pages)
    api.assert_called_once_with("/fixtures", {"ids": "2"})
    assert count == 1 and patch.call_args.kwargs["params"]["fixture_id"] == "eq.2"
    assert [call.kwargs["params"]["offset"] for call in get.call_args_list] == [0, 1000]
    assert all(call.kwargs["headers"]["Prefer"] == "count=exact" for call in get.call_args_list)
    assert all(call.kwargs["params"]["order"] == "fixture_id.asc,captured_at.asc"
               for call in get.call_args_list)


def test_invalid_or_changing_page_set_blocks_all_provider_and_patch_calls(monkeypatch):
    for tail in ("0-0/2", "1-1/3", "1-1/*", "1-2/2", "", "1-1/1"):
        pages = [([_cs_result_row()], "0-0/2"), ([_cs_result_row(2)], tail)]
        count, get, api, patch = _paged_run(monkeypatch, pages)
        assert count == 0 and not api.called and not patch.called


def test_empty_snapshot_set_costs_no_provider_call(monkeypatch):
    count, get, api, patch = _paged_run(monkeypatch, [([], "*/0")])
    assert count == 0 and get.call_count == 1 and not api.called and not patch.called


def _cs_quota_fixture(daily_left, *, status=False, code=200, errors=None):
    from unittest.mock import Mock
    r = Mock(status_code=code)
    r.headers = {"x-ratelimit-requests-limit": "75000",
                 "x-ratelimit-requests-remaining": str(daily_left),
                 "x-ratelimit-limit": "450", "x-ratelimit-remaining": "449"}
    if status:
        r.json.return_value = {"get": "status", "errors": [],
            "response": {"requests": {"current": 75000-daily_left, "limit_day": 75000},
                         "subscription": {"active": True}}}
    else:
        r.json.return_value = {"errors": errors or [], "response": [], "paging": {"total": 1}}
    return r


def _cs_quota_collector():
    import netrattler_cs_odds_collector as m
    c = m.Collector.__new__(m.Collector)
    c.ak, c.calls = "test", 0
    now = [100.0]
    c.quota_guard = m.HistoryQuotaGuard(clock=lambda: now[0],
                                        sleep=lambda delay: now.__setitem__(0, now[0]+delay))
    return c


def test_cs_quota_status_precedes_paid_calls_and_retains_reserve():
    import netrattler_cs_odds_collector as m
    from unittest.mock import patch
    c = _cs_quota_collector()
    with patch.object(m.requests, "get", side_effect=[
            _cs_quota_fixture(73844, status=True), _cs_quota_fixture(73843),
            _cs_quota_fixture(73842)]) as get:
        assert c.api("/fixtures", {})["response"] == []
        assert c.api("/odds", {})["response"] == []
    assert c.calls == 3
    assert [x.args[0].split("/")[-1] for x in get.call_args_list] == ["status", "fixtures", "odds"]
    assert all(x.kwargs["allow_redirects"] is False for x in get.call_args_list)


def test_cs_quota_reserve_denial_and_stale_headers_stop_without_more_calls():
    import netrattler_cs_odds_collector as m
    from unittest.mock import patch
    for replies, reason, count in [
        ([_cs_quota_fixture(10000, status=True)], "daily_reserve", 1),
        ([_cs_quota_fixture(73844, status=True, code=429)], "provider_http_429", 1),
        ([_cs_quota_fixture(73844, status=True), _cs_quota_fixture(73844)], "quota_changed_reset_or_stale", 2),
        ([_cs_quota_fixture(73844, status=True), _cs_quota_fixture(73843, errors={"access":"suspended"})], "provider_response_error", 2),
    ]:
        c = _cs_quota_collector()
        with patch.object(m.requests, "get", side_effect=replies) as get:
            for _ in range(2):
                try:
                    c.api("/fixtures", {})
                except m.HistoryQuotaPaused as exc:
                    assert str(exc) == reason
                else:
                    raise AssertionError("quota denial was not sticky")
            assert get.call_count == count


def test_cs_quota_counts_status_against_local_cap():
    import netrattler_cs_odds_collector as m
    from unittest.mock import patch
    c = _cs_quota_collector()
    with patch.object(m, "MAX_CALLS", 1), patch.object(m.requests, "get",
            return_value=_cs_quota_fixture(73844, status=True)) as get:
        try:
            c.api("/fixtures", {})
        except m.HistoryQuotaPaused as exc:
            assert str(exc) == "local_request_cap"
        else:
            raise AssertionError("data request exceeded local cap")
        get.assert_called_once()
