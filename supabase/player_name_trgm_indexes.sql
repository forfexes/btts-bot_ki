-- Additiv (2026-12-17, bereits in Produktion angelegt): Trigram-Indizes fuer die
-- haeufigen ilike-Namenssuchen (vorher Seq-Scan ~1.2 s, danach ~35 ms).
create extension if not exists pg_trgm with schema extensions;
create index concurrently if not exists pgl_player_name_trgm_idx
  on public.player_game_log using gin (player_name extensions.gin_trgm_ops);
create index concurrently if not exists fplci_pm_player_name_trgm_idx
  on public.fplci_player_match using gin (player_name extensions.gin_trgm_ops);
