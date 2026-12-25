-- STAGED ONLY. V1 public.fplci_player_match. Do not run before migration and storage approval.
-- Nullable additions: legacy rows stay NULL, no backfill, default, index or table scan.
BEGIN;
ALTER TABLE public.fplci_player_match
  ADD COLUMN IF NOT EXISTS apif_team_id bigint,
  ADD COLUMN IF NOT EXISTS apif_opponent_team_id bigint,
  ADD COLUMN IF NOT EXISTS apif_league_id bigint,
  ADD COLUMN IF NOT EXISTS apif_kickoff_utc timestamptz,
  ADD COLUMN IF NOT EXISTS apif_observation_sha256 text;
DO $migration$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
     WHERE conrelid='public.fplci_player_match'::regclass AND conname='fplci_apif_compact_observation_ck') THEN
    ALTER TABLE public.fplci_player_match ADD CONSTRAINT fplci_apif_compact_observation_ck CHECK (
      num_nonnulls(apif_team_id,apif_opponent_team_id,apif_league_id,apif_kickoff_utc,apif_observation_sha256)=0
      OR (
        num_nonnulls(apif_team_id,apif_opponent_team_id,apif_league_id,apif_kickoff_utc,apif_observation_sha256)=5
        AND source IS NOT DISTINCT FROM 'apif' AND match_id ~ '^apif:[1-9][0-9]*$'
        AND player_id>0 AND minutes IS NOT NULL AND minutes>0 AND is_home IS NOT NULL
        AND fetched_at IS NOT NULL AND fetched_at>apif_kickoff_utc
        AND apif_team_id>0 AND apif_opponent_team_id>0 AND apif_team_id<>apif_opponent_team_id
        AND apif_league_id>0 AND apif_observation_sha256 ~ '^[0-9a-f]{64}$'
      )
    ) NOT VALID;
  END IF;
END;
$migration$;
COMMIT;
