"""Result edits run in a fresh process: crests must still resolve (2026-12-07)."""
from netrattler_crest_identity import same_club
import netrattler_stats_match_cards as cards


def test_serie_a_short_names_resolve_to_pinned_index():
    for short, asset in [("Roma", "AS%20Roma.png"), ("Parma", "Parma%20Calcio%201913.png"),
                         ("Bologna", "Bologna%20FC%201909.png"), ("Genoa", "Genoa%20CFC.png"),
                         ("Celta Vigo", "Celta%20de%20Vigo.png"), ("Le Havre", "Le%20Havre%20AC.png")]:
        assert cards._crest_from_index(short).endswith("/" + asset), short
    for distinct in ["Roma U19", "Parma Women", "Genoa II"]:
        assert not same_club(distinct, distinct.split()[0])


def test_unrenderable_card_does_not_block_the_next_chat(monkeypatch):
    tip = {"match": "Roma vs Parma", "league": "Italy - Serie A", "tip": "YES"}
    stored = [{"card_id": str(i), "chat_id": str(i), "message_id": i, "match": "Roma vs Parma",
               "card_date": "2026-12-06", "entries": [["btts", tip]], "result": None}
              for i in (1, 2)]

    class Response:
        ok = True
        status_code = 200
        def json(self):
            return stored

    renders, edits, loaded = [], [], []
    def render(*a, **k):
        renders.append(1)
        if len(renders) == 1:
            raise ValueError("Real team crest missing")
        return b"png"
    monkeypatch.setenv("NETRATTLER_BLOCK_OVERPAINTED_MASTERS", "0")
    monkeypatch.setenv("SETTLEMENT_TG_ORIGINAL_EDIT_ONLY", "0")
    monkeypatch.setattr(cards, "_sb", lambda: ("https://x/rest/v1/netrattler_match_cards", {}))
    monkeypatch.setattr(cards, "_crest_cache_load", lambda: loaded.append(1))
    monkeypatch.setattr(cards, "_result_matches_card_entry", lambda *a: True)
    monkeypatch.setattr(cards, "render_card", render)
    monkeypatch.setattr(cards, "_edit_photo", lambda *a, **k: edits.append(a[1]) or True)
    monkeypatch.setattr(cards.requests, "get", lambda *a, **k: Response())
    monkeypatch.setattr(cards.requests, "post", lambda *a, **k: Response())
    monkeypatch.setattr(cards.requests, "patch", lambda *a, **k: Response())
    monkeypatch.setattr(cards.time, "sleep", lambda s: None)
    monkeypatch.setattr(cards, "_TEAM_LEAGUE", {})
    done = cards.update_cards_with_results(
        "token", [{"match": "Roma vs Parma", "status": "win", "tip_date": "2026-12-06"}],
        log=lambda *_: None)
    assert loaded and done == 1 and edits == ["2"]
    assert cards._TEAM_LEAGUE[cards._norm("Parma")] == "Italy - Serie A"
