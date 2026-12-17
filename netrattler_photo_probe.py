"""Nur lesend: je Spieler melden, ob die Bot-Quellen ein freigestelltes Foto liefern."""
import io

from PIL import Image

import netrattler_stats_match_cards as cards

for name, team in (("Gue-sung Cho", "FC Midtjylland"), ("Mahmoud Trezeguet", "Al-Ittihad FC"),
                   ("Steven Bergwijn", "Al-Ittihad FC"), ("Youssef En Nesyri", "Al-Ittihad FC"),
                   ("Clement Bischoff", "Excelsior")):
    data = cards._player_photo(name, team)
    if not data:
        print(name, "-> kein Bild")
        continue
    with Image.open(io.BytesIO(data)) as im:
        print(name, "->", "freigestellt" if cards._is_cutout(im) else "mit Hintergrund", im.format, im.size)
