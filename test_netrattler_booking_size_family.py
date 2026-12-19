"""Offline regression for the real booking-builder entry point."""
from dataclasses import replace
from types import SimpleNamespace
from netrattler_builder_cards import builder_leg_label
from unittest.mock import patch

import netrattler_builder_concepts_v2 as concepts
import netrattler_builder_engine as builder
import netrattler_builder_limit as limits
import netrattler_builder_styles as styles


def _row(i, line=0.5, market="Player to be booked"):
    return {
        "player": f"Player {i}", "player_id": str(i), "fixture_id": "fixture-a",
        "home_id": "a", "away_id": "b", "team": "Alpha" if i < 3 else "Beta",
        "match": "Alpha vs Beta", "market": market, "category": "yellow_cards",
        "line": line, "odds": 2.25, "source": "kambi_ub", "odds_observed": True,
        "quote_id": f"quote-{i}", "quote_observed_at": "2026-12-16T14:50:00Z",
        "games": 15, "model_prob": .58, "hit_rate": .58,
    }


def _simulate(rows, day_cap, fixture_cap=6, max_legs=7):
    styles.install()
    concepts.install()
    stored = []
    sent = []

    def send(pick, _message):
        sent.append(pick)
        return 100 + len(sent)

    def save(pick, *_, **kwargs):
        assert kwargs["telegram_message_id"] == 100 + len(sent)
        stored.append(pick.to_row())
        return True

    def read(_url, *, params, **_kwargs):
        if isinstance(params, list):
            assert dict(params)["select"] == "builder_id"
            return SimpleNamespace(ok=True, json=lambda: list(stored))
        if "builder_id" in params:
            matches = [row for row in stored if "eq." + row["builder_id"] == params["builder_id"]]
        else:
            assert params["select"] == "style,variant,legs"
            matches = list(stored)
        return SimpleNamespace(ok=True, json=lambda: matches)

    settings = {
        "NETRATTLER_BUILDER_MAX_LEGS": str(max_legs),
        "NETRATTLER_BUILDER_MIN_ODDS": "2.5", "NETRATTLER_PROP_BUILDER_MIN_ODDS": "2.5",
        "NETRATTLER_MAX_BUILDERS_PER_MATCH_DAY": str(day_cap),
        "NETRATTLER_BUILDER_BLOCK_EXTENSIONS": "1", "NETRATTLER_BUILDER_STRICT_EDGE": "false",
    }
    with patch.dict(builder.os.environ, settings), patch.object(limits, "PER_MATCH", fixture_cap), \
            patch.object(builder.requests, "get", side_effect=read), \
            patch.object(builder, "_style_health", return_value={}), \
            patch.object(builder, "persist_builder_pick", side_effect=save):
        def run():
            return builder.run_builder_engine(
                rows, lambda _: False, match_date="2026-12-16", supabase_url="https://example.invalid",
                supabase_key="offline", chat_id="offline", send_pick=send,
            )[0]

        first, repeated = run(), run()
    return first, repeated, [(p.style, p.leg_count) for p in sent]


def test_booking_sizes_survive_send_dedup_and_normal_day_cap():
    rows = [_row(i) for i in range(1, 5)]
    assert _simulate(rows, 6) == (3, 0, [("CARD BUILDER", 2), ("CARD BUILDER", 3), ("CARD BUILDER", 4)])
    assert _simulate(rows, 2) == (2, 0, [("CARD BUILDER", 2), ("CARD BUILDER", 3)])
    assert _simulate(rows, 6, fixture_cap=2) == (2, 0, [("CARD BUILDER", 2), ("CARD BUILDER", 3)])


def test_integer_line_is_accepted_only_for_explicit_observed_booking():
    exact = builder.normalize_prop(_row(1, line=1.0))
    generic = builder.normalize_prop(_row(1, line=1.0, market="Player total cards 1"))
    missing_receipt = builder.normalize_prop(dict(_row(1, line=1.0), quote_id=""))
    assert exact.line == 1.0
    assert builder.is_booking_one_plus(exact)
    assert not builder.is_booking_one_plus(generic)
    assert not builder.is_booking_one_plus(missing_receipt)
    assert _simulate([_row(i, line=1.0) for i in range(1, 5)], 6)[0] == 3


def test_unverified_fixture_and_other_styles_keep_extension_blocking():
    legs = [builder.normalize_prop(_row(i)) for i in range(1, 5)]
    a = builder._make_builder("CARD BUILDER", "BOOKED 2L", legs[:2], "2026-12-16")
    b = builder._make_builder("AYSTAR BOOKING", "SAME GAME 3L", legs[:3], "2026-12-16")
    c = builder._make_builder("CARD BUILDER", "BOOKED 3L", legs[:3], "2026-12-16")
    ak = frozenset(l.key() for l in a.legs)
    bk = frozenset(l.key() for l in b.legs)
    with patch.dict(builder.os.environ, {"NETRATTLER_BUILDER_BLOCK_EXTENSIONS": "1"}):
        assert builder._booking_aware_overlap(ak, bk, a, b)
        assert not builder._booking_aware_overlap(ak, bk, a, c)
        c.legs[-1] = replace(c.legs[-1], fixture_id="")
        assert builder._booking_aware_overlap(ak, bk, a, c)

def test_nested_booking_core_preserves_player_market_and_receipt():
    rows = [_row(i) for i in range(1, 5)]
    rows[1]["line"] = 1.0  # observed binary alias, preserve its original line
    rows.extend((
        dict(_row(5), quote_id=""),  # missing receipt
        dict(_row(6), fixture_id="wrong-fixture"),  # same display matchup, not the same fixture
        dict(_row(7), away_id="wrong-away"),  # contradictory provider match identity
        dict(_row(8), player_id="3"),  # alias/duplicate ID
    ))
    legs = [builder.normalize_prop(r) for r in rows]
    picks = concepts._cards(legs, "2026-12-16")
    assert [p.leg_count for p in picks] == [2, 3, 4]
    snapshots = [[(x.player_id, x.category, x.market, x.line, x.quote_id) for x in p.legs] for p in picks]
    assert snapshots[0] == snapshots[1][:2] == snapshots[2][:2]
    assert snapshots[1] == snapshots[2][:3]
    assert [x[0] for x in snapshots[2]] == ["1", "2", "3", "4"]
    assert snapshots[2][1][-2:] == (1.0, "quote-2")
    fallback = [dict(r, quote_id="") if r["player_id"] == "3" else r for r in rows]
    assert [p.leg_count for p in concepts._cards([builder.normalize_prop(r) for r in fallback], "2026-12-16")] == [2, 3]

def test_big_booking_families_deliver_under_production_fixture_cap():
    rows = [_row(i, line=1.0 if i == 5 else 0.5) for i in range(1, 7)]
    first, repeat, sent = _simulate(rows, day_cap=6, fixture_cap=4)
    assert (first, repeat) == (4, 0)
    assert {size for style, size in sent if style == "CARD BUILDER"} >= {5, 6}
    assert {size for _, size in _simulate(rows, day_cap=6, fixture_cap=4, max_legs=4)[2]} <= {2, 3, 4}


def test_large_booking_core_rejects_duplicate_fake_and_second_card_legs():
    rows = [_row(i, line=1.0 if i == 5 else 0.5) for i in range(1, 7)]
    rows.extend((
        dict(_row(7), player_id="5"),
        _row(8, line=1.5, market="Player total yellow cards"),
        dict(_row(9), odds_observed=False),
        dict(_row(10), away_id="wrong-team"),
    ))
    legs = [leg for row in rows if (leg := builder.normalize_prop(row)) is not None]
    with patch.dict(builder.os.environ, {"NETRATTLER_BUILDER_MAX_LEGS": "7"}):
        duplicate_receipt = [replace(leg, quote_id="quote-5") if leg.player_id == "6" else leg for leg in legs]
        assert max(p.leg_count for p in concepts._cards(duplicate_receipt, "2026-12-16")) == 5
        picks = concepts._cards(legs, "2026-12-16")
        assert [p.leg_count for p in picks] == [2, 3, 4, 5, 6]
        five, six = picks[-2:]
        assert six.legs[:5] == five.legs
        assert [leg.player_id for leg in six.legs] == list("123456")
        assert [builder_leg_label(leg) for leg in six.legs] == ["1+ Gelbe Karten"] * 6
        assert six.legs[4].quote_id == "quote-5" and six.legs[4].line == 1.0
        with patch.dict(builder.os.environ, {"NETRATTLER_BUILDER_MAX_ODDS": "100"}):
            assert max(p.leg_count for p in concepts._cards(legs, "2026-12-16")) == 5
