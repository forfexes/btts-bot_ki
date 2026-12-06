import pytest
import netrattler_visual_gate as gate


@pytest.mark.parametrize("date,stamp,expected", [
    ("2026-12-07","2026-12-06T23:30:00Z","2026-12-06T23:30:00+00:00"),
    ("2026-12-06","2026-12-06T23:30:00Z",""),
    ("2026-12-06","2026-12-08T13:30:00Z",""),
    ("2026-12-06","2026-12-06T13:30:00",""),
])
def test_exact_swiss_day(date,stamp,expected):
    assert gate._iso_swiss_fixture_day(stamp,date)==expected


def test_builder_look_up_previous_utc_day_and_no_next_day_fallback(monkeypatch):
    fixtures = {
        "2026-12-06":[("2026-12-06T23:30:00Z","Freiburg","Hoffenheim"),
                      ("2026-12-07T00:30:00+01:00","Freiburg","Hoffenheim")],
        "2026-12-07":[("2026-12-07T19:00:00Z","Freiburg II","Hoffenheim")],
        "2026-12-08":[("2026-12-08T19:00:00Z","Freiburg","Hoffenheim")],
    }
    def lookup(day):
        return [{"fixture":{"date":stamp},"teams":{"home":{"name":h},"away":{"name":a}}}
                for stamp,h,a in fixtures.get(day,())]
    monkeypatch.setattr(gate,"_day_fixtures",lookup)
    assert gate.kickoff_for_match("Freiburg vs Hoffenheim","2026-12-07",exact_swiss_day=True) == "2026-12-06T23:30:00+00:00"
    assert not gate.kickoff_for_match("Freiburg vs Hoffenheim","2026-12-06",exact_swiss_day=True)
    fixtures["2026-12-07"].append(("2026-12-07T20:00:00Z","Freiburg","Hoffenheim"))
    assert not gate.kickoff_for_match("Freiburg vs Hoffenheim","2026-12-07",exact_swiss_day=True)


@pytest.mark.parametrize("field",["kickoff_utc","fixture_kickoff"])
def test_normalized_builder_keeps_real_clock_and_quote_guards(field,monkeypatch):
    from netrattler_builder_engine import normalize_prop
    monkeypatch.setenv("NETRATTLER_BUILDER_STRICT_EDGE","false")
    row={"player":"QA Person","team":"Freiburg","match":"Freiburg vs Hoffenheim",
         "market":"QA Person 1+ Fouls","category":"fouls","line":1,"odds":1.9,
         "source":"Pinnacle","quote_observed":True,field:"2026-12-06T23:30:00Z"}
    leg=normalize_prop(row)
    assert leg is not None and leg.kickoff==row[field]
    assert normalize_prop({**row,"quote_observed":False}) is None
    assert normalize_prop({**row,"source":"model"}) is None
