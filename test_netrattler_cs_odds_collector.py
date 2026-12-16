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


def test_sm_scores_converts_smarkets_prices(monkeypatch):
    import netrattler_cs_odds_collector as c

    class R:
        def __init__(self, js): self.js = js
        def json(self): return self.js

    def fake_get(url, **kw):
        if url.endswith("/markets/") and "/events/" in url:
            return R({"markets": [{"id": 9, "name": "Correct score"}]})
        if url.endswith("/contracts/"):
            return R({"contracts": [{"id": 1, "slug": "1-0"}, {"id": 2, "slug": "any-other-home-win"}, {"id": 3, "slug": "0-0"}]})
        return R({"1": {"offers": [{"price": 769}]}, "3": {"offers": [{"price": 455}]}})

    monkeypatch.setattr(c.requests, "get", fake_get)
    assert c.sm_scores(5) == {"1:0": 13.0, "0:0": 21.98}


def test_pin_scores_parses_labels_and_american_prices(monkeypatch):
    import netrattler_cs_odds_collector as c

    class R:
        def json(self):
            return [{"prices": [{"participantId": 1, "price": 821}, {"participantId": 2, "price": -150}, {"participantId": 3, "price": 4353}]}]

    monkeypatch.setattr(c.requests, "get", lambda *a, **k: R())
    ev = {"I": 9, "names": {1: "Tenerife 0, Alaves 0", 2: "Tenerife 1, Alaves 0", 3: "Tenerife 0, Alaves 3"}}
    assert c.pin_scores(ev) == {"0:0": 9.21, "1:0": 1.667, "0:3": 44.53}
