import netrattler_crest_identity as identity
import netrattler_stats_match_cards as cards


def test_js_el_omrane_owner_crest_exact_identity():
    data = identity.owner_supplied_crest_bytes("JS El Omrane")
    assert data.startswith(b"\x89PNG")
    assert identity.owner_supplied_crest_bytes("JS Omrane") == data
    assert identity.owner_supplied_crest_bytes("Omrane") == b""


def test_badge_bytes_uses_owner_crest_without_network(monkeypatch):
    cards._BADGE_CACHE.pop(cards._norm("JS El Omrane"), None)
    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(cards.requests, "get", boom)
    assert cards._badge_bytes("JS El Omrane") == identity.owner_supplied_crest_bytes("JS El Omrane")


def test_all_owner_crests_load_and_are_exact():
    for name in ("Ayutthaya United", "Buriram United", "Inter Kashi",
                 "NorthEast United FC", "North East United", "Club Africain", "JS El Omrane"):
        assert identity.owner_supplied_crest_bytes(name).startswith(b"\x89PNG"), name
    for name in ("Inter", "Kashi", "Buriram City", "Africain Sports", "United"):
        assert identity.owner_supplied_crest_bytes(name) == b"", name


def test_batch2_owner_crests_exact():
    for name in ("RFC Seraing", "Beerschot", "West Ham United", "Bristol City"):
        assert identity.owner_supplied_crest_bytes(name).startswith(b"\x89PNG"), name
    for name in ("West Ham United Women", "Bristol Rovers", "Seraing United"):
        assert identity.owner_supplied_crest_bytes(name) == b"", name

def test_ofc_adiake_crest_exact_and_transparent(monkeypatch):
    from io import BytesIO
    from PIL import Image

    data = identity.owner_supplied_crest_bytes("OFC Adiaké")
    assert data.startswith(b"\x89PNG")
    assert identity.owner_supplied_crest_bytes("OFC Adiake") == data
    assert identity.owner_supplied_crest_bytes("Olympique Football Club d’Adiaké") == data
    for other in ("Adiaké", "ISCA", "OFC Adiaké U20", "OFC Adiaké Women"):
        assert not identity.owner_supplied_crest_bytes(other)
    with Image.open(BytesIO(data)) as im:
        alpha = im.convert("RGBA").getchannel("A")
        assert alpha.getextrema() == (0, 255)
        assert not alpha.getpixel((0, 0))

    def deny_network(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(cards, "_BADGE_CACHE", {})
    monkeypatch.setattr(cards.requests, "get", deny_network)
    assert cards._badge_bytes("OFC Adiake") == data
