from io import BytesIO
from types import SimpleNamespace
from PIL import Image, ImageDraw
import pytest
import netrattler_stats_match_cards as cards
import netrattler_flags

def png(opaque=False):
    im=Image.new("RGBA",(80,80),(255,255,255,255) if opaque else (0,0,0,0))
    ImageDraw.Draw(im).rectangle((15,15,65,65),fill=(40,80,200,255))
    b=BytesIO()
    im.save(b,format="PNG")
    return b.getvalue()

def setup(monkeypatch):
    monkeypatch.setattr(cards,"_LOGO_CACHE",{})
    monkeypatch.setattr(cards,"_BADGE_CACHE",{})
    monkeypatch.setattr(netrattler_flags,"flag_url",lambda *_:"")
    for name in ("_crest_from_index","_fl_logo","_wikidata_logo","_apifootball_logo","_allsports_logo","_sofascore_logo","_espn_logo","_wiki_badge"):
        monkeypatch.setattr(cards,name,lambda *_:"")
    monkeypatch.setattr(cards,"_search_badge",lambda *_:("",False))

def test_bad_cached_url_and_opaque_source_fall_through(monkeypatch):
    setup(monkeypatch)
    cards._LOGO_CACHE["qaclub"]="https://qa.invalid/stale"
    monkeypatch.setattr(cards,"_crest_from_index",lambda *_:"https://qa.invalid/opaque")
    monkeypatch.setattr(cards,"_espn_logo",lambda *_:"https://qa.invalid/good")
    calls=[]
    good=png()
    def get(url,**kwargs):
        calls.append(url)
        return SimpleNamespace(ok=not url.endswith("stale"),content=png(True) if url.endswith("opaque") else good)
    monkeypatch.setattr(cards.requests,"get",get)
    assert cards._badge_bytes("QA Club")==good
    assert calls==["https://qa.invalid/stale","https://qa.invalid/opaque","https://qa.invalid/good"]
    assert cards._LOGO_CACHE["qaclub"]=="https://qa.invalid/good"
    assert cards._badge_bytes("QA Club")==good
    assert len(calls)==3

def test_total_failure_is_not_cached(monkeypatch):
    setup(monkeypatch)
    monkeypatch.setattr(cards,"_crest_from_index",lambda *_:"https://qa.invalid/photo")
    good=png()
    responses=iter([SimpleNamespace(ok=False,content=b""),SimpleNamespace(ok=True,content=good)])
    monkeypatch.setattr(cards.requests,"get",lambda *_a,**_k:next(responses))
    assert cards._badge_bytes("QA Club")==b""
    assert not cards._BADGE_CACHE and not cards._LOGO_CACHE
    assert cards._badge_bytes("QA Club")==good


def _synthetic_image(color):
    im = Image.new("RGBA", (80, 80))
    ImageDraw.Draw(im).polygon([(40, 8), (71, 40), (40, 71), (8, 40)], fill=color)
    result = BytesIO()
    im.save(result, format="PNG")
    return result.getvalue()


def _configure_exact_fixture(monkeypatch, rows, picture_map):
    setup(monkeypatch)
    monkeypatch.setattr(cards, "_TEAM_LEAGUE", {})
    monkeypatch.setattr(cards, "_EXACT_CREST_CACHE_CHECKED", set())
    monkeypatch.setattr(cards, "_sb", lambda: ("https://qa.invalid/rest/v1/netrattler_match_cards", {"not-a-credential": "test"}))
    calls = []
    def get(url, **kw):
        calls.append((url, kw.get("params")))
        if url.endswith("/netrattler_crest_cache"):
            return SimpleNamespace(ok=True, json=lambda: rows)
        if url.endswith("/match_results"):  # team-form lookup of 1X2 cards: no history in QA
            return SimpleNamespace(ok=True, json=lambda: [])
        if url in picture_map:
            return SimpleNamespace(ok=True, content=picture_map[url])
        raise AssertionError(f"unexpected source request {url}")
    monkeypatch.setattr(cards.requests, "get", get)
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "1")
    return calls


def _test_cache_asset(name):
    return f"https://assets.football-logos.cc/logos/spain/700x700/{name}.abcd1234.png"


def _receipt_row(key, team, url):
    return {"team_key": f"v2:{key}", "team": team, "url": url}


def _regular_fixture(match, league):
    return {"match": match, "league": league, "bookmaker": "QA ONLY", "oddsYes": 1.8,
            "odds_observed": True, "selection": "YES", "commence_time": "2099-12-07T15:15:00Z"}


@pytest.mark.parametrize("market, home_name, away_name, league, country, selection, kickoff, day", [
    ("btts", "Burgos", "Cádiz", "Spain - LaLiga 2", "spain", "YES", "2099-12-07T15:15:00Z", "2099-12-07"),
    ("1x2", "Ascoli", "Juve Stabia", "Italy - Serie B", "italy", "1", "2026-12-08T16:15:00Z", "2026-12-08"),
])
def test_strict_send_primes_exact_persistent_badges_and_uses_live_renderer(
        monkeypatch, market, home_name, away_name, league, country, selection, kickoff, day):
    from datetime import datetime, timezone
    import netrattler_strict_delivery
    class BeforeFixture(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 8, 0, 30, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(netrattler_strict_delivery, "datetime", BeforeFixture)
    from netrattler_strict_delivery import send_regular
    hkey, akey = cards._norm(home_name), cards._norm(away_name)
    home, away = [_test_cache_asset(slug).replace("/spain/", f"/{country}/")
                  for slug in (hkey, "juve-stabia" if akey == "juvestabia" else akey)]
    calls = _configure_exact_fixture(monkeypatch, [
        _receipt_row(hkey, home_name, home), _receipt_row(akey, away_name, away),
    ], {home: _synthetic_image((50, 60, 240, 255)), away: _synthetic_image((240, 60, 50, 255))})
    deliveries, receipts = [], []
    monkeypatch.setattr(cards, "_send_photo", lambda token, chat, caption, png, log: deliveries.append((chat, png)) or 42)
    monkeypatch.setattr(cards, "save_card", lambda *args: receipts.append(args))
    row = _regular_fixture(f"{home_name} vs {away_name}", league)
    row.update(selection=selection, commence_time=kickoff, bookmaker_odds=1.8)
    assert send_regular(cards, "mock-token", "mock-chat", market, row, day) == 42
    calls[:] = [c for c in calls if not c[0].endswith("/match_results")]  # display-only form lookup
    assert len(deliveries) == len(receipts) == 1
    assert deliveries[0][0] == "mock-chat"
    keys = ",".join(f"v2:{key}" for key in sorted((hkey, akey)))
    assert calls[0][1] == {"select": "team_key,team,url", "team_key": f"in.({keys})", "limit": 2}
    assert [call[0] for call in calls[1:]] == [home, away]
    assert cards._TEAM_LEAGUE == {hkey: league, akey: league}


def test_strict_send_omits_wrong_or_opaque_cache_without_fake_art(monkeypatch):
    from netrattler_strict_delivery import send_regular
    calls = _configure_exact_fixture(monkeypatch, [
        _receipt_row("udleiria", "UD Leiria", _test_cache_asset("chaves")),
        _receipt_row("chaves", "Chaves", "https://media.api-sports.io/football/teams/100.png"),
    ], {})
    delivered, stored = [], []
    monkeypatch.setattr(cards, "_send_photo", lambda token, chat, caption, png, log:
                        delivered.append((chat, png)) or 57)
    monkeypatch.setattr(cards, "save_card", lambda chat, mid, entries, day, log:
                        stored.append((mid, entries[0][1])))
    row = _regular_fixture("UD Leiria vs Chaves", "Portugal - Liga 2")
    assert send_regular(cards, "mock-token", "mock-chat", "btts", row, "2099-12-07") == 57
    assert len(calls) == 1  # mismatched exact-cache crest was never fetched
    assert not cards._LOGO_CACHE
    assert len(delivered) == len(stored) == 1
    assert stored[0][0] == 57
    assert stored[0][1]["names_only_home_crest"] is True
    assert stored[0][1]["names_only_away_crest"] is True
    with Image.open(BytesIO(delivered[0][1])) as image:
        from netrattler_stadium_portrait import TIGHT_DIMENSIONS
        assert image.size == TIGHT_DIMENSIONS
        image.verify()


def test_catalogue_off_skips_media_not_verified_tips(monkeypatch):
    from netrattler_strict_delivery import send_regular
    home, away = _test_cache_asset("burgos"), _test_cache_asset("cadiz")
    calls = _configure_exact_fixture(monkeypatch, [
        _receipt_row("burgos", "Burgos", home), _receipt_row("cadiz", "Cadiz", away),
    ], {})
    monkeypatch.setenv("ENABLE_FOOTBALL_LOGOS_CC", "false")
    sent, stored = [], []
    monkeypatch.setattr(cards, "_send_photo", lambda token, chat, caption, png, log:
                        sent.append(png) or 58)
    monkeypatch.setattr(cards, "save_card", lambda chat, mid, entries, day, log:
                        stored.append(entries[0][1]))
    row = _regular_fixture("Burgos vs Cadiz", "Spain - LaLiga 2")
    assert send_regular(cards, "mock-token", "mock-chat", "btts", row, "2099-12-07") == 58
    assert len(calls) == 1
    assert len(sent) == len(stored) == 1
    assert stored[0]["names_only_home_crest"] is True
    assert stored[0]["names_only_away_crest"] is True


def test_catalogue_checks_every_known_candidate_instead_of_first_opponent(monkeypatch):
    monkeypatch.setenv("ENABLE_FOOTBALL_LOGOS_CC", "true")
    wrong = "https://assets.football-logos.cc/logos/portugal/700x700/chaves.abcd1234.png"
    right = "https://assets.football-logos.cc/logos/portugal/700x700/leiria.abcd1234.png"
    monkeypatch.setattr(cards, "_fl_country_slugs", lambda _: [])
    monkeypatch.setattr(cards, "_fl_get", lambda url: f'<img src="{wrong}"><img src="{right}">')
    assert cards._fl_logo("UD Leiria", "Portugal - Liga 2") == right


def test_exact_cache_retries_transient_error_then_marks_confirmed_read(monkeypatch):
    home = _test_cache_asset("burgos")
    _configure_exact_fixture(monkeypatch, [], {})
    responses = iter([
        cards.requests.Timeout("offline QA timeout"),
        SimpleNamespace(ok=False, status_code=403),
        SimpleNamespace(ok=True, json=lambda: {"not": "a row list"}),
        SimpleNamespace(ok=True, json=lambda: [_receipt_row("burgos", "Burgos", home)]),
    ])
    def get(*args, **kwargs):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response
    monkeypatch.setattr(cards.requests, "get", get)
    for _ in range(3):
        cards._prime_exact_crest_cache(("Burgos", "Cádiz"))
        assert not cards._EXACT_CREST_CACHE_CHECKED
        assert not cards._LOGO_CACHE
    cards._prime_exact_crest_cache(("Burgos", "Cádiz"))
    assert cards._EXACT_CREST_CACHE_CHECKED == {"burgos", "cadiz"}
    assert cards._LOGO_CACHE == {"burgos": home}
    # Repeated cards with the same clubs do not reread successful cache results.
    cards._prime_exact_crest_cache(("Burgos", "Cádiz"))


def _logo_soon_fixture(size=320):
    """Synthetic, narrow provider-placeholder likeness. Never sent."""
    from PIL import ImageFont
    im = Image.new("RGBA", (320, 320))
    d = ImageDraw.Draw(im)
    d.ellipse((1, 1, 318, 318), fill=(188,188,191,255))
    d.ellipse((9, 9, 310, 310), fill=(250,250,250,255))
    font = ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", 51)
    for label, y in (("OFFICIAL", .289), ("LOGO", .50), ("SOON", .717)):
        d.text((160, round(320*y)), label, font=font, fill=(188,188,188,255), anchor="mm")
    return im.resize((size,size), Image.Resampling.LANCZOS)


def _monochrome_fixture():
    im = Image.new("RGBA", (150,150))
    d = ImageDraw.Draw(im)
    d.ellipse((2,2,147,147), fill="#aaaaaa", outline="#f3f3f3", width=5)
    d.polygon([(75,20),(121,46),(108,105),(75,130),(42,105),(29,46)], fill="#323232")
    d.ellipse((55,50,95,90), fill="#dddddd")
    return im


def _image_bytes(image):
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


@pytest.mark.parametrize("size",[54,80,150,320,640])
def test_detects_narrow_circle_placeholder_across_scales(size):
    from netrattler_crest_identity import looks_like_crest_placeholder
    sample = _logo_soon_fixture(size)
    padded = Image.new("RGBA",(size+40,size+60))
    padded.alpha_composite(sample,(20,30))
    assert looks_like_crest_placeholder(padded)
    assert not looks_like_crest_placeholder(_monochrome_fixture())
    assert not looks_like_crest_placeholder(Image.new("RGBA",(150,150),"white"))


def test_provider_placeholder_falls_through_and_preserves_real_monochrome(monkeypatch):
    setup(monkeypatch)
    fake = _image_bytes(_logo_soon_fixture())
    good = _image_bytes(_monochrome_fixture())
    calls = []
    cards._LOGO_CACHE["qaclub"] = "https://qa.invalid/logo-soon"
    monkeypatch.setattr(cards,"_espn_logo",lambda *_:"https://qa.invalid/real")
    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(ok=True, content=fake if url.endswith("logo-soon") else good)
    monkeypatch.setattr(cards.requests,"get",get)
    assert cards._badge_bytes("QA Club") == good
    assert calls == ["https://qa.invalid/logo-soon","https://qa.invalid/real"]
    assert cards._LOGO_CACHE["qaclub"] == "https://qa.invalid/real"
    assert cards._BADGE_CACHE["qaclub"] == good


def test_old_cached_placeholder_bytes_evicted_and_retried(monkeypatch):
    setup(monkeypatch)
    cards._BADGE_CACHE["qaclub"] = _image_bytes(_logo_soon_fixture())
    good = _image_bytes(_monochrome_fixture())
    monkeypatch.setattr(cards,"_espn_logo",lambda *_:"https://qa.invalid/real")
    monkeypatch.setattr(cards.requests,"get",lambda *_a,**_k:SimpleNamespace(ok=True,content=good))
    assert cards._badge_bytes("QA Club") == good
    assert cards._BADGE_CACHE["qaclub"] == good


def test_direct_corner_send_rejects_placeholder_before_reservation(monkeypatch):
    import netrattler_candidate_production as prod
    from test_netrattler_five_owner_dynamic_qa import NOW, one
    row = one()
    row.update(market="CORNERS OVER 9.5", selection="OVER 9.5",
               bookmaker="Pinnacle", ticket_id="qa-crest-placeholder",
               home_crest=_logo_soon_fixture(),
               away_crest=_monochrome_fixture())
    def no_action(*_a, **_k):
        pytest.fail("must not reserve, upload or confirm a placeholder")
    fake = SimpleNamespace(_send_photo=no_action)
    with pytest.raises(ValueError, match="Provider placeholder"):
        prod.send(fake, "not-a-token", "offline-chat", "corner", row,
                  reserve=no_action, confirm=no_action, now=NOW)
