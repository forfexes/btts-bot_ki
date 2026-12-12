import netrattler_odds_harvester as h


def test_slim_raw_keeps_consumed_fields_and_leaves_source_row_untouched():
    row = {"odds": 1.8, "raw": {"captured_at": "t", "commence_time": "c", "line": "0.5", "stat": "corners",
                                "period": 1, "league": "L", "host": "https://22bet.com", "platform": "1xbet",
                                "brand": "atg", "market_type": "moneyline", "same_price_brands": ["a"], "x": None}}
    out = h._slim_raw(row)
    assert set(out["raw"]) == {"captured_at", "commence_time", "line", "stat", "period", "league",
                               "same_price_brands"}
    assert out["odds"] == 1.8 and row["raw"]["host"] == "https://22bet.com"


def test_slim_raw_without_raw():
    assert h._slim_raw({"odds": 2.0}) == {"odds": 2.0}
