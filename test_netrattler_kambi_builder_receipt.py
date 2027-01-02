"""Offline replay of a labelled native Kambi quote, not an actual current tip."""
import unittest
import copy
import sys
import types
import ast
import re
from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
from unittest.mock import patch

import netrattler_prop_sources as sources
from netrattler_kambi_builder_receipt import attach_kambi_receipts, native_quote
from netrattler_runtime_patch import fetch_kambi_player_props_rich


SEEN = "2026-12-20T14:50:00Z"
NOW = "2026-12-20T14:55:00Z"
START = "2026-12-20T15:00:00Z"
EVENT = {"id": 101, "homeName": "Pafos FC", "awayName": "Hearts", "start": START, "state": "NOT_STARTED"}
OUTCOME = {"id": 103, "betOfferId": 102, "eventParticipantId": 104, "participant": "Sabah Kerjota",
           "status": "OPEN", "changedDate": "2026-12-20T10:00:00Z", "label": "Yes", "type": "OT_YES",
           "odds": 2600}
OFFER = {"id": 102, "eventId": 101, "criterion": {"label": "Anytime Goalscorer"}, "outcomes": [OUTCOME]}
PLAYER = {"id": 901, "name": "Sabah Kerjota"}
OTHER = {"id": 902, "name": "Boris Petrov"}
FIXTURE = {"fixture": {"id": 801, "date": START, "status": {"short": "NS"}},
           "teams": {"home": {"id": 802, "name": "Pafos FC"}, "away": {"id": 803, "name": "Hearts"}}}
ROW = {"source": "kambi_ub", "match": "Pafos FC vs Hearts", "player": "Sabah Kerjota",
       "line": .5, "odds": 2.6, "market": "Anytime Goalscorer", "category": "score"}


def same(a, b):
    return str(a or "").casefold() == str(b or "").casefold()


def receipt(event=None, offer=None, outcome=None, detail=None, **extra):
    settings = dict(brand="ub", observed_at=SEEN, category="score",
                    market=ROW["market"], player=ROW["player"], line=.5, odds=2.6)
    return native_quote(EVENT if event is None else event, OFFER if offer is None else offer,
                        OUTCOME if outcome is None else outcome,
                        detail={"events": [EVENT]} if detail is None else detail, **{**settings, **extra})


def api(fixtures=None, home=None, away=None):
    fixtures = [FIXTURE] if fixtures is None else fixtures
    home = [OTHER] if home is None else home
    away = [PLAYER] if away is None else away
    def get(path, params):
        if path == "/fixtures":
            return fixtures
        tid = params["team"]
        return [{"team": {"id": int(tid)}, "players": home if tid == "802" else away}]
    return get


class KambiBuilderReceipt(unittest.TestCase):
    def assert_blocked(self, *, change=None, getter=None, now=NOW, max_calls=13):
        row = dict(ROW, **receipt())
        if change:
            row.update(change)
        stats = attach_kambi_receipts([row], get=getter or api(), same_club=same, now=now, max_calls=max_calls)
        self.assertEqual(stats["resolved"], 0)
        self.assertNotIn("quote_id", row)
        return stats

    def test_exact_identity_preserves_native_receipt_and_source_capture(self):
        row = dict(ROW, **receipt())
        stats = attach_kambi_receipts([row], get=api(), same_club=same, now=NOW)
        self.assertEqual(stats, {"resolved": 1, "requests": 3, "rejected": {}})
        self.assertEqual((row["fixture_id"], row["home_id"], row["away_id"], row["player_id"], row["player_team_id"]),
                         ("801", "802", "803", "901", "803"))
        self.assertEqual(row["team"], "Hearts")
        self.assertEqual(row["quote_id"], "kambi:ub:101:102:103:104")
        self.assertEqual(row["quote_observed_at"], "2026-12-20T14:50:00+00:00")
        self.assertEqual(row["odds"], 2.6)

    def test_direct_name_duplicate_selected_native_id_fails_closed(self):
        conflicts = (
            ([{"id": 901, "name": "Different Name"}], [PLAYER]),
            ([OTHER], [PLAYER, {"id": "901", "name": "Different Name"}]),
        )
        for home, away in conflicts:
            with self.subTest(home=home, away=away):
                getter = api(home=home, away=away)
                calls = []
                def counted(path, params):
                    calls.append((path, params))
                    return getter(path, params)
                row = dict(ROW, **receipt())
                before = deepcopy(row)
                stats = attach_kambi_receipts([row], get=counted, same_club=same, now=NOW)
                self.assertEqual(stats, {"resolved": 0, "requests": 3,
                                         "rejected": {"official_player_native_id_conflict": 1}})
                self.assertEqual(len(calls), 3)
                self.assertEqual(row, before)
                self.assertNotIn("quote_id", row)

    def test_direct_name_keeps_clean_path_and_unrelated_duplicate_unchanged(self):
        row = dict(ROW, **receipt())
        stats = attach_kambi_receipts([row], get=api(home=[OTHER, dict(OTHER, name="Other Name")]),
                                      same_club=same, now=NOW)
        self.assertEqual(stats, {"resolved": 1, "requests": 3, "rejected": {}})
        self.assertEqual(row["player_id"], "901")
        self.assertEqual(row["quote_id"], "kambi:ub:101:102:103:104")

    def test_normal_parsers_keep_original_payload(self):
        with patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
             patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
             patch.object(sources, "_get_json", return_value={"events": [{"event": EVENT}]}), \
             patch.object(sources, "_kambi_prop_offer", return_value=({"events": [EVENT], "betOffers": [OFFER]}, SEEN)):
            for parser in (sources.fetch_kambi_player_props, fetch_kambi_player_props_rich):
                rows = parser("Pafos FC", "Hearts")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["_kambi_observation"]["outcome_id"], "103")

    def test_exact_ordered_fixture_beats_loose_first_and_ambiguity_is_blocked(self):
        loose = {**EVENT, "id": 100, "awayName": "Hearts Town"}
        duplicate = {**EVENT, "id": 109}
        for parser in (sources.fetch_kambi_player_props, fetch_kambi_player_props_rich):
            with self.subTest(parser=parser.__name__), \
                    patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
                    patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
                    patch.object(sources, "_get_json", return_value={"events": [{"event": loose}, {"event": EVENT}]}), \
                    patch.object(sources, "_kambi_prop_offer", return_value=({"events": [EVENT], "betOffers": [OFFER]}, SEEN)) as fetch:
                self.assertEqual(len(parser("Pafos FC", "Hearts")), 1)
                self.assertEqual(fetch.call_args.args[0][2], "101")
            with patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
                    patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
                    patch.object(sources, "_get_json", return_value={"events": [{"event": EVENT}, {"event": duplicate}]}), \
                    patch.object(sources, "_kambi_prop_offer") as fetch:
                self.assertEqual(parser("Pafos FC", "Hearts"), [])
                fetch.assert_not_called()

    def test_scope_and_explicit_outcome_required(self):
        for opts in (
            {"market": "Goalscorer"}, {"market": "First Goalscorer"}, {"market": "Anytime 2+ Goalscorer"},
            {"outcome": {**OUTCOME, "status": "SUSPENDED"}},
            {"outcome": {**OUTCOME, "type": "OT_NO", "label": "No"}},
            {"outcome": {**OUTCOME, "eventParticipantId": None}},
            {"outcome": {**OUTCOME, "betOfferId": 999}}, {"offer": {**OFFER, "eventId": 999}},
            {"outcome": {**OUTCOME, "line": 2000}}, {"outcome": {**OUTCOME, "participant": ""}},
            {"outcome": {**OUTCOME, "participant": "S. Kerjota"}, "player": "S. Kerjota"},
            {"detail": {"events": [{**EVENT, "start": "2026-12-20T16:00:00Z"}]}},
            {"detail": {"events": [EVENT, EVENT]}}, {"detail": {"events": []}}, {"detail": {"events": None}},
            {"observed_at": None}, {"observed_at": START},
        ):
            with self.subTest(opts=opts):
                self.assertEqual(receipt(**opts), {})

    def test_over_requires_explicit_half_line(self):
        raw = {**OUTCOME, "type": "OT_OVER", "label": "Over 1.5", "line": 1500}
        self.assertTrue(receipt(outcome=raw, category="shots", market="Player shots", line=1.5))
        self.assertEqual(receipt(outcome={**raw, "line": 2500}, category="shots", market="Player shots", line=1.5), {})
        self.assertEqual(receipt(outcome={**raw, "label": "Over 0.5"}, category="shots", market="Player shots", line=1.5), {})
        self.assertEqual(receipt(outcome={**raw, "label": "Over 2", "line": 2000}, category="shots", market="Player shots", line=2), {})

    def test_stale_mismatch_and_budget_fail_closed(self):
        misdate = deepcopy(FIXTURE)
        misdate["fixture"]["date"] = "2026-12-20T15:01:00Z"
        swapped = deepcopy(FIXTURE)
        swapped["teams"]["home"], swapped["teams"]["away"] = swapped["teams"]["away"], swapped["teams"]["home"]
        for bad in (api([misdate]), api([swapped]), api([FIXTURE, FIXTURE]), api(home=[PLAYER]), api(away=[{"id": 901, "name": "S. Kerjota"}])):
            self.assert_blocked(getter=bad)
        self.assert_blocked(now="2026-12-20T14:49:59Z")
        self.assert_blocked(now=START)
        for field in ("market", "odds", "line", "source", "player"):
            self.assert_blocked(change={field: "different"})
        self.assertEqual(self.assert_blocked(max_calls=2)["requests"], 2)
        row = dict(ROW, **receipt(observed_at="2026-12-20T14:39:59Z"))
        self.assertEqual(attach_kambi_receipts([row], get=api(), same_club=same, now=NOW)["requests"], 0)

    def test_conflict_shape_checks_the_other_native_field_without_unlocking_quotes(self):
        def row(name, outcome_id, participant_id):
            outcome = {**OUTCOME, "id": outcome_id, "participant": name}
            if participant_id is not None:
                outcome["participantId"] = participant_id
            return dict(ROW, player=name, **receipt(player=name, outcome=outcome))

        rows = [row("Sabah Kerjota", 103, 201), row("Boris Petrov", 105, 202),
                row("Chris Ford", 106, 202), row("Derek Wood", 107, None)]
        stats = attach_kambi_receipts(rows, get=api(), same_club=same, now=NOW)
        self.assertEqual(stats, {"resolved": 0, "requests": 0,
                                "rejected": {"conflicting_native_identity": 4},
                                "native_conflict_shape": {
                                    "outcome_participant_distinguishes_name": 1,
                                    "outcome_participant_also_shared": 2,
                                    "outcome_participant_absent": 1},
                                "native_conflict_rejected": {"incomplete_or_same_native_participant": 4}})
        self.assertTrue(all("quote_id" not in r for r in rows))

    def test_exclusive_native_split_reasons_and_late_rejection_accounting(self):
        def row(name,outcome_id,alternate):
            return dict(ROW,player=name,**receipt(player=name,outcome={**OUTCOME,"id":outcome_id,
                              "participant":name,"participantId":alternate}))
        # Unique alternative names but each only one offer.
        rows=[row("Sabah Kerjota",103,201),row("Boris Petrov",105,202)]
        stats=attach_kambi_receipts(rows,get=api(),same_club=same,now=NOW)
        self.assertEqual(stats["native_conflict_rejected"],{"distinct_offers_below_two":2})
        self.assertEqual(sum(stats["native_conflict_rejected"].values()),stats["rejected"]["conflicting_native_identity"])
        self.assertEqual(stats["requests"],0)
        self.assertTrue(all("quote_id" not in r for r in rows))
        for getter,change,reason in (
            (api(home=[PLAYER]),None,"official_player_ambiguous"),
            (api(away=[OTHER]),None,"official_player_not_found"),
            (api(away=[dict(PLAYER,id=0)]),None,"official_player_id_invalid"),
            (api(),{"team":"Pafos FC"},"official_player_team_mismatch"),
            (api(home=[]),None,"official_squad_unavailable"),
            (api(fixtures=[dict(FIXTURE,fixture=dict(FIXTURE["fixture"],id=0))]),None,"official_fixture_native_id_invalid"),
        ):
            with self.subTest(reason=reason):
                stats=self.assert_blocked(getter=getter,change=change)
                self.assertEqual(stats["rejected"],{reason:1})
        stats=self.assert_blocked(max_calls=2)
        self.assertEqual(stats["official_lookup_rejected"],{"squad_budget_or_deadline":1})
        self.assertEqual(stats["rejected"],{"official_squad_unavailable":1})
        self.assertEqual(stats["requests"],2)
        self.assertEqual(self.assert_blocked(getter=api(fixtures=[]))["official_lookup_rejected"],
                         {"fixture_empty_or_invalid_rows":1})
        self.assertEqual(self.assert_blocked(getter=api(fixtures=[FIXTURE,FIXTURE]))["official_lookup_rejected"],
                         {"fixture_ambiguous":1})

    def test_shared_event_participant_replays_real_collector_with_exact_official_identity(self):
        names = (("Sabah Kerjota", 201), ("Boris Petrov", 202))

        def run(mutator=lambda offer_list: offer_list, getter=None):
            raw_offers = []
            for index, (name, alternate) in enumerate(names):
                for offer_index in range(2):
                    current_offer = 110 + index * 2 + offer_index
                    outcome = {**OUTCOME, "id": 300 + index * 2 + offer_index,
                               "betOfferId": current_offer, "participant": name,
                               "participantId": alternate}
                    criterion = OFFER["criterion"]
                    if offer_index:
                        criterion = {"label": "Player shots"}
                        outcome.update(label="Over 1.5", type="OT_OVER", line=1500)
                    raw_offers.append({**OFFER, "id": current_offer, "criterion": criterion,
                                       "outcomes": [outcome]})
            payload = {"events": [EVENT], "betOffers": mutator(raw_offers)}
            counters = []
            import os
            with patch.dict(os.environ, {"NETRATTLER_PROP_WORKERS": "1"}, clear=True), \
                 patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
                 patch.object(sources, "_KAMBI_BRANDS", ["ub"]), \
                 patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
                 patch.object(sources, "X1_SNAPSHOT", []), \
                 patch.object(sources, "_get_json", return_value={"events": [{"event": EVENT}]}), \
                 patch.object(sources, "_kambi_prop_offer", return_value=(payload, SEEN)), \
                 patch.object(sources, "fetch_1xbet_player_props", return_value=[]), \
                 patch.object(sources, "fetch_oddspedia_player_props", return_value=[]), \
                 patch.object(sources, "fetch_footymetrics_player_props", return_value=[]):
                def attach(vals):
                    counters.append(attach_kambi_receipts(vals, get=getter or api(), same_club=same, now=NOW))
                rows = sources.collect_extra_player_props([{"home": "Pafos FC", "away": "Hearts", "kickoff": START}],
                                                          prepare_receipts=attach)
            return {(r["player"], r["category"]): r for r in rows}, counters[0]

        good, stats = run()
        self.assertEqual(set(good), {(name, market) for name, _ in names for market in ("score", "shots")})
        self.assertEqual(good["Sabah Kerjota", "score"]["player_id"], "901")
        self.assertEqual(good["Boris Petrov", "shots"]["player_id"], "902")
        self.assertEqual(good["Sabah Kerjota", "shots"]["quote_id"], "kambi:ub:101:111:301:104")
        self.assertEqual(stats["resolved"], 4)
        self.assertEqual(stats["requests"], 3)

        def change(index, **fields):
            def mutate(offers):
                offers[index]["outcomes"][0].update(fields)
                return offers
            return mutate

        for edit in (change(0, participantId=None), change(0, participantId=202),
                     change(0, participantId=203), change(0, id=301)):
            blocked, statistics = run(edit)
            self.assertNotIn("quote_id", blocked["Sabah Kerjota", "score"])
            self.assertIn("conflicting_native_identity", statistics["rejected"])

        ambiguous, _ = run(getter=api(home=[OTHER, PLAYER]))
        self.assertNotIn("quote_id", ambiguous["Sabah Kerjota", "score"])

    def test_same_native_participant_multiple_names_is_not_identity(self):
        rows = [dict(ROW, **receipt()), dict(ROW, player="Boris Petrov", **receipt(
            player="Boris Petrov", outcome={**OUTCOME, "participant": "Boris Petrov", "id": 105}))]
        self.assertEqual(attach_kambi_receipts(rows, get=api(), same_club=same, now=NOW)["resolved"], 0)

    def test_collector_does_not_replace_verified_quote_with_higher_anonymous_price(self):
        import os
        from contextlib import ExitStack
        native = dict(ROW, **receipt())
        anonymous = dict(ROW, source="1xbet", odds=5.0)
        fx = [{"home": "Pafos FC", "away": "Hearts", "kickoff": START}]

        def run(getter):
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"NETRATTLER_PROP_WORKERS": "1"}, clear=True))
                for key, value in {"_KAMBI_BRANDS": ["ub"], "X1_SNAPSHOT": []}.items():
                    stack.enter_context(patch.object(sources, key, value))
                for key, value in {"fetch_kambi_player_props": [native], "fetch_1xbet_player_props": [anonymous],
                                   "fetch_oddspedia_player_props": [], "fetch_footymetrics_player_props": []}.items():
                    stack.enter_context(patch.object(sources, key, return_value=value))
                rows = sources.collect_extra_player_props(fx, prepare_receipts=lambda vals: (
                    attach_kambi_receipts(vals, get=getter, same_club=same, now=NOW)))
                self.assertEqual(len(rows), 1)
                return rows[0]

        good = run(api())
        self.assertEqual((good["source"], good["odds"]), ("kambi_ub", 2.6))
        self.assertIn("quote_id", good)
        self.assertNotIn("_kambi_observation", good)
        bad = run(api(fixtures=[]))
        self.assertEqual((bad["source"], bad["odds"]), ("1xbet", 5.0))
        self.assertNotIn("quote_id", bad)

    def test_receipt_reaches_real_builder_pool_and_visual_prefilter(self):
        # Load the actual Builder code without importing monolithic bot startup.
        from netrattler_candidate_dispatch import receipt_fields
        import netrattler_visual_gate as visual
        # Native Kambi milliodds must survive the complete normalization path.
        row = dict(ROW, odds=2.625, **receipt(odds=2.625, outcome={**OUTCOME, "odds": 2625}))
        self.assertEqual(attach_kambi_receipts([row], get=api(), same_club=same, now=NOW)["resolved"], 1)
        tree = ast.parse(Path(__file__).with_name("btts_bot.py").read_text())
        names = {"_ntr_market_line", "_ntr_collect_prop", "_ntr_ingest_provider_prop", "run_pinnacle_props_bot"}
        defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names}
        converter = next(n for n in ast.walk(defs.pop("run_pinnacle_props_bot"))
                         if isinstance(n, ast.FunctionDef) and n.name == "_convert_extra_prop")
        pool = []
        ns = {"re": re, "receipt_fields": receipt_fields, "_NTR_BUILDER_PROP_POOL": pool,
              "_ntr_pool_norm": lambda value: str(value or "").lower()}
        exec(compile(ast.Module(body=[*defs.values(), converter], type_ignores=[]), "<real pool>", "exec"), ns)
        normalized = ns["_convert_extra_prop"](row)
        normalized["_cat"] = "score"
        ns["_ntr_ingest_provider_prop"](normalized)
        self.assertEqual(len(pool), 1)
        self.assertEqual((pool[0]["line"], pool[0]["quote_id"], pool[0]["team"]), (1, row["quote_id"], "Hearts"))
        from netrattler_builder_engine import normalize_prop
        leg = normalize_prop(pool[0])
        self.assertEqual((leg.odds, leg.quote_id), (2.625, row["quote_id"]))
        self.assertEqual((leg.fixture_id, leg.home_id, leg.away_id, leg.player_id,
                          leg.player_team_id, leg.quote_observed_at),
                         tuple(row[k] for k in ("fixture_id", "home_id", "away_id", "player_id",
                                                "player_team_id", "quote_observed_at")))

        neon = SimpleNamespace(_stat_series=lambda *args: [], _number=float)
        gate = lambda r: visual._check_leg(SimpleNamespace(**r), "2026-12-20", neon, None, None, cheap_first=True)
        self.assertEqual(gate(pool[0])[1], {"missing_measured_l15"})

        # A reclassified line must not inherit the original source receipt.
        pool.clear()
        normalized["player_prop"] = "Sabah Kerjota Anytime Goalscorer Over 1.5"
        ns["_ntr_ingest_provider_prop"](normalized)
        self.assertEqual(pool[0]["line"], 2)
        self.assertEqual(gate(pool[0])[1], {"missing_provider_receipt"})

    def test_native_milliodds_final_record_keeps_identity_and_observation(self):
        from io import BytesIO
        from netrattler_builder_engine import normalize_prop, BuilderPick, total_odds
        from netrattler_premium_live_bridge import builder_candidate_record
        from test_netrattler_five_owner_dynamic_qa import crest
        from datetime import datetime

        def original(name, native_player, quote, milliodds):
            outcome = {**OUTCOME, "participant": name, "eventParticipantId": native_player,
                       "id": quote, "odds": milliodds}
            offer = {**OFFER, "outcomes": [outcome]}
            source = receipt(player=name, outcome=outcome, offer=offer, odds=milliodds/1000)
            return dict(ROW, player=name, odds=milliodds/1000, **source)

        rows = [original("Sabah Kerjota", 104, 103, 2625),
                original("Boris Petrov", 105, 106, 1875)]
        self.assertEqual(attach_kambi_receipts(rows, get=api(), same_club=same, now=NOW)["resolved"], 2)
        # Fixture/player identifiers are the independent official API fixture
        # shape, not reconstructed from the receipt or card.
        expected = [("kambi:ub:101:102:103:104", "801", "802", "803", "901", "803", 2.625),
                    ("kambi:ub:101:102:106:105", "801", "802", "803", "902", "802", 1.875)]
        keys = ("quote_id", "fixture_id", "home_id", "away_id", "player_id", "player_team_id", "odds")
        self.assertEqual([tuple(r[k] for k in keys) for r in rows], expected)
        self.assertEqual([r["quote_observed_at"] for r in rows], ["2026-12-20T14:50:00+00:00"] * 2)
        legs = [normalize_prop(row) for row in rows]
        pick = BuilderPick("native-qa", "PAIR", "2L", legs, total_odds(legs),
                           .25, False, "2026-12-20")

        def png(color):
            b = BytesIO()
            crest(color).save(b, "PNG")
            return b.getvalue()
        record = builder_candidate_record(pick, now=NOW,
            crest_provider=lambda team: png((255,30,50,255) if team=="Pafos FC" else (10,160,240,255)),
            player_provider=lambda *_: png((20,210,150,255)))
        final_keys = (*keys[:-1], "bookmaker_odds")
        self.assertEqual([tuple(r[k] for k in final_keys) for r in record["legs"]], expected)
        observed = datetime.fromisoformat("2026-12-20T14:50:00+00:00")
        kickoff = datetime.fromisoformat("2026-12-20T15:00:00+00:00")
        self.assertEqual([r["quote_observed_at"] for r in record["legs"]], [observed]*2)
        self.assertEqual([r["kickoff"] for r in record["legs"]], [kickoff]*2)
        self.assertEqual([tuple(r[k] for k in keys) for r in pick.to_row()["legs"]], expected)

    def test_corner_prefetch_keeps_original_offer_capture_for_builder(self):
        host = "https://example.test"
        payload = {"events": [EVENT], "betOffers": [OFFER]}
        with patch.object(sources, "_KAMBI_HOSTS", [host]), \
             patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
             patch.object(sources, "_KAMBI_OFFER_CACHE", {}), \
             patch.object(sources, "_KAMBI_OFFER_OBSERVATIONS", {}), \
             patch.object(sources, "_get_json", side_effect=[{"events": [{"event": EVENT}]}, payload]) as request:
            self.assertEqual(sources.fetch_kambi_match_corners("Pafos FC", "Hearts"), [])
            original, captured = sources._kambi_prop_offer((host, "ub", "101"))
            self.assertIs(original, payload)
            self.assertIsNotNone(captured)
            self.assertEqual(request.call_count, 2)

    def test_pre_lookup_diagnostics_distinguish_staleness_and_club_mismatch(self):
        good = dict(ROW, **receipt())
        stale = dict(ROW, **receipt(observed_at="2026-12-20T14:39:59Z"))
        mismatched = dict(good, match="Hearts vs Pafos FC")
        stats = attach_kambi_receipts([stale, mismatched], get=api(), same_club=same, now=NOW)
        self.assertEqual(stats, {"resolved": 0, "requests": 0,
                                "rejected": {"ordered_club_mismatch": 1, "stale_observation": 1}})
        self.assertNotIn("quote_id", stale)
        self.assertNotIn("quote_id", mismatched)

    def test_old_offer_refetches_once_and_only_success_refreshes_timestamp(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        ok = ("https://example.test", "ub", "101")
        bad = ("https://example.test", "ub", "102")
        cached = {"events": [EVENT]}
        new = {"events": [dict(EVENT)]}
        stamp = now - timedelta(minutes=16)
        with patch.object(sources, "_KAMBI_OFFER_CACHE", {ok: cached, bad: cached}), \
             patch.object(sources, "_KAMBI_OFFER_OBSERVATIONS", {ok: (cached, stamp), bad: (cached, stamp)}), \
             patch.object(sources, "_KAMBI_STALE_REFRESHES", set()), \
             patch.object(sources, "_get_json", side_effect=[new, None]) as get:
            result, latest = sources._kambi_prop_offer(ok, refresh_stale=True)
            self.assertIs(result, new)
            self.assertGreaterEqual(latest, now)
            self.assertEqual(sources._kambi_prop_offer(ok, refresh_stale=True), (new, latest))
            self.assertEqual(sources._kambi_prop_offer(bad, refresh_stale=True), (None, None))
            self.assertEqual(sources._kambi_prop_offer(bad, refresh_stale=True), (cached, stamp))
            self.assertEqual(get.call_count, 2)

    def test_quote_capture_is_not_cache_access(self):
        key = ("https://example.test", "ub", "101")
        with patch.object(sources, "_KAMBI_OFFER_CACHE", {}), \
             patch.object(sources, "_KAMBI_OFFER_OBSERVATIONS", {}), \
             patch.object(sources, "_get_json", return_value={"events": [EVENT]}) as request:
            original, captured = sources._kambi_prop_offer(key)
            self.assertIsNotNone(captured)
            self.assertEqual(sources._kambi_prop_offer(key), (original, captured))
            self.assertEqual(request.call_count, 1)
            sources._KAMBI_OFFER_CACHE[key] = {"events": [EVENT]}
            self.assertIsNone(sources._kambi_prop_offer(key)[1])


    def test_kambi_prop_stage_counts_preserve_matching_and_quote_rows(self):
        host = "https://example.test"
        unsupported = dict(OFFER, criterion={"label":"Match Winner"})
        for parser in (sources.fetch_kambi_player_props, fetch_kambi_player_props_rich):
            for events, detail, expected, calls in [
                ([], None, "list_empty", 1),
                ([{"event": dict(EVENT, homeName="Different team")}], None, "event_missing", 1),
                ([{"event": EVENT}, {"event": dict(EVENT,id=202)}], None, "event_ambiguous", 1),
                ([{"event": EVENT}], {"betOffers":[]}, "detail_empty", 2),
                ([{"event": EVENT}], {"events":[EVENT],"betOffers":[unsupported]}, "offer_unsupported", 2),
                ([{"event": EVENT}], {"events":[EVENT],"betOffers":[OFFER]}, "row_parsed", 2),
            ]:
                with self.subTest(expected=expected), \
                     patch.object(sources, "_KAMBI_HOSTS", [host]), \
                     patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
                     patch.object(sources, "_KAMBI_OFFER_CACHE", {}), \
                     patch.object(sources, "_KAMBI_OFFER_OBSERVATIONS", {}), \
                     patch.object(sources, "FETCH_PATHS", {}), \
                     patch.object(sources, "_get_json", side_effect=[{"events":events}, detail]) as get:
                    rows = parser("Pafos FC","Hearts")
                    counts = sources.FETCH_PATHS["example.test"]
                    self.assertEqual(counts["kambi_prop_" + expected], 1)
                    self.assertEqual(get.call_count, calls)
                    self.assertEqual(len(rows), int(expected == "row_parsed"))
                    if rows:
                        self.assertEqual(rows[0]["odds"], 2.6)
                        self.assertEqual(rows[0]["player"], "Sabah Kerjota")
                        self.assertEqual(sum(counts.get("kambi_prop_" + k, 0)
                                             for k in ("row_native_evidence","row_no_native_evidence")), 1)


def _wrapper():
    tree = ast.parse(Path("btts_bot.py").read_text(encoding="utf-8"))
    names = {"_NTR_MULTI_GOAL_RE", "_SCORER_EXCLUDE_RE"}
    nodes = [node for node in tree.body
             if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets))
             or (isinstance(node, ast.FunctionDef) and node.name == "_ntr_kambi_scorer_props")]
    env = {"re": re, "env": lambda k, d: "ub"}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "btts_bot.py", "exec"), env)
    return env["_ntr_kambi_scorer_props"]

def _row(event="101", outcome="202", **fields):
    row = dict(player="Alex Example", source="kambi_ub", category="score",
               market="Anytime goalscorer", odds=3.2, line=0.5, match="Home vs Away")
    row.update(fields)
    row["_kambi_observation"] = dict(
        brand="ub", event_id=event, outcome_id=outcome, offer_id="303",
        participant_id="404", observed_at="2026-12-25T09:00:00+00:00",
        kickoff="2026-12-25T12:00:00+00:00", home="Home", away="Away",
        **{k: row[k] for k in ("player", "category", "market", "line", "odds")},
    )
    return row

class NativeKambiScorerWrapper(unittest.TestCase):
    def run_wrapper(self, rows):
        fake = types.ModuleType("netrattler_prop_sources")
        calls = []
        def fetch(h, a, brand):
            calls.append((h, a, brand))
            return rows
        fake.fetch_kambi_player_props = fetch
        state = {}
        with patch.dict(sys.modules, {"netrattler_prop_sources": fake}):
            out = _wrapper()([{"home":"Home", "away":"Away", "league":"League"},
                              {"home":"Other", "away":"Different"}], state, 1)
        self.assertEqual(calls, [("Home", "Away", "ub")])
        self.assertEqual(state["matches"], 1)
        for rec in out:
            self.assertFalse(set(rec) & {"quote_id", "fixture_id", "player_id", "quote_observed", "odds_observed", "price_estimated"})
        return out

    def test_distinct_native_outcomes_survive_raw_prices_and_identity(self):
        a,b,c = _row(),_row(outcome="203"),_row(event="102")
        anon = {k:v for k,v in a.items() if k != "_kambi_observation"}
        out = self.run_wrapper([anon,a,b,c,copy.deepcopy(a)])
        self.assertEqual(len(out),3)
        self.assertEqual([x["_kambi_observation"] for x in out],[x["_kambi_observation"] for x in (a,b,c)])
        self.assertEqual(a["_kambi_observation"]["market"],"Anytime goalscorer")
        self.assertIsNot(out[0]["_kambi_observation"],a["_kambi_observation"])

    def test_conflict_on_same_native_outcome_never_chooses_one(self):
        a,b = _row(),_row(odds=4.0)
        self.assertEqual(self.run_wrapper([a,b]), [])

    def test_anonymous_and_malformed_native_remain_unverified(self):
        a = _row(); del a["_kambi_observation"]
        b = _row(outcome="bad",player="Other Person")
        c = _row(player="Third Person"); c["_kambi_observation"]["market"]="First goalscorer"
        out = self.run_wrapper([a,b,c])
        self.assertEqual(len(out),3)
        self.assertTrue(all("_kambi_observation" not in x for x in out))

    def test_actual_fallback_and_rich_source_parser_native_receipt_is_kept(self):
        for parser in (sources.fetch_kambi_player_props, fetch_kambi_player_props_rich):
            with self.subTest(parser=parser.__name__):
                native = []
                def capture(home, away, brand):
                    rows = parser(home, away, brand=brand)
                    native.extend(rows)
                    return rows
                with patch.object(sources, "_KAMBI_HOSTS", ["https://example.test"]), \
                     patch.object(sources, "_KAMBI_LIST_CACHE", {}), \
                     patch.object(sources, "_get_json", return_value={"events": [{"event": EVENT}]}), \
                     patch.object(sources, "_kambi_prop_offer", return_value=({"events": [EVENT], "betOffers": [OFFER]}, SEEN)), \
                     patch.object(sources, "fetch_kambi_player_props", side_effect=capture):
                    result = _wrapper()([{"home":"Pafos FC", "away":"Hearts", "league":"League"}], {}, 1)
                self.assertEqual(len(native), 1)
                self.assertEqual(len(result), 1)
                self.assertTrue(native[0]["_kambi_observation"])
                self.assertEqual(result[0]["_kambi_observation"], native[0]["_kambi_observation"])
                self.assertFalse(set(result[0]) & {"quote_id","fixture_id","player_id","quote_observed","odds_observed"})

    def test_old_exclusions_remain(self):
        self.assertEqual(self.run_wrapper([_row(market="First goalscorer"),_row(outcome="204",market="2+ goalscorer"),_row(outcome="205",market="Player shots", category="shots")]),[])



class ExactOfficialAlias(unittest.TestCase):
    def setUp(self):
        self.fixture=deepcopy(FIXTURE)
        self.fixture["league"]={"id":39,"season":2026}
        self.home=[{"id":902,"name":"B. Petrov"}]
        self.away=[{"id":901,"name":"S. Kerjota"}]
        self.base_calls=[]
        self.profile_calls=[]

    def envelope(self,path,params,rows,page=1,total=1,**changes):
        body={"get":path[1:],"parameters":{k:str(v) for k,v in params.items()},"errors":[],
              "results":len(rows),"paging":{"current":page,"total":total},"response":rows}
        body.update(changes)
        return body

    def get(self,path,params):
        self.base_calls.append((path,params))
        if path=="/fixtures": rows=[self.fixture]
        else:
            tid=params["team"]
            rows=[{"team":{"id":int(tid)},"players":self.home if tid=="802" else self.away}]
        return self.envelope(path,params,rows)

    def profile(self,pid,first,last,tid):
        return {"player":{"id":pid,"name":first[0]+". "+last,"firstname":first,"lastname":last},
                "statistics":[{"team":{"id":tid},"league":{"id":39,"season":2026}}]}

    def profiles(self,path,params,timeout):
        self.profile_calls.append((path,dict(params),timeout))
        tid=int(params["team"])
        rows=[self.profile(902,"Boris","Petrov",802)] if tid==802 else [self.profile(901,"Sabah","Kerjota",803)]
        return self.envelope(path,params,rows,page=params["page"])

    def candidate(self):
        return dict(ROW,**receipt())

    def run_alias(self,profile_get=None,max_calls=13,rows=None,get=None):
        rows=rows if rows is not None else [self.candidate()]
        stats=attach_kambi_receipts(rows,get=get or self.get,get_envelope=profile_get or self.profiles,
                                    same_club=same,now=NOW,max_calls=max_calls)
        return rows,stats

    def test_budget_breakdown_preserves_legacy_rejections_and_mock_calls(self):
        for mode in ("success", "request_cap", "deadline", "elapsed_clamp",
                     "remaining_pages_infeasible", "alternate_pages_infeasible",
                     "missing_name_census_infeasible", "initial_request_cap"):
            with self.subTest(mode=mode):
                self.setUp()
                clock=[0.0]
                limit=13
                base_get=self.get
                profile_get=self.profiles
                if mode=="request_cap":
                    limit=3
                elif mode in ("deadline","elapsed_clamp"):
                    def base_get(path,params):
                        result=self.get(path,params)
                        if len(self.base_calls)==3:
                            clock[0]=21.0 if mode=="deadline" else 100.0
                        return result
                elif mode=="remaining_pages_infeasible":
                    limit=4
                    def profile_get(path,params,timeout):
                        result=self.profiles(path,params,timeout)
                        result["paging"]["total"]=2
                        return result
                elif mode in ("alternate_pages_infeasible","missing_name_census_infeasible"):
                    limit=6
                    self.home += [{"id":pid,"name":f"B. Player{pid}"} for pid in (903,904,905)]
                    def profile_get(path,params,timeout):
                        result=self.profiles(path,params,timeout)
                        if mode=="alternate_pages_infeasible" and "league" not in params:
                            result["paging"]["total"]=3
                        return result
                elif mode=="initial_request_cap":
                    limit=2
                rows=[self.candidate(),self.candidate()]
                with patch("netrattler_kambi_builder_receipt.time.monotonic",
                           side_effect=lambda:clock[0]):
                    rows,stats=self.run_alias(profile_get,max_calls=limit,rows=rows,get=base_get)
                expected_requests={"success":5,"request_cap":3,"deadline":3,"elapsed_clamp":3,
                                   "remaining_pages_infeasible":4,"alternate_pages_infeasible":5,
                                   "missing_name_census_infeasible":5,"initial_request_cap":2}[mode]
                self.assertEqual(stats["requests"],expected_requests)
                self.assertEqual(stats["requests"],len(self.base_calls)+len(self.profile_calls))
                if mode=="success":
                    self.assertEqual(stats,{"resolved":2,"requests":5,"rejected":{},
                                            "official_full_name_alias":{"exact_full_name_resolved":2}})
                    self.assertTrue(all(r.get("quote_id") for r in rows))
                    continue
                reason={"elapsed_clamp":"deadline","alternate_pages_infeasible":"remaining_pages_infeasible",
                        "initial_request_cap":"request_cap"}.get(mode,mode)
                count=2 if mode=="initial_request_cap" else 1
                self.assertEqual(stats.pop("official_budget_rejected"),{reason:count})
                self.assertEqual(stats.pop("official_budget_elapsed_ms"),
                                 21000 if mode=="deadline" else 60000 if mode=="elapsed_clamp" else 0)
                legacy={"resolved":0,"requests":expected_requests}
                if mode=="initial_request_cap":
                    legacy.update(rejected={"official_squad_unavailable":2},
                                  official_lookup_rejected={"squad_budget_or_deadline":2})
                else:
                    legacy.update(rejected={"official_player_not_found":2},
                                  official_full_name_alias={"budget_or_deadline":2})
                    if mode in ("alternate_pages_infeasible","missing_name_census_infeasible"):
                        legacy["official_profile_enrichment"]={"current_squad_ids_absent_from_stats":3}
                    if mode=="alternate_pages_infeasible":
                        legacy["official_profile_enrichment"]["budget_or_deadline"]=1
                self.assertEqual(stats,legacy)
                self.assertTrue(all("quote_id" not in row for row in rows))

    def test_exact_full_name_by_native_current_squad_id_resolves_and_memoizes(self):
        rows,stats=self.run_alias(rows=[self.candidate(),self.candidate()])
        self.assertEqual(stats["resolved"],2)
        self.assertEqual(stats["requests"],5)
        self.assertEqual(stats["official_full_name_alias"],{"exact_full_name_resolved":2})
        self.assertEqual(len(self.profile_calls),2)
        self.assertTrue(all(r["player_id"]=="901" and r["player_team_id"]=="803" for r in rows))
        self.assertTrue(all(r["quote_id"]=="kambi:ub:101:102:103:104" for r in rows))
        for path,params,timeout in self.profile_calls:
            self.assertEqual(path,"/players")
            self.assertEqual((params["league"],params["season"],params["page"]),("39","2026",1))
            self.assertLessEqual(timeout,4)

    def test_both_current_squads_must_be_complete_unique_and_native(self):
        def make(mode):
            def get(path,params,timeout):
                body=self.profiles(path,params,timeout)
                if params["team"]=="802":
                    if mode=="missing":
                        body["response"]=[self.profile(999,"Other","Person",802)]
                    if mode=="collision":
                        body["response"]=[self.profile(902,"Sabah","Kerjota",802)]
                    if mode=="wrong-team":
                        body["response"]=[self.profile(902,"Boris","Petrov",803)]
                    if mode=="wrong-season":
                        body["response"][0]["statistics"][0]["league"]["season"]=2025
                    if mode=="initial":
                        body["response"][0]["player"]["firstname"]="B"
                    if mode=="echo":
                        body["parameters"]["team"]="999"
                    if mode=="duplicate":
                        body["response"]*=2;body["results"]=2
                    if mode=="partial":
                        body["paging"]["total"]=2
                    if mode=="error":
                        body["errors"]={"requests":"limit"}
                return body
            return get
        for mode in ("missing","collision","wrong-team","wrong-season","initial","echo","duplicate","partial","error"):
            with self.subTest(mode=mode):
                rows,stats=self.run_alias(make(mode))
                self.assertEqual(stats["resolved"],0)
                self.assertNotIn("quote_id",rows[0])
                self.assertEqual(stats["rejected"],{"official_player_not_found":1})
        self.away.append({"id":902,"name":"Other Person"})
        rows,stats=self.run_alias()
        self.assertEqual(stats["official_full_name_alias"],{"cross_squad_id_conflict":1})
        self.assertNotIn("quote_id",rows[0])

    def test_profile_name_field_reason_counts_one_real_lookup_not_88_memoized_rows(self):
        missing=object()
        for field in ("firstname","lastname"):
            for reason,value in (("missing",missing),("null",None),("nontext",{"invalid":1}),
                                 ("blank"," \t\n"),("insufficient_letters","A.")):
                with self.subTest(field=field,reason=reason):
                    self.base_calls.clear(); self.profile_calls.clear()
                    def get(path,params,timeout):
                        body=self.profiles(path,params,timeout)
                        person=body["response"][0]["player"]
                        if value is missing:
                            del person[field]
                        else:
                            person[field]=value
                        return body
                    rows,stats=self.run_alias(get,rows=[self.candidate() for _ in range(88)])
                    self.assertEqual(stats["requests"],5 if reason in ("missing","null") else 4)
                    self.assertEqual(len(self.base_calls),3)
                    self.assertEqual(len(self.profile_calls),2 if reason in ("missing","null") else 1)
                    self.assertEqual(stats["resolved"],0)
                    self.assertEqual(stats["rejected"],{"official_player_not_found":88})
                    self.assertEqual(stats["official_full_name_alias"],{"full_name_unproven":88})
                    self.assertEqual(stats["official_profile_name_rejected"],{field+"_"+reason:1})
                    self.assertTrue(all("quote_id" not in row for row in rows))

    def test_exact_profile_null_name_repair_and_memoization(self):
        calls=[]
        def get(path,params,timeout):
            if path=="/players/profiles":
                calls.append((dict(params),timeout))
                self.assertEqual(params,{"player":"902"})
                return self.envelope(path,params,[{"player":{"id":902,"firstname":"Boris","lastname":"Petrov"}}])
            body=self.profiles(path,params,timeout)
            if params["team"]=="802":
                body["response"][0]["player"]["firstname"]=None
            return body
        rows,stats=self.run_alias(get,rows=[self.candidate() for _ in range(88)])
        self.assertEqual(stats["requests"],6)
        self.assertEqual(stats["resolved"],88)
        self.assertEqual(len(calls),1)
        self.assertLessEqual(calls[0][1],4)
        self.assertEqual(stats["official_profile_name_rejected"],{"firstname_null":1})
        self.assertEqual(stats["official_profile_enrichment"],{"exact_native_id_name_resolved":1})
        self.assertTrue(all(r["player_id"]=="901" and r["quote_id"]=="kambi:ub:101:102:103:104" for r in rows))

    def test_exact_profile_enrichment_fail_closed(self):
        for mode in ("echo","identity","conflict","null","page","duplicate","errors","exception","ambiguous","budget"):
            with self.subTest(mode=mode):
                calls=[]
                def get(path,params,timeout):
                    if path=="/players/profiles":
                        calls.append(dict(params))
                        body=self.envelope(path,params,[{"player":{"id":902,"firstname":"Boris","lastname":"Petrov"}}])
                        person=body["response"][0]["player"]
                        if mode=="echo": body["parameters"]["player"]="999"
                        if mode=="identity": person["id"]=999
                        if mode=="conflict": person["lastname"]="Other"
                        if mode=="null": person["firstname"]=None
                        if mode=="page": body["paging"]["total"]=2
                        if mode=="duplicate": body["response"]*=2;body["results"]=2
                        if mode=="errors": body["errors"]={"requests":"limit"}
                        if mode=="exception": raise TimeoutError()
                        if mode=="ambiguous": person["firstname"]="Sabah";person["lastname"]="Kerjota"
                        return body
                    body=self.profiles(path,params,timeout)
                    if params["team"]=="802":
                        body["response"][0]["player"]["firstname"]=None
                        if mode=="ambiguous": body["response"][0]["player"]["lastname"]="Kerjota"
                    return body
                rows,stats=self.run_alias(get,max_calls=4 if mode=="budget" else 13)
                self.assertEqual(stats["resolved"],0)
                self.assertNotIn("quote_id",rows[0])
                self.assertEqual(len(calls),0 if mode=="budget" else 1)

    def test_no_exact_profile_lookup_without_complete_native_squad_or_season_proof(self):
        calls=[]
        def get(path,params,timeout):
            calls.append(path)
            body=self.profiles(path,params,timeout)
            body["response"][0]["player"]["firstname"]=None
            body["response"][0]["statistics"][0]["league"]["season"]=2025
            return body
        rows,stats=self.run_alias(get)
        self.assertEqual(stats["resolved"],0)
        self.assertEqual(calls,["/players"])

    def test_complete_paginated_profile_proof_and_budget_limit(self):
        self.home=[{"id":902+i,"name":f"B. Player{i}"} for i in range(21)]
        def get(path,params,timeout):
            self.profile_calls.append((path,dict(params),timeout))
            if params["team"]=="803":
                rows=[self.profile(901,"Sabah","Kerjota",803)]
                total=1
            else:
                all_rows=[self.profile(902+i,"Boris",f"Player{i}",802) for i in range(21)]
                page=params["page"]; rows=all_rows[(page-1)*20:page*20];total=2
            return self.envelope(path,params,rows,page=params["page"],total=total)
        rows,stats=self.run_alias(get)
        self.assertEqual(stats["requests"],6);self.assertEqual(stats["resolved"],1)
        rows,stats=self.run_alias(get,max_calls=5)
        self.assertEqual(stats["requests"],5);self.assertEqual(stats["resolved"],0)
        self.assertNotIn("quote_id",rows[0])
        self.assertEqual(stats["official_full_name_alias"],{"budget_or_deadline":1})

    def test_original_exact_path_first_and_no_alias_without_raw_squad_proof(self):
        self.home=[OTHER] # exact Boris Petrov
        exact=dict(ROW,player="Boris Petrov",**receipt(player="Boris Petrov",
                    outcome={**OUTCOME,"id":105,"participant":"Boris Petrov","eventParticipantId":999}))
        alias=self.candidate()
        def profiles(path,params,timeout):
            self.assertIn("quote_id",exact)
            return self.profiles(path,params,timeout)
        rows,stats=self.run_alias(profiles,rows=[alias,exact])
        self.assertEqual(stats["resolved"],2)
        self.profile_calls.clear()
        rows,stats=self.run_alias(get=api(fixtures=[self.fixture],home=self.home,away=self.away))
        self.assertEqual(stats["resolved"],0)
        self.assertEqual(stats["official_full_name_alias"],{"incomplete_fixture_or_squad_shape":1})
        self.assertEqual(self.profile_calls,[])

    def test_partial_raw_squad_and_abbreviated_bookmaker_name_never_alias(self):
        def bad(path,params):
            body=self.get(path,params)
            if path=="/players/squads":
                body["response"].append(None);body["results"]+=1
            return body
        rows,stats=self.run_alias(get=bad)
        self.assertEqual(stats["official_full_name_alias"],{"incomplete_fixture_or_squad_shape":1})
        self.assertEqual(self.profile_calls,[])
        name="Sa. Kerjota"
        row=dict(ROW,player=name,**receipt(player=name,outcome={**OUTCOME,"participant":name}))
        rows,stats=self.run_alias(rows=[row])
        self.assertEqual(stats["resolved"],0)
        self.assertEqual(stats["official_full_name_alias"],{"full_name_not_found":1})
        self.assertNotIn("quote_id",row)

    def test_live_prepare_callback_uses_existing_single_attempt_raw_proof(self):
        from unittest.mock import Mock
        tree=ast.parse(Path(__file__).with_name("btts_bot.py").read_text())
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=="_prepare_extra_prop_receipts")
        self.home.append({"id":903,"name":"C. Example"})
        def transport(path,params,timeout,**flags):
            self.assertEqual(flags,{"return_envelope":True,"single_attempt":True})
            self.assertLessEqual(timeout,4)
            if path=="/players/profiles":
                pid=params["player"]
                self.assertIn(pid,("902","903"))
                first,last=("Boris","Petrov") if pid=="902" else ("Charlie","Example")
                return self.envelope(path,params,[{"player":{"id":int(pid),"firstname":first,"lastname":last}}])
            if path=="/players":
                body=self.profiles(path,params,timeout)
                if params["team"]=="802":
                    body["response"][0]["player"]["firstname"]=None
                return body
            return self.get(path,params)
        # The actual callback doesn't pass now. Hold just the resolver's clock
        # at the synthetic observation time; no production transport.
        def attach(rows,**kwargs):
            return attach_kambi_receipts(rows,now=NOW,**kwargs)
        ns={"attach_kambi_receipts":attach,"same_club":same,"_af_request":Mock(side_effect=transport),"log":Mock()}
        exec(compile(ast.Module(body=[node],type_ignores=[]),"<actual callback>","exec"),ns)
        row=self.candidate()
        ns["_prepare_extra_prop_receipts"]([row])
        self.assertEqual(row["player_id"],"901")
        self.assertEqual(ns["_af_request"].call_count,7)


    def test_absent_stats_members_only_enrich_ambiguity_census(self):
        for mode in ("resolve", "collision", "target_missing", "conflict", "bad_echo", "budget", "deadline"):
            with self.subTest(mode=mode):
                self.home=[{"id":902,"name":"B. Petrov"},{"id":903,"name":"C. Example"}]
                self.away=[{"id":901,"name":"S. Kerjota"}]
                if mode=="target_missing":
                    self.away.append({"id":904,"name":"D. Other"})
                if mode=="conflict":
                    self.home[1]["lastname"]="Conflict"
                calls=[]
                def get(path,params,timeout):
                    if path=="/players/profiles":
                        calls.append(params["player"])
                        pid=int(params["player"])
                        first,last=("Sabah","Kerjota") if mode=="collision" or pid==901 else ("Charlie","Example")
                        body=self.envelope(path,params,[{"player":{"id":pid,"firstname":first,"lastname":last}}])
                        if mode=="bad_echo":
                            body["parameters"]["player"]="999"
                        if mode=="deadline":
                            raise TimeoutError()
                        return body
                    body=self.profiles(path,params,timeout)
                    if mode=="target_missing" and params["team"]=="803":
                        body["response"]=[self.profile(904,"David","Other",803)]
                    return body
                rows,stats=self.run_alias(get,max_calls=4 if mode=="budget" else 13,
                                          rows=[self.candidate() for _ in range(88)])
                self.assertLessEqual(stats["requests"],13)
                self.assertEqual(stats["official_profile_enrichment"]["current_squad_ids_absent_from_stats"],
                                 2 if mode=="target_missing" else 1)
                if mode=="resolve":
                    self.assertEqual(stats["resolved"],88)
                    self.assertEqual(calls,["903"])
                    self.assertEqual(stats["requests"],6)
                    self.assertTrue(all(r["player_id"]=="901" for r in rows))
                else:
                    self.assertEqual(stats["resolved"],0)
                    self.assertTrue(all("quote_id" not in r for r in rows))
                    if mode in ("collision","target_missing"):
                        self.assertEqual(stats["official_full_name_alias"],
                                         {"full_name_ambiguous" if mode=="collision" else "target_season_stats_unproven":88})
                    if mode=="budget":
                        self.assertEqual(calls,[])
                    else:
                        self.assertEqual(len(calls),2 if mode=="target_missing" else 1)

    def test_budgeted_team_season_names_only_after_original_roster_shortfall(self):
        for mode in ("resolve", "collision", "target_missing", "conflict", "bad_echo",
                     "wrong_team", "wrong_season", "duplicate", "empty", "partial",
                     "error", "exception", "budget", "no_coverage", "null_remaining", "partial_conflict"):
            with self.subTest(mode=mode):
                self.base_calls.clear()
                self.home=[{"id":902+i,"name":f"B. Player{i}"} for i in range(29)]
                self.away=[{"id":901,"name":"S. Kerjota"}]
                original=[self.profile(902+i,"Boris",f"Player{i}",802) for i in range(21)]
                original[0]["player"]["firstname"]=None
                original[1]["player"]["firstname"]=None
                alternate=[self.profile(902+i,"Boris",f"Player{i}",802) for i in range(29)]
                for entry in alternate:
                    entry["statistics"][0]["league"]["id"]=40
                if mode=="collision":
                    alternate[-1]["player"].update(firstname="Sabah",lastname="Kerjota")
                if mode=="target_missing":
                    alternate[-1]["player"].update(firstname="Sabah",lastname="Kerjota")
                    self.away=[{"id":901,"name":"A. Other"}]
                if mode=="conflict":
                    alternate[0]["player"]["lastname"]="Changed"
                if mode=="wrong_team":
                    alternate[-1]["statistics"][0]["team"]["id"]=803
                if mode=="wrong_season":
                    alternate[-1]["statistics"][0]["league"]["season"]=2025
                if mode=="duplicate":
                    alternate[-1]=deepcopy(alternate[0])
                if mode=="no_coverage":
                    alternate=alternate[:21]
                if mode in ("null_remaining","partial_conflict"):
                    alternate[-1]["player"]["firstname"]=None
                    if mode=="partial_conflict":
                        alternate[-1]["player"]["lastname"]="Changed"
                seen=[]
                def get(path,params,timeout):
                    seen.append((path,dict(params)))
                    self.assertLessEqual(timeout,4)
                    if path=="/players/profiles":
                        pid=int(params["player"])
                        return self.envelope(path,params,[{"player":{"id":pid,"firstname":"Boris","lastname":f"Player{pid-902}"}}])
                    page=params["page"]
                    if params["team"]=="803":
                        self.assertIn("league",params)
                        person=self.profile(901,"Alan","Other",803) if mode=="target_missing" else self.profile(901,"Sabah","Kerjota",803)
                        return self.envelope(path,params,[person],page=page)
                    is_alt="league" not in params
                    data=alternate if is_alt else original
                    total=(len(data)+19)//20
                    body=self.envelope(path,params,data[(page-1)*20:page*20],page=page,total=total)
                    if is_alt:
                        if mode=="bad_echo": body["parameters"]["league"]="39"
                        if mode=="partial" and page==2: body["paging"]["total"]=3
                        if mode=="empty" and page==2: body["response"]=[];body["results"]=0
                        if mode=="error": body["errors"]={"requests":"limit"}
                        if mode=="exception": raise TimeoutError()
                    return body
                rows=[self.candidate() for _ in range(88)]
                if mode=="resolve":
                    from unittest.mock import Mock
                    tree=ast.parse(Path(__file__).with_name("btts_bot.py").read_text())
                    node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=="_prepare_extra_prop_receipts")
                    def transport(path,params,timeout,**flags):
                        self.assertEqual(flags,{"return_envelope":True,"single_attempt":True})
                        return get(path,params,timeout) if path=="/players" else self.get(path,params)
                    results=[]
                    def attach(rows,**kwargs):
                        stats=attach_kambi_receipts(rows,now=NOW,**kwargs)
                        results.append(stats)
                        return stats
                    ns={"attach_kambi_receipts":attach,"same_club":same,"_af_request":Mock(side_effect=transport),"log":Mock()}
                    exec(compile(ast.Module(body=[node],type_ignores=[]),"<actual callback>","exec"),ns)
                    ns["_prepare_extra_prop_receipts"](rows)
                    self.assertEqual(len(results),1)
                    stats=results[0]
                    self.assertEqual(ns["_af_request"].call_count,8)
                else:
                    rows,stats=self.run_alias(get,max_calls=5 if mode=="budget" else 13,rows=rows)
                self.assertLessEqual(stats["requests"],13)
                self.assertEqual(stats["requests"],len(self.base_calls)+len(seen))
                self.assertEqual(stats["official_profile_name_rejected"],{"firstname_null":2})
                self.assertEqual(stats["official_profile_enrichment"]["current_squad_ids_absent_from_stats"],8)
                if mode in ("resolve","null_remaining"):
                    self.assertEqual(stats["resolved"],88)
                    self.assertEqual(stats["requests"],8 if mode=="resolve" else 9)
                    self.assertTrue(all(r["player_id"]=="901" for r in rows))
                    self.assertEqual(stats["official_profile_enrichment"]["team_season_name_resolved"],
                                     10 if mode=="resolve" else 9)
                else:
                    self.assertEqual(stats["resolved"],0)
                    self.assertTrue(all("quote_id" not in r for r in rows))
                    if mode=="target_missing":
                        self.assertEqual(stats["official_full_name_alias"],{"target_season_stats_unproven":88})
                    if mode=="collision":
                        self.assertEqual(stats["official_full_name_alias"],{"full_name_ambiguous":88})
                if mode=="budget":
                    self.assertFalse(any("league" not in params for _,params in seen))
                if mode in ("bad_echo","error","exception"):
                    self.assertEqual(sum("league" not in params for _,params in seen),1)

    def test_native_conflict_gate_still_prevents_all_profile_lookups(self):
        rows=[self.candidate(),dict(ROW,player="Boris Petrov",**receipt(player="Boris Petrov",
            outcome={**OUTCOME,"id":105,"participant":"Boris Petrov"}))]
        rows,stats=self.run_alias(rows=rows)
        self.assertEqual(stats["resolved"],0)
        self.assertEqual(stats["requests"],0)
        self.assertEqual(self.profile_calls,[])


class OfficialEnvelopeRequest(unittest.TestCase):
    def helper(self,transport,cap=13):
        from unittest.mock import Mock
        tree=ast.parse(Path(__file__).with_name("btts_bot.py").read_text())
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_af_request")
        ns=dict(requests=SimpleNamespace(get=transport),log=Mock(),API_FOOTBALL_KEYS=["key1","key2"],
                APIFOOTBALL_CALL_COUNTER=0,APIFOOTBALL_QUOTA_EXHAUSTED=False,APIFOOTBALL_KEY_OFFSET=0,
                APIFOOTBALL_DEAD_KEYS=set(),APIFOOTBALL_MAX_CALLS_PER_RUN=cap,_AF_MAX_FREE_SEASON=0,
                _AF_RECEIPT_SOURCE_STOPPED=False,_AF_RECEIPT_RESERVE_WARNED=False)
        exec(compile(ast.Module(body=[fn],type_ignores=[]),"<actual helper>","exec"),ns)
        return ns["_af_request"],ns

    def test_raw_success_legacy_list_and_actual_transport_budget(self):
        from unittest.mock import Mock
        payload={"response":[{}],"results":1,"parameters":{"team":"1"},"errors":[]}
        good=Mock(ok=True,status_code=200,headers={},json=lambda:payload)
        transport=Mock(return_value=good); fn,ns=self.helper(transport,cap=2)
        self.assertEqual(fn("/players",{}),[{}]) # legacy contract
        self.assertEqual(fn("/players",{},return_envelope=True),payload)
        self.assertIsNone(fn("/players",{},return_envelope=True))
        self.assertEqual(transport.call_count,2)
        self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"],2)
        self.assertFalse(transport.call_args.kwargs["allow_redirects"])

    def test_generic_stats_cannot_spend_reserved_native_builder_receipts(self):
        from unittest.mock import Mock
        payload = {"response": [{"fixture": {"id": 801}}], "results": 1,
                   "parameters": {"date": "2027-01-02"}, "errors": []}
        transport = Mock(return_value=Mock(ok=True, status_code=200,
                                           headers={}, json=lambda: payload))
        fn, ns = self.helper(transport, cap=100)
        # 100 calls per run remain the hard maximum. At default configuration
        # the first 88 serve legacy team/stat lookup; the final 12 are for
        # exact fixture/player identity needed for actual bookmaker receipts.
        for _ in range(88):
            self.assertEqual(fn("/teams", {"search": "Club"}), payload["response"])
        self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"], 88)
        self.assertIsNone(fn("/teams", {"search": "Club"}))
        self.assertFalse(ns["APIFOOTBALL_QUOTA_EXHAUSTED"])
        self.assertTrue(ns["_AF_RECEIPT_RESERVE_WARNED"])
        self.assertEqual(transport.call_count, 88)
        for _ in range(12):
            self.assertEqual(fn("/fixtures", {"date": "2027-01-02"},
                                return_envelope=True), payload)
        self.assertEqual(transport.call_count, 100)
        self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"], 100)
        self.assertIsNone(fn("/players/squads", {"team": "101"},
                             return_envelope=True))
        self.assertEqual(transport.call_count, 100)
        self.assertTrue(ns["APIFOOTBALL_QUOTA_EXHAUSTED"])
        self.assertEqual(ns["log"].call_count, 101)  # 100 successes + one reservation + hard cap

    def test_small_caps_do_not_starve_existing_fixture_callbacks(self):
        from unittest.mock import Mock
        payload = {"response": [{}], "errors": []}
        transport = Mock(return_value=Mock(ok=True, status_code=200, headers={},
                                           json=lambda: payload))
        fn, ns = self.helper(transport, cap=2)
        self.assertEqual(fn("/teams", {}), [{}])
        self.assertEqual(fn("/fixtures", {}, return_envelope=True), payload)
        self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"], 2)
        transport.assert_called()

    def test_receipt_denial_stops_following_strict_callbacks_but_legacy_unchanged(self):
        from unittest.mock import Mock
        payload={"response":[{}],"errors":[]}
        for status in (401,402,403,429):
            with self.subTest(status=status):
                bad=Mock(ok=False,status_code=status,headers={})
                good=Mock(ok=True,status_code=200,headers={},json=lambda:payload)
                transport=Mock(side_effect=[bad,good]);fn,ns=self.helper(transport)
                self.assertIsNone(fn("/players",{},return_envelope=True,single_attempt=True))
                self.assertIsNone(fn("/players/squads",{},return_envelope=True,single_attempt=True))
                transport.assert_called_once()
                self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"],1)
                self.assertTrue(ns["_AF_RECEIPT_SOURCE_STOPPED"])
                if status==429:
                    self.assertIn(0,ns["APIFOOTBALL_DEAD_KEYS"])
                self.assertEqual(fn("/fixtures",{}),[{}]) # unrelated legacy unchanged
                self.assertEqual(transport.call_count,2)
        # HTTP 200 provider-declared quota/access failure is also sticky.
        transport=Mock(return_value=Mock(ok=True,status_code=200,headers={},
            json=lambda:{"errors":{"requests":"quota exceeded"},"response":[]}))
        fn,ns=self.helper(transport)
        self.assertIsNone(fn("/players",{},return_envelope=True))
        self.assertIsNone(fn("/players/squads",{},return_envelope=True))
        transport.assert_called_once()

    def test_strict_denial_or_timeout_has_one_counted_attempt_no_key_retry(self):
        from unittest.mock import Mock
        for failure in (Mock(ok=False,status_code=429,headers={}),TimeoutError("secret payload")):
            with self.subTest(failure=type(failure).__name__):
                transport=Mock(side_effect=[failure,Mock()]);fn,ns=self.helper(transport)
                self.assertIsNone(fn("/players",{},return_envelope=True,single_attempt=True))
                transport.assert_called_once()
                self.assertEqual(ns["APIFOOTBALL_CALL_COUNTER"],1)
        # Original fixture/squad callbacks use same strict envelope mode;
        # a denied response with text cannot become a verified profile.
        transport=Mock(return_value=Mock(ok=False,status_code=403,headers={},text="secret payload"))
        fn,ns=self.helper(transport)
        self.assertIsNone(fn("/fixtures",{},return_envelope=True,single_attempt=True))
        self.assertNotIn("secret payload",str(ns["log"].call_args_list))

if __name__ == "__main__":
    unittest.main()
