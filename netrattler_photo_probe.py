"""Nur lesend: je Spieler melden, ob die Bot-Quellen ein freigestelltes Foto liefern."""
import io

from PIL import Image

import netrattler_stats_match_cards as cards

for name, team in (("Gue-sung Cho", "FC Midtjylland"), ("Mahmoud Trezeguet", "Al-Ittihad FC"),
                   ("Steven Bergwijn", "Al-Ittihad FC"), ("Youssef En Nesyri", "Al-Ittihad FC"),
                   ("Clement Bischoff", "Excelsior"),
                   ("Youssef En-Nesyri", "Al-Ittihad FC"), ("Leandro Antunes", "Al Riyadh")):
    data = cards._player_photo(name, team)
    if not data:
        print(name, "-> kein Bild")
        continue
    with Image.open(io.BytesIO(data)) as im:
        print(name, "->", "freigestellt" if cards._is_cutout(im) else "mit Hintergrund", im.format, im.size)

# Kader-Zuordnung je Spieler: nur Trefferlage melden.
import netrattler_apif_corner_quotes as apif
import netrattler_scorer_squad as squad
from netrattler_crest_identity import same_club

for name, team in (("Gue-sung Cho", "FC Midtjylland"), ("Mahmoud Trezeguet", "Al-Ittihad FC"),
                   ("Steven Bergwijn", "Al-Ittihad FC"), ("Youssef En Nesyri", "Al-Ittihad FC")):
    ids = {(t["id"], t["name"]) for fx in apif._fixtures("2026-12-17")
           for t in (fx.get("teams") or {}).values() if same_club(team, t.get("name"))}
    print(name, "-> Vereine", sorted(ids))
    for tid, club_name in ids:
        row = {"home": club_name, "home_id": str(tid), "away": "-", "away_id": ""}
        print(name, "-> Kader", squad.squad_identity(name, team, row) or "kein Treffer",
              [p.get("name") for p in squad._SQUADS.get(str(tid), [])
               if any(w in str(p.get("name")).lower() for w in name.lower().split()[-1:])])
    print(name, "-> Fotoherkunft", cards.player_photo_source(name, team)[:80] or "leer")
