from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

from PIL import Image, ImageDraw
import netrattler_crest_identity as identity
import netrattler_stats_match_cards as cards
from test_netrattler_crest_retry import setup


def test_exact_official_fixture_identity():
    home, _ = identity.exact_official_crest("Tanta SC")
    away, _ = identity.exact_official_crest("Baladiyyat Al Mehalla")
    assert home.endswith("/Tanta_logo.png")
    assert away.endswith("/team_18036_0ebad038.png")
    assert identity.named_crest_url_matches_club("Tanta", home) is True
    assert identity.named_crest_url_matches_club("Tanta", away) is False
    assert identity.named_crest_url_matches_club("Tanta", home + "?different=1") is False
    assert identity.exact_official_crest("Tanta Company Sporting Club") == ("", "")
    assert identity.exact_official_crest("Ghazl El Mahalla") == ("", "")


def test_official_fallback_requires_exact_bytes_and_retries(monkeypatch):
    setup(monkeypatch)
    crest = Image.new("RGBA", (40, 40))
    ImageDraw.Draw(crest).rectangle((8, 8, 31, 31), fill="red")
    data = BytesIO()
    crest.save(data, format="PNG")
    payload = data.getvalue()
    url, _ = identity.exact_official_crest("Tanta")
    monkeypatch.setitem(identity._OFFICIAL_CRESTS, "tanta", (url, sha256(payload).hexdigest()))
    calls = []
    responses = iter([payload + b"changed", payload])
    def get(actual, **kwargs):
        assert actual == url and kwargs.get("allow_redirects") is False
        calls.append(actual)
        return SimpleNamespace(ok=True, status_code=200, content=next(responses))
    monkeypatch.setattr(cards.requests, "get", get)
    assert cards._badge_bytes("Tanta") == b""
    assert "tanta" not in cards._LOGO_CACHE
    assert cards._badge_bytes("Tanta") == payload
    assert cards._badge_bytes("Tanta") == payload
    assert calls == [url, url]


def test_free_agents_uses_only_the_known_opponent_and_competition():
    good = ("Free Agents", "Soweto Super United FC", "South Africa - 2nd Division")
    lookup = identity.fixture_crest_lookup(*good)
    assert lookup == "Free Agents FC Pretoria"
    assert identity.exact_official_crest(good[0]) == ("", "")
    assert identity.fixture_crest_lookup(good[0], "Soweto United", good[2]) == good[0]
    assert identity.fixture_crest_lookup(good[0], good[1], "Friendly") == good[0]
    assert identity.fixture_crest_lookup(good[0], good[1], None) == good[0]
    home, _ = identity.exact_official_crest(lookup)
    away, _ = identity.exact_official_crest(good[1])
    assert home.endswith("/14140932/logo2.png")
    assert away.endswith("/android-chrome-512x512.png")
    assert identity.named_crest_url_matches_club(lookup, away) is False
    assert identity.named_crest_url_matches_club(good[0], home) is False


def test_scoped_free_agents_hash_mismatch_is_fail_closed(monkeypatch):
    setup(monkeypatch)
    key = "Free Agents FC Pretoria"
    url, _ = identity.exact_official_crest(key)
    calls = []

    def get(actual, **kwargs):
        assert actual == url and kwargs.get("allow_redirects") is False
        calls.append(actual)
        return SimpleNamespace(ok=True, status_code=200, content=b"not the official crest")

    monkeypatch.setattr(cards.requests, "get", get)
    assert cards._badge_bytes(key) == b""
    assert calls == [url]

def test_highbury_scoped_identity_and_adapter(monkeypatch):
    from datetime import datetime, timezone
    import netrattler_premium_telegram_adapter as adapter
    import netrattler_stadium_portrait as portrait

    home, away, league = "Cape Town City", "Highbury", "South Africa - 1st Division"
    lookup = identity.fixture_crest_lookup(away, home, league)
    assert lookup == "Highbury FC Gqeberha"
    assert identity.fixture_crest_lookup("Highbury FC", "Cape Town City FC", league) == lookup
    assert identity.fixture_crest_lookup(away, "Cape Town Spurs", league) == away
    assert identity.fixture_crest_lookup(away, home, "Friendly") == away
    assert identity.exact_official_crest(away) == ("", "")
    url, receipt = identity.exact_official_crest(lookup)
    assert receipt == "8fca3c3d4c1e449148ea665ce073fd25fd5f470cd632017e652844cd82e520c7"
    assert identity.named_crest_url_matches_club(lookup, url) is True
    assert identity.named_crest_url_matches_club(home, url) is False
    assert identity.named_crest_url_matches_club(lookup, url + "?size=other") is False

    def synthetic_png(colour):
        im = Image.new("RGBA", (48, 48))
        ImageDraw.Draw(im).ellipse((8, 8, 39, 39), fill=colour)
        data = BytesIO()
        im.save(data, format="PNG")
        return data.getvalue()

    payload = synthetic_png("yellow")
    monkeypatch.setitem(identity._OFFICIAL_CRESTS, "highbury gqeberha",
                        (url, sha256(payload).hexdigest()))
    setup(monkeypatch)
    calls = []

    def get(actual, **kwargs):
        assert actual == url and kwargs["allow_redirects"] is False
        calls.append(actual)
        body = payload + b"altered" if len(calls) == 1 else payload
        return SimpleNamespace(ok=True, status_code=200, content=body)

    monkeypatch.setattr(cards.requests, "get", get)
    assert cards._badge_bytes(lookup) == b""
    assert cards._badge_bytes(lookup) == payload
    assert cards._badge_bytes(lookup) == payload
    assert calls == [url, url]

    monkeypatch.setattr(portrait, "master_ready", lambda: True)
    monkeypatch.setattr(portrait, "render_regular", lambda *args, **kw: b"rendered")
    observed = []
    def provider(team):
        observed.append(team)
        return synthetic_png("blue") if team == home else cards._badge_bytes(team)
    tip = {"match": f"{home} vs {away}", "home": home, "away": away, "league": league,
           "odds": 1.88, "btts_odds": 1.88, "btts_bookmaker": "Pinnacle",
           "bookmaker": "Pinnacle", "btts_selection": "yes",
           "kickoff": datetime(2026, 12, 11, 17, 30, tzinfo=timezone.utc)}
    assert adapter.render([("btts", tip)], "2026-12-11", crest_provider=provider) == b"rendered"
    assert observed == [home, lookup]
