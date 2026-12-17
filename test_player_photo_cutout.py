import io
from types import SimpleNamespace

from PIL import Image

import netrattler_stats_match_cards as cards


def _img(cutout):
    im = Image.new("RGBA", (200, 200), (0, 0, 0, 0) if cutout else (255, 255, 255, 255))
    for x in range(50, 150):
        for y in range(30, 200):
            im.putpixel((x, y), (x, y, 90, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_cutout_from_later_source_beats_opaque_portrait(monkeypatch):
    opaque, cutout = _img(False), _img(True)

    def get(url, **kw):
        if "searchplayers" in url:
            return SimpleNamespace(ok=True, json=lambda: {"player": [{
                "strSport": "Soccer", "strPlayer": "Test Player", "strCutout": "https://x/cut.png"}]})
        body = cutout if url.endswith("cut.png") else opaque
        return SimpleNamespace(ok=True, content=body, json=lambda: {})

    monkeypatch.setattr(cards.requests, "get", get)
    monkeypatch.setattr("netrattler_espn_photo.espn_photo", lambda n: "https://x/opaque.png")
    cards._PLAYER_CACHE.clear()
    assert cards._player_photo("Test Player", "Test FC") == cutout
