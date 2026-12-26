"""Conservative club identity for presentation assets; no fuzzy city-name matches."""
import re
import unicodedata

ALIASES = {
    'psg':'paris saint germain', 'bayern':'bayern munich', 'bayern munchen':'bayern munich',
    'rennes':'stade rennais', 'swansea':'swansea city', 'blackburn':'blackburn rovers',
    'derby':'derby county', 'inter':'inter milan', 'internazionale':'inter milan',
    'mechelen':'kv mechelen', 'sint truidense':'sint truidense vv', 'twente 65':'twente enschede',
    'atletico madrid':'atletico de madrid', 'athletic bilbao':'athletic club',
    # Verified exact aliases for club names in the pinned football-logos index.
    'atalanta':'atalanta bc', 'bayer leverkusen':'bayer 04 leverkusen',
    'lens':'rc lens', 'psv':'psv eindhoven',
    'hoffenheim':'tsg 1899 hoffenheim', 'tsg hoffenheim':'tsg 1899 hoffenheim',
    'lyon':'olympique lyon', 'nice':'ogc nice', 'sassuolo':'us sassuolo',
    'juventus':'juventus fc', 'frosinone':'frosinone calcio',
    'atletico mg':'atletico mineiro', 'atletico mineiro mg':'atletico mineiro',
    'deportivo la coruna':'deportivo a coruna',
    'rc deportivo la coruna':'deportivo a coruna',
    'rc deportivo a coruna':'deportivo a coruna',
    # Short feed names that blocked real cards (2026-12-07), same pinned index.
    'roma':'as roma', 'parma':'parma calcio 1913', 'bologna':'bologna 1909',
    'genoa':'genoa cfc', 'napoli':'ssc napoli', 'lazio':'ss lazio',
    'udinese':'udinese calcio', 'cagliari':'cagliari calcio',
    'fiorentina':'acf fiorentina', 'lecce':'us lecce', 'como':'como 1907',
    'monza':'ac monza', 'celta vigo':'celta de vigo', 'le havre':'le havre ac',
    '1 cologne':'1 koln',
    # Exact senior club names on the official Liga Portugal team profiles
    # /equipa/311/u.-leiria and /equipa/173/gd-chaves.
    'leiria':'uniao de leiria', 'ud leiria':'uniao de leiria', 'u leiria':'uniao de leiria',
    'gd chaves':'chaves', 'grupo desportivo de chaves':'chaves',
    'tanta sporting':'tanta', 'tanta sports':'tanta',
    'baladiyyat al mehalla':'baladiyyat el mahalla',
    'baladiyyat el mehalla':'baladiyyat el mahalla',
    'guarda sad':'guarda',
    'olympique d adiake':'ofc adiake', 'olympique dadiake':'ofc adiake',

}
# Official fixture listing: https://tantaclub.net/fixtures/
# Tanta uses its own site logo; the away crest is the exact asset advertised
# for Baladiyyat El Mahalla (team 18036) by Tanta's official fixture row.
_OFFICIAL_CRESTS = {
    "tanta": ("https://tantaclub.net/wp-content/uploads/2023/01/Tanta_logo.png",
              "b306a1f44e25b5d74c3dd4a94b6539572804f91b7347b64e56cb298ec63634cb"),
    "baladiyyat el mahalla": (
        "https://tantaclub.net/wp-content/uploads/api-football/logos/team_18036_0ebad038.png",
        "3ff25031ff109808cc1659e5b923e38f1209894b889cc4c80781f543359eac16"),
}


# Owner-supplied crest files (provided by the project owner, 2026-12-13).
# Exact club identity only; sha256 pins the committed bytes.
_OWNER_CRESTS = {
    "real oviedo": ("assets/club_crests/real_oviedo.png",
                    "970a5bea7180f2861d0d31e65c7d822dfeddbcf475de3b5342c8c6af9541ca14"),
    # "Guarda" is the exact production feed label for senior Guarda FC vs Beira-Mar.
    "guarda": ("assets/club_crests/guarda_fc.png",
               "a89248a1a3704bc1870d17fed137c858769d1cd5427ca27e506f52b5fb0e4cb5"),
    "ofc adiake": ("assets/club_crests/ofc_adiake.png",
                   "e6806e8d8115638c5042b2175ae5b642822ce4e9e10fec09a25c8d35c3be8af6"),
    "js el omrane": ("assets/club_crests/js_el_omrane.png",
                     "e13de31a9420a649debe99168ff38494967b41bb8431f3d5529e810fe0434e09"),
    "js omrane": ("assets/club_crests/js_el_omrane.png",
                     "e13de31a9420a649debe99168ff38494967b41bb8431f3d5529e810fe0434e09"),
    "ayutthaya united": ("assets/club_crests/ayutthaya_united.png",
                     "43ac0d56466cc555c9661b9cc6114b324f2cace2a96d568509101e1ad0449020"),
    "ayutthaya": ("assets/club_crests/ayutthaya_united.png",
                     "43ac0d56466cc555c9661b9cc6114b324f2cace2a96d568509101e1ad0449020"),
    "buriram united": ("assets/club_crests/buriram_united.png",
                     "c692bc5db32913713be2d715b76f8b7f5da2c69074ed236d26812147e7d64b45"),
    "buriram": ("assets/club_crests/buriram_united.png",
                     "c692bc5db32913713be2d715b76f8b7f5da2c69074ed236d26812147e7d64b45"),
    "inter kashi": ("assets/club_crests/inter_kashi.png",
                     "7e98cfe1195c757edf55f0d90ba82a8226d44bcaa7bbca464d02b6083a70090c"),
    "northeast united": ("assets/club_crests/northeast_united.png",
                     "396719f9fe7a03b45e174c5bb762921e2c19281c11fb28899ba4292901d23868"),
    "north east united": ("assets/club_crests/northeast_united.png",
                     "396719f9fe7a03b45e174c5bb762921e2c19281c11fb28899ba4292901d23868"),
    "africain": ("assets/club_crests/club_africain.png",
                     "feedba84f933aa481772596a342f0c7c6fa1d1eae8113287cd802c1ffb89a0c0"),
    "rfc seraing": ("assets/club_crests/rfc_seraing.png",
                     "e8a2e1e748bf6eb63bf52db7354ae68caee494e212cd95af25936eac726da1dd"),
    "seraing": ("assets/club_crests/rfc_seraing.png",
                     "e8a2e1e748bf6eb63bf52db7354ae68caee494e212cd95af25936eac726da1dd"),
    "beerschot": ("assets/club_crests/beerschot.png",
                     "30947743ac50d1aaf357fb7f76ff6550bfc3b5973f6055fd58e0350937540361"),
    "beerschot va": ("assets/club_crests/beerschot.png",
                     "30947743ac50d1aaf357fb7f76ff6550bfc3b5973f6055fd58e0350937540361"),
    "west ham united": ("assets/club_crests/west_ham_united.png",
                     "dedfa7411ae58e066e8d10794cd428980eb19c616ed84ed9eeb29ee0d2b9391d"),
    "west ham": ("assets/club_crests/west_ham_united.png",
                     "dedfa7411ae58e066e8d10794cd428980eb19c616ed84ed9eeb29ee0d2b9391d"),
    "bristol city": ("assets/club_crests/bristol_city.png",
                     "72619dd41f09e2ab0823de5137b872048cf9df3e3b1bcaff5b7a8b3e6872e9d5"),
}



# Club-provided external-communication original, distinct from owner uploads
# and from RUSG's reserved digital-only logo. See assets/club_crests/README.md.
_PRESS_CRESTS = {
    "union saint gilloise": {
        "path": "assets/club_crests/union_saint_gilloise_press.png",
        "sha256": "90b0249f40b316ffb6d8007c6a8d7d363da90b5ca3f754575024a81f7a0309cd",
        "api_football_team_id": "1393",
    }
}


def official_press_crest_identity(team):
    """Only these exact senior-club labels; never bare Union/USG or youth."""
    name = unicodedata.normalize("NFKC", str(team or "")).casefold()
    name = " ".join(re.findall(r"[a-z0-9]+", name))
    if name in ("union saint gilloise", "union st gilloise"):
        return "union saint gilloise"
    return ""


def official_press_crest_bytes(team, *, native_id=None, fixture_provider=None):
    """Pinned official press asset; optional native proof must match exactly.

    Name-only historical restorers still require the original saved pixel hash.
    Production single-candidate callers pass source fixture identity.
    """
    import os
    from hashlib import sha256
    record = _PRESS_CRESTS.get(official_press_crest_identity(team))
    if not record:
        return b""
    if native_id is not None or fixture_provider is not None:
        if (fixture_provider not in ("api-football", "apifootball")
                or type(native_id) not in (int, str)
                or str(native_id) != record["api_football_team_id"]):
            return b""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), record["path"]), "rb") as fh:
            data = fh.read()
    except OSError:
        return b""
    return data if sha256(data).hexdigest() == record["sha256"] else b""


def owner_supplied_crest_bytes(team):
    """Bytes of an owner-supplied crest for an exact club identity, else b""."""
    import os
    from hashlib import sha256
    path, expected = _OWNER_CRESTS.get(identity(team), ("", ""))
    if not path:
        return b""
    full = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    try:
        with open(full, "rb") as fh:
            data = fh.read()
    except OSError:
        return b""
    return data if sha256(data).hexdigest() == expected else b""


def exact_official_crest(team):
    return _OFFICIAL_CRESTS.get(identity(team), ("", ""))


STOP = {'fc','cf','afc','sc','fk','football','club','futbol','futebol','clube'}


def identity(name):
    text=unicodedata.normalize('NFKD',str(name or '')).encode('ascii','ignore').decode().lower()
    text=' '.join(re.findall(r'[a-z0-9]+',text))
    text=' '.join(t for t in text.split() if t not in STOP)
    return ALIASES.get(text,text)


def same_club(a,b):
    a,b=identity(a),identity(b)
    return bool(a and b and a==b)


def named_crest_url_matches_club(team, url):
    """True/False when a provider filename names the club; None when opaque.

    Reject known wrong-club CDN filenames without guessing opaque API asset IDs.
    """
    from urllib.parse import unquote, urlparse

    if not team or not url or not str(url).startswith("https://"):
        return None
    address = urlparse(url)
    path = unquote(address.path or "")
    basename = path.rsplit("/", 1)[-1]
    if address.hostname == "tantaclub.net":
        return exact_official_crest(team)[0] == url
    if address.hostname == "assets.football-logos.cc" and "/logos/" in path:
        candidate = basename.split(".")[0].replace("-", " ")
    elif address.hostname == "raw.githubusercontent.com" and "/logos/" in path:
        candidate = basename.rsplit(".", 1)[0]
    else:
        return None
    if not candidate:
        return None
    return same_club(team, candidate)


def looks_like_crest_placeholder(image):
    """Recognise light circular three-line 'official logo soon' placeholder.

    This narrow visual pattern is not a generic grayscale rejection or
    authentication of any other image.
    """
    from PIL import Image
    rgba = image.convert("RGBA")
    bbox = rgba.getchannel("A").point(lambda v: 255 if v >= 128 else 0).getbbox()
    if bbox is None:
        return False
    patch = rgba.crop(bbox)
    if min(patch.size) < 40 or not .90 <= patch.width / patch.height <= 1.10:
        return False
    patch = patch.resize((96, 96), Image.Resampling.LANCZOS)
    alpha = patch.getchannel("A")
    covered = sum(v >= 128 for v in alpha.getdata()) / (96 * 96)
    if not .70 <= covered <= .86 or any(alpha.getpixel((x,y)) >= 24 for x in (6,89) for y in (6,89)):
        return False
    pixels = patch.load()
    disk = [pixels[x,y] for y in range(96) for x in range(96) if (x-47.5)**2+(y-47.5)**2 <= 41**2]
    if any(p[3] < 220 for p in disk):
        return False
    neutral = lambda p: max(p[:3])-min(p[:3]) <= 12
    light = lambda p: min(p[:3]) >= 220
    ink = lambda p: neutral(p) and 140 <= sum(p[:3])/3 <= 219
    if (sum(neutral(p) for p in disk)/len(disk) < .98
            or sum(light(p) for p in disk)/len(disk) < .65
            or sum(max(p[:3]) < 115 for p in disk)/len(disk) > .005
            or sum(ink(p) for p in disk)/len(disk) < .04):
        return False
    bands = []
    for y in range(17,80):
        span = [x for x in range(14,82) if (x-47.5)**2+(y-47.5)**2 <= 41**2 and ink(pixels[x,y])]
        if len(span) < 7:
            continue
        if bands and y == bands[-1][-1][0]+1:
            bands[-1].append((y,span[-1]-span[0]+1))
        else:
            bands.append([(y,span[-1]-span[0]+1)])
    if len(bands) != 3:
        return False
    centers = [(b[0][0]+b[-1][0])/192 for b in bands]
    widths = [max(w for _,w in b) for b in bands]
    return (all(6 <= len(b) <= 17 for b in bands)
            and all(bands[i+1][0][0]-bands[i][-1][0] >= 5 for i in (0,1))
            and all(lo <= c <= hi for c,(lo,hi) in zip(centers,((.23,.35),(.44,.56),(.64,.78))))
            and min(widths) >= 24 and widths[0] >= 1.12*max(widths[1:]))
