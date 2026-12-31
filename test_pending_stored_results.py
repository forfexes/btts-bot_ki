"""Results already stored by our collectors must settle pending tips without provider quota."""
import netrattler_pending_result_backfill as b


def test_sportapiai_row_matches_pending_fixture_exactly():
    rows = b.parse_stored("sapiai_match", [{"fixture_id": 7, "home_team": "Hereford", "away_team": "Buxton",
                                            "home_score": 0, "away_score": 1}], "2026-12-08")
    (row, _), = b.select_rows(rows, [("Hereford", "Buxton", False)])
    assert (row["home_score"], row["away_score"], row["source"], row["event_id"]) == (0, 1, "sportapiai", "7")
    assert row["ht_home"] is None  # no half-time score is ever invented
    assert b.select_rows(rows, [("Hereford United U21", "Buxton", False)]) == []


def test_fdio_row_keeps_measured_half_time_and_skips_unscored():
    rows = b.parse_stored("fdio_match_stats", [
        {"match_id": "a", "home_team": "A Town", "away_team": "B City", "home_goals": 2, "away_goals": 0,
         "ht_home": 1, "ht_away": 0},
        {"match_id": "b", "home_team": "C", "away_team": "D", "home_goals": None, "away_goals": None},
    ], "2026-12-08")
    assert [(r["event_id"], r["ht_home"], r["ht_away"]) for r in rows] == [("a", 1, 0)]


def test_failed_read_yields_nothing():
    assert b.parse_stored("sapiai_match", {"message": "error"}, "2026-12-08") == []


def _read_pages(table, pages):
    from unittest.mock import patch, Mock
    replies = []
    for value in pages:
        response = Mock(ok=value != "http_error")
        response.json.return_value = value
        replies.append(response)
    with patch.object(b.requests, "get", side_effect=replies) as get:
        rows = b.stored_day(table, "2026-12-08")
        calls = [c.kwargs["params"] for c in get.call_args_list]
    return rows, calls


def _stored_fixture(i, table="sapiai_match", home=None, away=None):
    item = {"home_team": home or f"Home {i}", "away_team": away or f"Away {i}"}
    if table == "sapiai_match":
        item.update(fixture_id=i, home_score=1, away_score=0)
    else:
        item.update(match_id=str(i), home_goals=1, away_goals=0, ht_home=0, ht_away=0)
    return item


def test_stored_day_reads_second_page_for_both_tables():
    for table, ident in (("sapiai_match", "fixture_id"), ("fdio_match_stats", "match_id")):
        first = [_stored_fixture(i, table) for i in range(1, 1001)]
        last = _stored_fixture(1001, table, "Hereford", "Buxton")
        rows, calls = _read_pages(table, [first, [last]])
        assert len(rows) == 1001
        assert [c["offset"] for c in calls] == ["0", "1000"]
        assert all(c["order"] == ident + ".asc" for c in calls)
        assert all(c["and"] == "(match_date.gte.2026-12-08,match_date.lt.2026-12-09)" for c in calls)
        (hit, _), = b.select_rows(rows, [("Hereford", "Buxton", False)])
        assert hit["event_id"] == "1001"


def test_stored_day_checks_ambiguity_across_pages():
    first = [_stored_fixture(i) for i in range(1, 1001)]
    first[0] = _stored_fixture(1, home="Hereford", away="Buxton")
    rows, _ = _read_pages("sapiai_match", [first, [_stored_fixture(1001, home="Hereford", away="Buxton")]])
    assert len(rows) == 1001
    assert b.select_rows(rows, [("Hereford", "Buxton", False)]) == []


def test_stored_day_discards_incomplete_or_repeated_pages():
    first = [_stored_fixture(i) for i in range(1, 1001)]
    for invalid in ("http_error", {"message": "bad response"}, [first[-1]], [{"fixture_id": None}]):
        rows, calls = _read_pages("sapiai_match", [first, invalid])
        assert rows == [], invalid
        assert len(calls) == 2


def test_stored_day_exactly_full_page_requires_end_marker():
    first = [_stored_fixture(i) for i in range(1, 1001)]
    rows, calls = _read_pages("sapiai_match", [first, []])
    assert len(rows) == 1000 and len(calls) == 2


def test_stored_day_page_cap_fails_closed():
    pages = [[_stored_fixture(i) for i in range(base + 1, base + 1001)]
             for base in range(0, 30000, 1000)]
    rows, calls = _read_pages("sapiai_match", pages)
    assert rows == [] and len(calls) == 30
