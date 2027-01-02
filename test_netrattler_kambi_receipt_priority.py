"""Offline Kambi receipt allocation; synthetic fixtures, no network or tips."""
import copy
import unittest
from collections import defaultdict

from netrattler_prop_sources import _prioritized_kambi_receipt_rows
from netrattler_kambi_builder_receipt import attach_kambi_receipts


def make_fixture(i, count, prefix, day="2027-01-02", *, home=None, away=None):
    home = home or f"Home {i}"
    away = away or f"Away {i}"
    start = f"{day}T15:00:00+00:00"
    fid, hid, aid = str(100 + i), str(200 + i * 2), str(201 + i * 2)
    fixture = {"fixture": {"id": fid, "date": start, "status": {"short": "NS"}},
               "teams": {"home": {"id": hid, "name": home}, "away": {"id": aid, "name": away}}}
    native = {"fixture_id": fid, "home_id": hid, "away_id": aid}
    squads = {hid: [], aid: [{"id": 900000 + i, "name": f"Unquoted {i}"}]}
    candidates = {}
    for n in range(count):
        player = f"{prefix} Player {i:02d}{n:02d}"
        pid, offer, outcome = str(10000 + i * 100 + n), str(30000 + i * 100 + n), str(60000 + i * 100 + n)
        squads[hid].append({"id": pid, "name": player})
        row = {"source": "kambi_ub", "match": f"{home} vs {away}", "player": player,
               "market": "Player shots on target", "category": "sot", "line": 0.5, "odds": 2.6,
               "_kambi_target": {"kickoff": start, "native": native.copy()},
               "_kambi_observation": {"event_id": str(1000+i), "brand": "ub", "home": home, "away": away,
                   "kickoff": start, "offer_id": offer, "outcome_id": outcome,
                   "participant_id": pid, "observed_at": "2027-01-02T12:00:00Z",
                   "changed_at": "2027-01-02T11:59:00Z", "player": player,
                   "market": "Player shots on target", "category": "sot", "line": 0.5, "odds": 2.6}}
        candidates[(player.casefold(), row["match"].casefold(), "sot", 0.5)] = [row]
    return fixture, squads, candidates


def records(parts):
    fixtures, squads, eligible = defaultdict(list), {}, {}
    for fixture, members, candidates in parts:
        fixtures[fixture["fixture"]["date"][:10]].append(fixture)
        squads.update(members)
        eligible.update(candidates)
    return fixtures, squads, eligible


def run(parts, order, cap=12):
    fixtures, squads, eligible = records(copy.deepcopy(parts))
    calls = []
    def get(path, params):
        calls.append((path, params.copy()))
        if path == "/fixtures":
            return fixtures[params["date"]]
        tid = params["team"]
        return [{"team": {"id": tid}, "players": squads[tid]}]
    rows = order(eligible)
    stats = attach_kambi_receipts(rows, get=get, same_club=lambda a, b: a == b,
                                  now="2027-01-02T12:05:00Z", max_calls=cap)
    return stats, calls, rows


class KambiReceiptAllocation(unittest.TestCase):
    def test_dense_groups_win_under_same_12_call_budget(self):
        parts = [make_fixture(i, 2, "A") for i in range(5)] + [
                 make_fixture(i, 15, "Z") for i in range(5, 8)]
        old = lambda eligible: [r for key in sorted(eligible) for r in eligible[key]]
        before, before_calls, before_rows = run(parts, old)
        after, after_calls, after_rows = run(parts, _prioritized_kambi_receipt_rows)
        self.assertEqual((before["resolved"], after["resolved"]), (10, 49))
        self.assertEqual(len(before_calls), len(after_calls))
        self.assertEqual(len(after_calls), 12)
        self.assertEqual(len(before_rows), len(after_rows))
        self.assertEqual(after["requests"], 12)
        self.assertEqual({r["fixture_id"] for r in after_rows if r.get("quote_id")}, {"100", "101", "105", "106", "107"})

    def test_duplicate_brand_rows_do_not_inflate_distinct_leg_priority(self):
        fixture, squads, sparse = make_fixture(0, 1, "A")
        dense_part = make_fixture(1, 2, "Z")
        first = next(iter(sparse.values()))
        for i in range(20):
            dup = copy.deepcopy(first[0])
            dup["source"] = f"kambi_brand{i}"
            dup["_kambi_observation"]["brand"] = f"brand{i}"
            first.append(dup)
        _, _, eligible = records([(fixture, squads, sparse), dense_part])
        ordered = _prioritized_kambi_receipt_rows(eligible)
        self.assertEqual(ordered[0]["match"], "Home 1 vs Away 1")
        self.assertEqual(sorted(map(id, ordered)), sorted(id(r) for rows in eligible.values() for r in rows))

    def test_mixed_dates_and_native_fixture_ids_never_splice(self):
        parts = [
            make_fixture(0, 2, "Z", home="Shared Home", away="Shared Away"),
            make_fixture(1, 3, "A", day="2027-01-03", home="Shared Home", away="Shared Away"),
        ]
        stats, calls, rows = run(parts, _prioritized_kambi_receipt_rows)
        self.assertEqual(stats["resolved"], 5)
        self.assertEqual(len(calls), 6)
        self.assertEqual({p["date"] for path, p in calls if path == "/fixtures"}, {"2027-01-02","2027-01-03"})
        self.assertTrue(all(r["fixture_id"] == r["_kambi_target"]["native"]["fixture_id"] for r in rows))
        self.assertTrue(all(r["player_team_id"] == r["_kambi_target"]["native"]["home_id"] for r in rows))

    def test_ordered_club_native_identity_and_kickoff_conflict_still_blocked(self):
        parts = [make_fixture(0, 3, "A")]
        candidates = list(parts[0][2].values())
        candidates[0][0]["match"] = "Away 0 vs Home 0"
        candidates[1][0]["_kambi_target"]["native"]["fixture_id"] = "999"
        candidates[2][0]["_kambi_target"]["kickoff"] = "2027-01-02T15:01:00Z"
        stats, _, rows = run(parts, _prioritized_kambi_receipt_rows)
        self.assertEqual(stats["resolved"], 0)
        self.assertEqual(stats["rejected"], {"ordered_club_mismatch": 1,
                         "requested_fixture_kickoff_mismatch": 1,
                         "requested_fixture_native_identity_mismatch": 1})
        self.assertTrue(all("quote_id" not in r for r in rows))

    def test_native_conflicts_are_scanned_across_all_fixture_groups(self):
        parts = [make_fixture(0, 1, "A"), make_fixture(1, 2, "Z")]
        first = next(iter(parts[0][2].values()))[0]
        second = next(iter(parts[1][2].values()))[0]
        for key in ("event_id", "offer_id", "outcome_id"):
            second["_kambi_observation"][key] = first["_kambi_observation"][key]
        stats, _, rows = run(parts, _prioritized_kambi_receipt_rows)
        self.assertEqual(stats["resolved"], 1)
        self.assertEqual(stats["rejected"]["conflicting_native_identity"], 2)
        self.assertEqual(stats["native_conflict_rejected"]["outcome_identity_changed"], 2)
        self.assertEqual(sum("quote_id" in r for r in rows), 1)

    def test_exact_native_target_distinct_from_same_display_and_kickoff(self):
        _, _, a = make_fixture(0, 2, "A", home="Shared Home", away="Shared Away")
        _, _, b = make_fixture(1, 3, "Z", home="Shared Home", away="Shared Away")
        ordered = _prioritized_kambi_receipt_rows({**a, **b})
        self.assertEqual([r["_kambi_target"]["native"]["fixture_id"] for r in ordered],
                         ["101", "101", "101", "100", "100"])

    def test_no_native_context_does_not_create_native_mapping(self):
        _, _, a = make_fixture(0, 2, "A")
        for rows in a.values():
            rows[0]["_kambi_target"].pop("native")
        ordered = _prioritized_kambi_receipt_rows(a)
        self.assertTrue(all("native" not in r["_kambi_target"] and "fixture_id" not in r for r in ordered))

    def test_actual_collector_prioritizes_dense_groups_and_preserves_all_candidates(self):
        import os
        from unittest.mock import patch
        import netrattler_prop_sources as sources

        parts = [make_fixture(i, 2, "A") for i in range(5)] + [
                 make_fixture(i, 15, "Z") for i in range(5, 8)]
        fixtures, squads, eligible = records(copy.deepcopy(parts))
        rows_by_match = defaultdict(list)
        for values in eligible.values():
            for row in values:
                rows_by_match[row["match"]].append(row)
        requested = []
        for fs in fixtures.values():
            for f in fs:
                requested.append({"home": f["teams"]["home"]["name"], "away": f["teams"]["away"]["name"],
                                  "source": "api-football", "kickoff": f["fixture"]["date"],
                                  "fixture_id": f["fixture"]["id"], "home_id": f["teams"]["home"]["id"],
                                  "away_id": f["teams"]["away"]["id"]})
        calls = []
        def get(path, params):
            calls.append((path, params.copy()))
            if path == "/fixtures":
                return fixtures[params["date"]]
            tid = params["team"]
            return [{"team": {"id": tid}, "players": squads[tid]}]

        stats = []
        def prepare(rows):
            stats.append(attach_kambi_receipts(rows, get=get, same_club=lambda a,b: a == b,
                                           now="2027-01-02T12:05:00Z", max_calls=12))
        with patch.dict(os.environ, {"NETRATTLER_PROP_WORKERS": "1"}, clear=True), \
             patch.object(sources, "_KAMBI_BRANDS", ["ub"]), \
             patch.object(sources, "_get_json", side_effect=AssertionError("network forbidden")), \
             patch.object(sources, "fetch_kambi_player_props", side_effect=lambda h,a,**kw: copy.deepcopy(rows_by_match[f"{h} vs {a}"])), \
             patch.object(sources, "fetch_1xbet_player_props", return_value=[]), \
             patch.object(sources, "fetch_oddspedia_player_props", return_value=[]), \
             patch("netrattler_transfermarkt_props.is_international_match", return_value=False), \
             patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            result = sources.collect_extra_player_props(requested, prepare_receipts=prepare)
        self.assertEqual(len(result), 55)
        self.assertEqual(stats[0]["requests"], 12)
        self.assertEqual(stats[0]["resolved"], 49)
        self.assertEqual(sum("quote_id" in r for r in result), 49)
        self.assertTrue(all("_kambi_observation" not in r and "_kambi_target" not in r for r in result))


if __name__ == "__main__":
    unittest.main()
