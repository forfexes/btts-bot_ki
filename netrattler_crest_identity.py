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
