"""Anbieter-Quittungen: nur echte IDs, nur eindeutige Zuordnung, sonst gesperrt."""
import netrattler_prop_sources as ps
from netrattler_provider_receipts import attach_identities, match_player, quote_receipt
from netrattler_candidate_dispatch import receipt_fields

SQUAD = [(1, "A. González", 10), (2, "H. Kane", 10), (3, "M. Silva", 20), (4, "M. Silva", 20)]


def fake_get(path, params):
    if path == "/fixtures":
        return [{"fixture": {"id": 99, "date": "2026-12-16T20:00:00+01:00"},
                 "teams": {"home": {"id": 10, "name": "Alpha FC"}, "away": {"id": 20, "name": "Beta United"}}}]
    names = {10: ["A. González", "H. Kane"], 20: ["M. Silva", "M. Silva"]}[params["team"]]
    first = {10: 1, 20: 3}[params["team"]]
    return [{"players": [{"id": first + i, "name": n} for i, n in enumerate(names)]}]


def row(player, **kw):
    return dict(player=player, match="Alpha FC vs Beta United", team="",
                **quote_receipt("kambi", "2026-12-16T10:00:00+00:00", "ub", 5, 6), **kw)


def same(a, b):
    return str(a).casefold() == str(b).casefold()


def test_receipt_needs_every_provider_id_and_fetch_time():
    assert quote_receipt("kambi", "t", "ub", 5, 6)["quote_id"] == "kambi:ub:5:6"
    assert quote_receipt("kambi", "t", "ub", 5, None) == {}
    assert quote_receipt("kambi", "", "ub", 5, 6) == {}


def test_player_match_is_unique_only():
    assert match_player("Armando González", SQUAD)[0] == 1
    assert match_player("Harry Kane", SQUAD)[0] == 2
    assert match_player("Marco Silva", SQUAD) is None          # zwei Kandidaten
    assert match_player("Kane", SQUAD) is None                 # nur Nachname
    assert match_player("Harry Kane", [(9, "Harvey Kane", 1)]) is None


def test_attach_fills_identity_and_leaves_unclear_rows_locked():
    good, twin, other = row("Harry Kane"), row("Marco Silva"), dict(row("Harry Kane"), match="Alpha FC vs Gamma")
    wrong_side = dict(row("Harry Kane"), team="Beta United")
    bare = dict(player="Harry Kane", match="Alpha FC vs Beta United")
    stats = attach_identities([good, twin, other, wrong_side, bare], "2026-12-16", "", same_team=same, get=fake_get)
    assert (good["fixture_id"], good["home_id"], good["away_id"], good["player_id"], good["team"]) == (
        "99", "10", "20", "2", "Alpha FC")
    assert good["kickoff"] == "2026-12-16T20:00:00+01:00"
    assert all("fixture_id" not in r for r in (twin, other, wrong_side, bare))
    assert stats["resolved"] == 1 and stats["squad_calls"] == 2
    assert {"fixture_id", "quote_id", "quote_observed_at", "player_id"} <= set(receipt_fields(good))


def test_without_api_key_nothing_happens():
    r = row("Harry Kane")
    assert attach_identities([r], "2026-12-16", "", same_team=same)["resolved"] == 0
    assert "fixture_id" not in r


def test_kambi_feed_keeps_outcome_id(monkeypatch):
    def raw(url, params=None, timeout=6):
        if "listView" in url:
            return {"events": [{"event": {"id": 7, "homeName": "Alpha FC", "awayName": "Beta United"}}]}
        return {"betOffers": [{"criterion": {"label": "Player's shots on target"},
                               "outcomes": [{"id": 555, "label": "Over 0.5", "participant": "Kane, Harry",
                                             "odds": 1800, "line": 500}]}]}
    monkeypatch.setattr(ps, "_get_json_raw", raw)
    ps._KAMBI_LIST_CACHE.clear(); ps._KAMBI_OFFER_CACHE.clear()
    fn = getattr(ps, "fetch_kambi_player_props")
    rows = fn("Alpha FC", "Beta United", brand="qa")
    assert rows and rows[0]["quote_id"] == "kambi:qa:7:555" and rows[0]["quote_observed_at"]
    ps._KAMBI_LIST_CACHE.clear(); ps._KAMBI_OFFER_CACHE.clear()
