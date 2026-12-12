from netrattler_visual_gate import club_same


def test_espn_spellings_seen_live_match():
    # Faelle aus netrattler_card_diag probe=kickoff_diag (2026-12-12)
    assert club_same("Augsburg", "FC Augsburg")
    assert club_same("Pau FC", "Pau")
    assert club_same("Red Star", "Red Star FC 93")
    assert club_same("Wolverhampton", "Wolverhampton Wanderers")
    assert club_same("Koln", "1. FC Köln")


def test_different_teams_stay_distinct():
    assert not club_same("Barcelona", "Barcelona Women")
    assert not club_same("Wolverhampton", "Wolverhampton Wanderers U21")
    assert not club_same("Porto", "FC Porto B")
    assert not club_same("Manchester City", "Manchester United")
    assert not club_same("Inter", "Inter Miami")
    assert not club_same("FC", "SC")
    assert not club_same("", "")
