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


def test_union_saint_gilloise_press_original_native_and_transparent(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from hashlib import sha256
    import pytest
    from netrattler_candidate_dispatch import _checked_asset, restore_record
    from netrattler_candidate_production import _asset_signature
    from netrattler_premium_live_bridge import _raw_asset

    team = "Union St. Gilloise"
    data = identity.official_press_crest_bytes(team, native_id=1393, fixture_provider="api-football")
    assert sha256(data).hexdigest() == "90b0249f40b316ffb6d8007c6a8d7d363da90b5ca3f754575024a81f7a0309cd"
    assert identity.official_press_crest_bytes("Union Saint-Gilloise", native_id="1393", fixture_provider="apifootball") == data
    for other in ("Union", "USG", "Union Berlin", "Union Saint-Gilloise Women", "Union Saint-Gilloise U19"):
        assert not identity.official_press_crest_bytes(other)
    for wrong, provider in ((1394,"api-football"),(True,"api-football"),("1393","espn"),("1393",""),("","api-football")):
        assert not identity.official_press_crest_bytes(team, native_id=wrong, fixture_provider=provider)
    with Image.open(BytesIO(data)) as im:
        assert im.size == (394,471)
        assert im.mode == "RGBA"
        assert im.getchannel("A").getextrema() == (0,255)
        assert im.getpixel((0,0))[3] == 0
        # The white disc between the coloured USG letters and border is
        # enclosed source art, not exterior matte. Keep opaque white pixels.
        white_interior = sum(p[3]==255 and min(p[:3])>=248 for p in im.crop((45,250,350,435)).getdata())
        assert white_interior > 2000

    def deny_network(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(cards.requests, "get", deny_network)
    # The generic name-only builder/preview crest loader must not receive the
    # new local press route; only exact single-candidate and hash restoration.
    from unittest.mock import Mock
    class RestoreCards:
        _badge_bytes = Mock(side_effect=lambda label: data if label=="Other" else b"")
    restore = RestoreCards()
    digest = _asset_signature(_raw_asset(data,"away"))
    state={"original":{"home":"Other","away":team,"home_crest":{"asset_digest":digest},"away_crest":{"asset_digest":digest}}}
    restored=restore_record(restore,state)
    assert restored["away_crest"].tobytes() == _raw_asset(data,"away").tobytes()
    restore._badge_bytes.assert_called_once_with("Other")
    restore._badge_bytes.reset_mock()
    state["original"]["away_crest"]["asset_digest"]="not-original"
    with pytest.raises(ValueError):
        restore_record(restore,state)
    assert [call.args[0] for call in restore._badge_bytes.call_args_list]==["Other",team]
    candidate={"home":"Other","away":team,"away_id":"1393","fixture_id":"1558724","fixture_provider":"api-football"}
    assert _checked_asset(deny_network,"away",40,"goal",candidate,None).tobytes() == _raw_asset(data,"away").tobytes()
    for change in ({"away_id":"1394"},{"away_id":None},{"fixture_provider":"espn"},{"fixture_provider":None}):
        with pytest.raises(ValueError,match="Missing authentic image bytes"):
            _checked_asset(deny_network,"away",40,"goal",{**candidate,**change},None)
