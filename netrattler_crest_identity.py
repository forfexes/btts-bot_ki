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
    # The PSL match centre names this exact crest for Cape Town City–Highbury.
    "highbury gqeberha": (
        "https://imageorigin.supersport.com/psl/clublogos/Highbury.png",
        "8fca3c3d4c1e449148ea665ce073fd25fd5f470cd632017e652844cd82e520c7"),
    "free agents pretoria": (
        "https://www.freeagentsfc.co.za/images/968/14140932/logo2.png",
        "16aa28b2fb8102b483a19f5020e577e292932dce398a9f4d551f4e194310313f"),
    "soweto super united": (
        "https://sowetosuperunitedfc.com/favicon/android-chrome-512x512.png",
        "b01984918e16141726a2f8d827a62baf12bc0eefb709dad542b1676ecf5f964f"),
}


PINNED_CREST_HOSTS = frozenset(("tantaclub.net", "www.freeagentsfc.co.za", "sowetosuperunitedfc.com",
                                "imageorigin.supersport.com"))


# Official club pages: https://www.freeagentsfc.co.za/ and https://sowetosuperunitedfc.com/.
# The short feed label "Free Agents" alone is not a safe club identity.
def fixture_crest_lookup(team, opponent, league):
    if (identity(team) == "free agents"
            and identity(opponent) == "soweto super united"
            and identity(league) == "south africa 2nd division"):
        return "Free Agents FC Pretoria"
    # https://psl.co.za/club/Highbury?league=national-first-division
    if (identity(team) == "highbury"
            and identity(opponent) == "cape town city"
            and identity(league) == "south africa 1st division"):
        return "Highbury FC Gqeberha"
    return team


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
    if address.hostname in PINNED_CREST_HOSTS:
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
