"""Private, report-only native fixture evidence audit (no runtime integration).

Call explicitly with an existing authorized PostgreSQL DB-API connection.
No connection discovery, commit, rollback, DDL, logging, files or export.
Use a read-only account and caller-managed statement timeout/transaction.
The result measures only eligible historical both-NULL home/away gaps;
it does not restore data, prove complete L15 or authorize redistribution.
"""
from datetime import date
import json

SOURCE_NAMES = ("apif", "fpl+espn")
MAX_SAMPLE_PER_SOURCE = 10
AUDITED_BEFORE = date(2026, 12, 10)

SQL = """
WITH gap AS MATERIALIZED (
    SELECT player_key,event_id,source,player_id,team,match_date,minutes,
           shots,sot,fouls_committed,fouls_won,tackles,yellow_cards,red_cards,goals,assists,saves
    FROM public.player_game_log
    WHERE source IN ('apif','fpl+espn') AND minutes>0
      AND home_team IS NULL AND away_team IS NULL
      AND match_date < %s AND player_id ~ '^[1-9][0-9]{0,12}$'
      AND player_key IS NOT NULL AND event_id IS NOT NULL
), native AS MATERIALIZED (
    SELECT g.*, a.match_id, a.team AS native_team, a.opponent AS native_opponent,
           a.is_home AS native_is_home, a.minutes AS native_minutes,
           (a.shots IS NOT DISTINCT FROM g.shots
            AND a.shots_on IS NOT DISTINCT FROM g.sot
            AND a.fouls_committed IS NOT DISTINCT FROM g.fouls_committed
            AND a.fouls_drawn IS NOT DISTINCT FROM g.fouls_won
            AND a.tackles IS NOT DISTINCT FROM g.tackles
            AND a.yellow IS NOT DISTINCT FROM g.yellow_cards
            AND a.red IS NOT DISTINCT FROM g.red_cards
            AND a.goals IS NOT DISTINCT FROM g.goals
            AND a.assists IS NOT DISTINCT FROM g.assists
            AND a.saves IS NOT DISTINCT FROM g.saves) AS stats_exact,
           count(*) OVER (PARTITION BY g.player_key,g.event_id) AS native_n
    FROM gap g JOIN public.fplci_player_match a
      ON a.player_id::text=g.player_id AND a.match_date=g.match_date
    WHERE (g.source='apif' AND a.source='apif' AND a.match_id ~ '^apif:[1-9][0-9]+$')
       OR (g.source='fpl+espn' AND a.source='espn' AND a.match_id ~ '^espn-[1-9][0-9]+$')
), measured AS MATERIALIZED (
    SELECT * FROM native
    WHERE native_n=1 AND native_team=team AND native_minutes=minutes AND stats_exact
      AND (shots IS NOT NULL OR sot IS NOT NULL OR fouls_committed IS NOT NULL
        OR fouls_won IS NOT NULL OR tackles IS NOT NULL OR goals IS NOT NULL
        OR assists IS NOT NULL OR saves IS NOT NULL)
), fixture AS MATERIALIZED (
    SELECT m.*,r.id AS result_id,r.home_team,r.away_team,r.status,
           r.event_id AS native_fixture_id
    FROM measured m JOIN public.match_results r
      ON r.source=CASE WHEN m.source='apif' THEN 'apifootball' ELSE 'espn' END
     AND r.event_id=substring(m.match_id from 6) AND r.match_date=m.match_date
    WHERE lower(r.status) IN ('ft','finished','aet','pen')
      AND r.home_score IS NOT NULL AND r.away_score IS NOT NULL
      AND r.home_team IS NOT NULL AND r.away_team IS NOT NULL
      AND r.home_team<>'' AND r.away_team<>''
      AND ((m.team=r.home_team)<>(m.team=r.away_team))
      AND NOT EXISTS (
          SELECT 1 FROM public.match_results competing
          WHERE competing.id<>r.id AND competing.source=r.source
            AND competing.match_date=r.match_date
            AND (competing.event_id=r.event_id OR
                (competing.home_team=r.home_team AND competing.away_team=r.away_team))
      )
), verified AS MATERIALIZED (
    SELECT * FROM fixture
    WHERE native_opponent=CASE WHEN team=home_team THEN away_team ELSE home_team END
      AND (native_is_home=(team=home_team)
           OR (source='apif' AND native_is_home IS NULL))
), summary AS (
    SELECT source,count(*) AS verified_rows,
           count(DISTINCT (player_key,event_id)) AS distinct_keys,
           count(DISTINCT native_fixture_id) AS native_fixtures,
           count(DISTINCT result_id) AS result_rows
    FROM verified GROUP BY source
)
SELECT sources.source,
       (SELECT count(*) FROM gap WHERE gap.source=sources.source) AS eligible_gap_rows,
       coalesce(summary.verified_rows,0),coalesce(summary.distinct_keys,0),
       coalesce(summary.native_fixtures,0),coalesce(summary.result_rows,0),
       coalesce((SELECT jsonb_agg(to_jsonb(sample) ORDER BY sample.match_date,sample.player_key,sample.event_id)
           FROM (SELECT player_key,event_id,native_fixture_id,result_id,match_date,
                        home_team,away_team
                 FROM verified WHERE verified.source=sources.source
                 ORDER BY match_date,player_key,event_id LIMIT %s) sample),'[]'::jsonb)
FROM (VALUES ('apif'),('fpl+espn')) sources(source)
LEFT JOIN summary ON summary.source=sources.source ORDER BY sources.source
"""


def audit_native_home_away(connection, *, before=AUDITED_BEFORE, sample_per_source=0):
    """One fixed parameterized SELECT. Defaults return aggregates only.

    Explicit sample request is capped at ten rows/source and returned only
    to the private caller. This helper deliberately exposes no bulk mode.
    Exceptions propagate; this function never retries or manages transactions.
    """
    if type(before) is not date or before > AUDITED_BEFORE:
        raise ValueError("before must be a date no later than the audited cutoff")
    if type(sample_per_source) is not int or not 0 <= sample_per_source <= MAX_SAMPLE_PER_SOURCE:
        raise ValueError("sample_per_source must be 0..10")
    cursor = connection.cursor()
    try:
        cursor.execute(SQL, (before, sample_per_source))
        rows = cursor.fetchall()
    finally:
        cursor.close()
    result = {}
    for source,gap,verified,keys,fixtures,results,sample in rows:
        if source not in SOURCE_NAMES or source in result:
            raise ValueError("unexpected or duplicate source")
        if not 0 <= verified <= gap or verified != keys or fixtures != results or not 0 <= fixtures <= verified:
            raise ValueError("ambiguous native fixture audit")
        if isinstance(sample, str):
            sample = json.loads(sample)
        if not isinstance(sample, list) or len(sample) > sample_per_source:
            raise ValueError("invalid sample bound")
        result[source] = {"eligible_gap_rows": gap, "verified_rows": verified,
                          "distinct_keys": keys, "native_fixtures": fixtures,
                          "result_rows": results, "sample": sample}
    if set(result) != set(SOURCE_NAMES):
        raise ValueError("incomplete audit")
    return result
