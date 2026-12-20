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

def test_guarda_owner_crest_stays_exact_and_has_transparent_exterior(monkeypatch):
    from io import BytesIO
    from PIL import Image

    data = identity.owner_supplied_crest_bytes("Guarda")
    assert data.startswith(b"\x89PNG")
    for team in ("Guarda FC", "Guarda FC SAD", "Guarda Futebol Clube"):
        assert identity.owner_supplied_crest_bytes(team) == data
    for team in ("Guarda Desportiva", "Guarda Unida", "Guarda FC U19", "Beira-Mar"):
        assert not identity.owner_supplied_crest_bytes(team)
    with Image.open(BytesIO(data)) as im:
        alpha = im.convert("RGBA").getchannel("A")
        assert im.size == (139, 181)
        assert alpha.getextrema() == (0, 255)
        assert alpha.getpixel((0, 0)) == 0
        assert alpha.getpixel((69, 31)) == 255  # keep the black GFC band

    def deny_network(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(cards, "_BADGE_CACHE", {})
    monkeypatch.setattr(cards.requests, "get", deny_network)
    assert cards._badge_bytes("Guarda") == data

def test_real_oviedo_owner_crest_offline_and_strict_asset(monkeypatch):
    from netrattler_premium_live_bridge import _raw_asset

    from hashlib import sha256

    data = identity.owner_supplied_crest_bytes("Real Oviedo")
    assert sha256(data).hexdigest() == "970a5bea7180f2861d0d31e65c7d822dfeddbcf475de3b5342c8c6af9541ca14"
    assert data.startswith(b"\x89PNG")
    assert identity.owner_supplied_crest_bytes("Real Oviedo CF") == data
    for team in ("Oviedo", "Real Oviedo B", "Real Oviedo Femenino", "Real Oviedo U19", "Tenerife"):
        assert not identity.owner_supplied_crest_bytes(team)
    im = _raw_asset(data, "away", 40)
    assert im.size == (100, 100)
    assert im.getchannel("A").getextrema() == (0, 255)

    def deny_network(*a, **k):
        raise AssertionError("network used")

    monkeypatch.setattr(cards, "_BADGE_CACHE", {})
    monkeypatch.setattr(cards.requests, "get", deny_network)
    assert cards._badge_bytes("Real Oviedo") == data
