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
