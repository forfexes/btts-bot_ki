-- One-time repair for the derived player_game_log. No fixture or player creation.
-- Preview by replacing UPDATE through EOF with SELECT count(*) FROM eligible.
-- PostgreSQL: run in a transaction with SET LOCAL enable_nestloop = off
-- and a short statement timeout. Aggregated roster cardinalities can be
-- underestimated, causing a full roster scan for each final result.
WITH roster AS (
    SELECT f.*,
           count(*) OVER (PARTITION BY player_id, match_date) AS appearances
    FROM public.fplci_player_match f
    WHERE source = 'espn' AND match_date < CURRENT_DATE
),
fixtures AS (
    SELECT match_id, min(match_date) AS day, min(league) AS competition,
           min(CASE WHEN is_home THEN team ELSE opponent END) AS home,
           min(CASE WHEN is_home THEN opponent ELSE team END) AS away
    FROM roster
    GROUP BY match_id
    HAVING count(DISTINCT match_date) = 1 AND count(DISTINCT league) = 1
       AND count(DISTINCT is_home) = 2 AND count(is_home) = count(*)
       AND count(team) = count(*) AND count(opponent) = count(*)
       AND count(DISTINCT CASE WHEN is_home THEN team ELSE opponent END) = 1
       AND count(DISTINCT CASE WHEN is_home THEN opponent ELSE team END) = 1
),
finals AS (
    SELECT event_id, min(match_date) AS day, min(home_team) AS home, min(away_team) AS away
    FROM public.match_results
    WHERE source = 'espn'
    GROUP BY event_id
    HAVING count(*) = 1 AND min(status) = 'finished'
       AND min(home_score) >= 0 AND min(away_score) >= 0
),
eligible AS (
    SELECT f.match_date, f.player_name, cast(f.player_id AS text) AS pid,
           f.team, f.league, f.minutes, x.home, x.away, g.player_key, g.event_id
    FROM roster f
    JOIN fixtures x ON x.match_id = f.match_id AND x.day = f.match_date AND x.competition = f.league
    JOIN finals r ON f.match_id = 'espn-' || r.event_id AND x.day = r.day
                 AND x.home = r.home AND x.away = r.away
    JOIN public.player_game_log g ON g.player_id = cast(f.player_id AS text)
         AND g.match_date = f.match_date AND g.team = f.team AND g.league = f.league
         AND g.player_name = f.player_name AND g.source = 'espn'
    WHERE f.appearances = 1 AND f.player_id > 0 AND f.minutes BETWEEN 1 AND 120
      AND trim(f.player_name) <> '' AND trim(f.league) <> ''
      AND trim(x.home) <> '' AND trim(x.away) <> '' AND lower(x.home) <> lower(x.away)
      AND g.minutes IS NULL AND g.home_team IS NULL AND g.away_team IS NULL
      AND g.event_id = cast(g.match_date AS text) || ':' || g.player_key AND trim(g.player_key) <> ''
      AND g.shots IS NOT DISTINCT FROM f.shots AND g.sot IS NOT DISTINCT FROM f.shots_on
      AND g.goals IS NOT DISTINCT FROM f.goals AND g.assists IS NOT DISTINCT FROM f.assists
      AND g.fouls_won IS NOT DISTINCT FROM f.fouls_drawn
      AND g.fouls_committed IS NOT DISTINCT FROM f.fouls_committed
      AND g.tackles IS NOT DISTINCT FROM f.tackles AND g.saves IS NOT DISTINCT FROM f.saves
      AND g.yellow_cards IS NOT DISTINCT FROM f.yellow AND g.red_cards IS NOT DISTINCT FROM f.red
)
UPDATE public.player_game_log AS target
SET minutes = e.minutes, home_team = e.home, away_team = e.away
FROM eligible e
WHERE target.event_id = e.event_id AND target.player_key = e.player_key
  AND target.source = 'espn' AND target.player_id = e.pid AND target.match_date = e.match_date
  AND target.player_name = e.player_name AND target.league = e.league AND target.team = e.team
  AND target.minutes IS NULL AND target.home_team IS NULL AND target.away_team IS NULL;
