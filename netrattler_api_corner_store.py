"""Read compact API-Football corner history into the existing measured-history path."""
from datetime import date, timedelta
import os
import requests



def _measured_inline_profile(fixtures, team_id, league_id, season, *, today=None):
    """Fallback accepts only paired full-time measurements from the exact fixture."""
    cutoff = today or date.today()
    games = {}
    conflicts = set()
    for row in fixtures:
        if not isinstance(row, dict):
            continue
        match, league, teams = row.get('fixture'), row.get('league'), row.get('teams')
        if not all(isinstance(x, dict) for x in (match, league, teams)):
            continue
        home, away = teams.get('home'), teams.get('away')
        status = match.get('status')
        if not all(isinstance(x, dict) for x in (home, away, status)):
            continue
        fid, hid, aid = match.get('id'), home.get('id'), away.get('id')
        if (not all(type(x) is int and x > 0 for x in (fid, hid, aid))
            or hid == aid or team_id not in (hid, aid)
            or league.get('id') != league_id or league.get('season') != season
            or status.get('short') != 'FT'):
            continue
        try:
            day = date.fromisoformat(str(match.get('date'))[:10])
        except ValueError:
            continue
        if day >= cutoff:
            continue
        pairs = {}
        stats = row.get('statistics')
        if not isinstance(stats, list):
            continue
        for entry in stats:
            if not isinstance(entry, dict):
                continue
            sid = entry.get('team')
            values = entry.get('statistics')
            if not isinstance(sid, dict) or not isinstance(values, list):
                continue
            sid = sid.get('id')
            if type(sid) is not int or sid not in (hid, aid):
                continue
            observed = [v.get('value') for v in values
                        if isinstance(v, dict) and v.get('type') == 'Corner Kicks']
            if len(observed) == 1 and type(observed[0]) is int and 0 <= observed[0] <= 30:
                pairs.setdefault(sid, []).append(observed[0])
        if len(pairs.get(hid, ())) != 1 or len(pairs.get(aid, ())) != 1:
            continue
        opponent = aid if team_id == hid else hid
        proof = (day, pairs[team_id][0], pairs[opponent][0])
        if fid in games and games[fid] != proof:
            conflicts.add(fid)
        games[fid] = proof
    values = sorted((v for fid, v in games.items() if fid not in conflicts), reverse=True)[:10]
    if len(values) < 5:
        return None
    return {'avg_corners_for': round(sum(v[1] for v in values) / len(values), 1),
            'avg_corners_against': round(sum(v[2] for v in values) / len(values), 1),
            'games': len(values), 'source': 'api-football'}


def _install_measured_inline_fallback(bot):
    request = getattr(bot, '_af_request', None)
    if not callable(request) or not callable(getattr(bot, 'get_team_corner_stats', None)):
        return
    cache = {}

    def load(team_id, league_id, season):
        key = (team_id, league_id, season, date.today())
        if key not in cache:
            stats = request('/fixtures', {'team': team_id, 'league': league_id,
                                          'season': season, 'last': 10})
            cache[key] = _measured_inline_profile(stats or [], team_id, league_id, season)
        return cache[key]

    bot.get_team_corner_stats = load


def install(bot):
    original = getattr(bot, '_fd_co_uk_load_csv', None)
    if not callable(original) or getattr(getattr(bot, '_ntr_corner_history', None), '_api_corner_store', False):
        return
    _install_measured_inline_fallback(bot)
    cache = {}

    def load(league):
        base = list(original(league) or [])
        lid = getattr(bot, 'API_FOOTBALL_LEAGUES', {}).get(league)
        if not lid:
            return base
        if lid not in cache:
            cache[lid] = []
            sb = os.getenv('SUPABASE_URL', '').rstrip('/')
            key = os.getenv('SUPABASE_SERVICE_ROLE_KEY') or os.getenv('SUPABASE_KEY', '')
            if sb and key:
                try:
                    rows = []
                    cutoff = (date.today() - timedelta(days=540)).isoformat()
                    # PostgREST can cap each response independently of limit.
                    # Use a stable unique tie-breaker and advance by returned rows.
                    while len(rows) < 3000:
                        r = requests.get(sb + '/rest/v1/netrattler_api_corner_history',
                            headers={'apikey':key, 'Authorization':'Bearer ' + key},
                            params={'league_id':'eq.' + str(lid),
                                    'order':'match_date.desc,fixture_id.desc',
                                    'limit':str(min(1000, 3000 - len(rows))),
                                    'offset':str(len(rows)),
                                    'match_date':'gte.' + cutoff}, timeout=12)
                        r.raise_for_status()
                        page = r.json()
                        if not isinstance(page, list):
                            raise ValueError('invalid corner history response')
                        if not page:
                            break
                        rows.extend(page[:3000 - len(rows)])
                    cache[lid] = [dict(Date=x['match_date'], HomeTeam=x['home_team'], AwayTeam=x['away_team'],
                        HC=x['home_corners'], AC=x['away_corners'], FTHG=x['home_goals'], FTAG=x['away_goals'],
                        _source='api-football') for x in rows]
                except (requests.RequestException, ValueError, TypeError, KeyError):
                    bot.log('API corner history unavailable; using existing measured history', 'WARN')
        # Prefer the existing CSV when both sources contain the same match.
        return cache[lid] + base

    load._api_corner_store = True
    bot._ntr_corner_history = load
