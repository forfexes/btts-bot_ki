import netrattler_crest_identity as identity
import netrattler_stats_match_cards as cards


def test_js_el_omrane_owner_crest_exact_identity():
    data = identity.owner_supplied_crest_bytes("JS El Omrane")
    assert data.startswith(b"\x89PNG")
    assert identity.owner_supplied_crest_bytes("JS Omrane") == data
    assert identity.owner_supplied_crest_bytes("Club Africain") == b""
    assert identity.owner_supplied_crest_bytes("Omrane") == b""


def test_badge_bytes_uses_owner_crest_without_network(monkeypatch):
    cards._BADGE_CACHE.pop(cards._norm("JS El Omrane"), None)
    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(cards.requests, "get", boom)
    assert cards._badge_bytes("JS El Omrane") == identity.owner_supplied_crest_bytes("JS El Omrane")
