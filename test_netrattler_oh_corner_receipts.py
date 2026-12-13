from datetime import datetime, timedelta, timezone
import netrattler_apif_corner_quotes as q

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
KO = NOW + timedelta(hours=3)


def row(book="1x_22bet", market="corners_9_5", odds="1.85", age=5, home="Alverca", away="Casa Pia"):
    return {"bookmaker": book, "home_team": home, "away_team": away, "market": market,
            "selection": market.replace("corners_", "over_"), "odds": odds,
            "imported_at": (NOW - timedelta(minutes=age)).isoformat()}


def go(rows):
    return q.odds_history_corner_receipts("Alverca", "Casa Pia", "2026-12-13", 7, 11, 12, KO, NOW, rows=rows)


def test_fresh_22bet_row_becomes_receipt_with_real_observation_time():
    got = go([row()])
    r = got[9.5]
    assert r["bookmaker_odds"] == 1.85 and r["fixture_id"] == "7" and r["home_id"] == "11"
    assert r["quote_observed_at"] == (NOW - timedelta(minutes=5)).isoformat()
    assert r["price_estimated"] is False and r["quote_id"].startswith("7:1x_22bet:")


def test_stale_wrong_match_unknown_book_and_bad_line_are_rejected():
    assert go([row(age=50)]) == {}
    assert go([row(home="Other FC")]) == {}
    assert go([row(book="randomsite")]) == {}
    assert go([row(market="corners_3_5")]) == {}
    assert go([row(odds="1.0")]) == {}


def test_conflicting_prices_at_same_time_are_dropped_and_best_price_wins():
    assert go([row(odds="1.8"), row(odds="1.9")]) == {}
    got = go([row(book="1x_22bet", odds="1.85"), row(book="kambi_ub", odds="1.9")])
    assert got[9.5]["bookmaker_odds"] == 1.9


def feed_row(**kw):
    base = row(**kw)
    base.update(match_id="1x_77", raw={"commence_time": KO.isoformat(), "captured_at": (NOW - timedelta(minutes=5)).isoformat()})
    return base


def test_feed_identifies_small_league_match_without_any_other_provider():
    got = q.feed_corner_receipts("Alverca", "Casa Pia", "2026-12-13", NOW, rows=[feed_row()])
    r = got[9.5]
    assert r["fixture_id"] == "1x_77" and r["fixture_provider"] == "1xbet-feed"
    assert r["home_id"] != r["away_id"] and r["quote_observed_at"] == (NOW - timedelta(minutes=5)).isoformat()


def test_feed_rejects_started_ambiguous_or_missing_kickoff():
    started = feed_row(); started["raw"] = {"commence_time": (NOW - timedelta(hours=1)).isoformat(), "captured_at": NOW.isoformat()}
    assert q.feed_corner_receipts("Alverca", "Casa Pia", "2026-12-13", NOW, rows=[started]) == {}
    other = feed_row(); other["match_id"] = "1x_78"
    assert q.feed_corner_receipts("Alverca", "Casa Pia", "2026-12-13", NOW, rows=[feed_row(), other]) == {}
    bare = feed_row(); bare["raw"] = {}
    assert q.feed_corner_receipts("Alverca", "Casa Pia", "2026-12-13", NOW, rows=[bare]) == {}


def test_rows_captured_in_this_run_are_used_before_the_database(monkeypatch):
    import netrattler_keyless_odds as k
    live = feed_row(); live.pop("imported_at")
    live["match_date"] = "2026-12-13"
    live["raw"]["captured_at"] = (NOW - timedelta(minutes=2)).isoformat()
    monkeypatch.setattr(k, "RUN_CORNER_ROWS", [live])
    monkeypatch.setattr(q, "_oh_db_rows", lambda day: [])
    rows = q._oh_rows("2026-12-13")
    assert rows and rows[0]["imported_at"] == live["raw"]["captured_at"]
    got = q.feed_corner_receipts("Alverca", "Casa Pia", "2026-12-13", NOW, rows=rows)
    assert got[9.5]["quote_observed_at"] == live["raw"]["captured_at"]
