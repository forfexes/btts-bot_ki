-- NICHT AUSGEFUEHRT - wartet auf Freigabe (Loeschung + VACUUM FULL auf MAIN sugycqnjncgfheueqaee).
-- Stand 2026-12-05: public.db_size_mb() = 440 MB -> netrattler_bulk_capacity_guard blockiert seit
-- ca. 03:00 UTC alle Inserts in odds_history, x1_player_snapshots, player_game_log, fplci_player_match,
-- apif_player_match, player_match_stats, netrattler_match_history, netrattler_data_lake_raw,
-- netrattler_api_corner_history (ESPN-Import + Spielerhistorie-Sync schrieben 0/9716 Zeilen).
--
-- Ursache des Wachstums: Kambi-Markenfeeds (bis 10 Marken) mit identischem Preis wurden je Marke
-- gespeichert (2026-12-04: 24.166 Kambi-Zeilen, davon 18.151 reine Duplikate).
-- Code-Fix ist live (Commit 63aedb3, netrattler_odds_harvester._collapse_kambi_brands).
--
-- Schritt 1 (kein Informationsverlust): identische Kambi-Preise je (Spiel, Markt, Auswahl, Tag, Linie)
-- auf eine Zeile reduzieren - es bleibt die alphabetisch erste Marke (wie im neuen Code).
-- Betroffen: 31.690 von 86.348 Zeilen (37 %), Schaetzung ~15 MB.
begin;
with ranked as (
  select ctid, row_number() over (
           partition by match_id, market, selection, captured_date, raw->>'line', round(odds::numeric, 3)
           order by bookmaker) rn
  from public.odds_history
  where source = 'kambi'
)
delete from public.odds_history o using ranked r where o.ctid = r.ctid and r.rn > 1;
commit;

-- Schritt 2: pg_database_size sinkt nur, wenn die Datei wirklich verkleinert wird.
-- Kurze exklusive Sperre (~41 MB Tabelle, wenige Sekunden). Waehrend der Sperre schlagen Harvester-Inserts fehl.
vacuum full public.odds_history;

-- Kontrolle:
-- select public.db_size_mb();   -- Ziel < 430 MB, damit die Bulk-Sammlung wieder laeuft
