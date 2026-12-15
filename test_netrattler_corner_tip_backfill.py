from netrattler_corner_tip_backfill import split_match, pick_fixture

def fx(i, h, a, st="FT"):
    return {"fixture": {"id": i, "status": {"short": st}}, "teams": {"home": {"name": h}, "away": {"name": a}}}

def test_split():
    assert split_match("Acassuso vs All Boys") == ("Acassuso", "All Boys")
    assert split_match("nix") == (None, None)

def test_unique_and_finished_only():
    pool = [fx(1, "Acassuso", "All Boys"), fx(2, "Other", "Team"), fx(3, "Acassuso", "All Boys", "NS")]
    assert pick_fixture(pool, "Acassuso", "All Boys")["fixture"]["id"] == 1
    assert pick_fixture(pool, "All Boys", "Acassuso") is None
    assert pick_fixture(pool + [fx(4, "Acassuso", "All Boys")], "Acassuso", "All Boys") is None

def test_contained_names_unique():
    pool = [fx(1, "Club Atletico Acassuso", "All Boys"), fx(2, "Bedford", "Radcliffe Borough")]
    assert pick_fixture(pool, "Acassuso", "All Boys")["fixture"]["id"] == 1
    assert pick_fixture(pool, "Bedford Town", "Radcliffe")["fixture"]["id"] == 2
    assert pick_fixture(pool + [fx(3, "Acassuso Reserves", "All Boys")], "Acassuso", "All Boys") is None
