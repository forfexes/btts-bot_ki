"""Extra offline gate: PropLine shadow receipts vs direct official ESPN summary.
No data fetching, no production pool or publish mutation. Requires direct fetched
summary with provenance checked by caller. Native IDs only; no name guessing.
"""
from collections import defaultdict
from datetime import datetime
from propline_shadow import normalize_event, timestamp, token, DIGIT_ID, NATIVE_TEAM, NATIVE_PLAYER

def _verify_official_espn_shadow(rows, summary, *, now: datetime):
    if not isinstance(summary,dict) or not isinstance(rows,list) or not isinstance(now,datetime) or now.utcoffset() is None:return []
    h=summary.get('header'); rosters=summary.get('rosters')
    if not isinstance(h,dict) or not isinstance(rosters,list) or len(rosters)!=2:return []
    eid=token(h.get('id'),DIGIT_ID); comps=h.get('competitions')
    if not eid or not isinstance(comps,list) or len(comps)!=1:return []
    c=comps[0]
    if not isinstance(c,dict) or token(c.get('id'),DIGIT_ID)!=eid:return []
    start=timestamp(c.get('date'))
    st=(c.get('status') or {}).get('type') or {}
    if not start or not now<start or st.get('state')!='pre' or st.get('completed') is not False:return []
    sides={}; compsides=c.get('competitors')
    if not isinstance(compsides,list) or len(compsides)!=2:return []
    for v in compsides:
        if not isinstance(v,dict):return []
        side=v.get('homeAway'); t=v.get('team') or {}; tid=token(t.get('id'),DIGIT_ID)
        if side not in ('home','away') or side in sides or not tid:return []
        sides[side]='espn.soccer:'+tid
    if sides['home']==sides['away']:return []
    mapping=defaultdict(list); checked_sides=set()
    for r in rosters:
        if not isinstance(r,dict):return []
        side=r.get('homeAway'); team=r.get('team') or {}; tid=token(team.get('id'),DIGIT_ID)
        if side not in sides or side in checked_sides or not tid or sides[side]!='espn.soccer:'+tid:return []
        checked_sides.add(side)
        players=r.get('roster')
        if not isinstance(players,list) or not players:return []
        for p in players:
            if not isinstance(p,dict):return []
            athlete=p.get('athlete') or {}; pid=token(athlete.get('id'),DIGIT_ID)
            if not pid: continue
            mapping['espn:'+pid].append(sides[side])
    kept=[]
    for r in rows:
        if not isinstance(r,dict) or r.get('shadow_only') is not True or r.get('fixture_provider')!='propline':continue
        if r.get('official_fixture_id')!='espn.soccer:'+eid or timestamp(r.get('kickoff'))!=start:continue
        if r.get('home_id')!=sides['home'] or r.get('away_id')!=sides['away']:continue
        pid=token(r.get('player_id'),NATIVE_PLAYER); team=token(r.get('player_team_id'),NATIVE_TEAM)
        if not pid or not team or mapping.get(pid)!=[team]:continue
        # Receipt remains unchanged; separately mark only independent fixture/roster corroboration.
        kept.append(dict(r, independent_espn_fixture_roster_verified=True))
    return kept


def verify_official_espn_shadow(rows, summary, *, now: datetime):
    # External malformed payloads are unconfirmed, never partially promoted.
    try:
        return _verify_official_espn_shadow(rows, summary, now=now)
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError):
        return []


def normalize_event_with_official_espn(event, lineup, official_summary, *, now: datetime, allowed_books, max_age_minutes=15):
    """New strict SHADOW-only entry point: independent ESPN envelope mandatory."""
    if not isinstance(official_summary, dict):
        return []
    try:
        candidates = normalize_event(event, lineup, now=now, allowed_books=allowed_books, max_age_minutes=max_age_minutes)
        return verify_official_espn_shadow(candidates, official_summary, now=now)
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError):
        return []
