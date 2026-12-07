"""All-legs-DNP builder voids must stay VOID; wrongly reopened rows are re-closed."""
import netrattler_settlement_v16_final as s

DNP = "void: Spieler ohne Einsatz (Spiel in Spielerdaten, Spieler nicht gelistet)"


def row(status="void", leg_reason=DNP, stake=0.0, legs=2):
    return {"settlement_id": "s1", "tip_id": "b1", "status": status, "market_group": "builder",
            "source_table": "netrattler_builder_picks", "stake": stake, "leg_count": 2,
            "reason": "0/2 Legs gewonnen · 0 verloren · 0 offen · 2 void",
            "legs_payload": [{"status": "void", "reason": leg_reason} for _ in range(legs)]}


def capture(monkeypatch):
    calls = []
    def fake(table, column, values, payload):
        calls.append((table, list(values), payload))
        return len(values)
    monkeypatch.setattr(s, "sb_patch_in", fake)
    return calls


def test_confirmed_leg_void_is_not_reopened(monkeypatch):
    calls = capture(monkeypatch)
    r = row()
    assert s.repair_legacy_false_voids([r]) == 0
    assert r["status"] == "void" and not calls


def test_data_gap_leg_void_is_still_reopened(monkeypatch):
    capture(monkeypatch)
    r = row(leg_reason="void: nicht bewertbar nach 6 Tagen (Daten/Legs fehlen)")
    assert s.repair_legacy_false_voids([r]) == 1 and r["status"] == "pending"


def test_reopened_confirmed_void_is_restored(monkeypatch):
    calls = capture(monkeypatch)
    r = row(status="pending")
    assert s.restore_confirmed_voids([r]) == 1
    assert r["status"] == "void" and r["profit"] is None
    assert calls[0][0] == "netrattler_settlements" and calls[0][1] == ["s1"]


def test_priced_ticket_restores_with_zero_profit(monkeypatch):
    capture(monkeypatch)
    r = row(status="pending", stake=1.0)
    assert s.restore_confirmed_voids([r]) == 1 and r["profit"] == 0.0


def test_unproven_or_incomplete_legs_stay_pending(monkeypatch):
    calls = capture(monkeypatch)
    rows = [row(status="pending", leg_reason="Player-Stats fehlen"), row(status="pending", legs=1),
            row(status="pending", legs=0)]
    assert s.restore_confirmed_voids(rows) == 0 and not calls
