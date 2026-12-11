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
