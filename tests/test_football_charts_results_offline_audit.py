"""Offline audit for Football Charts results JSON exports.

Data by football-charts.com. Free-tier exports are personal/research use only,
no raw redistribution. This tool never fetches, imports or settles records.
Source-local IDs are not cross-provider IDs. get_results advertises finished
matches, but an absent per-row status must never become verified finality.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re
import sys
import unittest
from urllib.parse import urlsplit


SCORE = re.compile(r"[0-9]+:[0-9]+", re.ASCII)
FINAL_STATUS = "ft"  # documented on get_match, not on get_results
UTC_OFFSET = re.compile(r"T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


def parse_score(value):
    if not isinstance(value, str) or len(value) > 21 or not SCORE.fullmatch(value):
        return None
    return tuple(map(int, value.split(":")))


def parse_time(value):
    if not isinstance(value, str) or not UTC_OFFSET.search(value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def text_field(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def declared_reference_provenance(payload, finished_results_reference):
    """Caller attests that input came from documented finished-results endpoint.

    Metadata shape is checked; this is not cryptographic provenance. A source
    URL is a league page link, not proof of endpoint delivery. Never settle.
    """
    if not finished_results_reference or payload.get("attribution") != "Data by football-charts.com":
        return False
    source = payload.get("source_url")
    if not isinstance(source, str):
        return False
    try:
        url = urlsplit(source)
        return (url.scheme == "https" and url.netloc == "www.football-charts.com"
                and bool(re.fullmatch(r"/leagues/[a-z0-9-]+/[a-z0-9-]+/?", url.path)))
    except ValueError:
        return False


def inspect_export(payload, *, finished_results_reference=False):
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise ValueError("Expected object with matches list")
    rows = payload["matches"]
    if not text_field(payload.get("league")) or not text_field(payload.get("season")):
        raise ValueError("Missing source league or season")
    if type(payload.get("count")) is not int or payload["count"] != len(rows):
        raise ValueError("Count mismatch")
    reference_provenance = declared_reference_provenance(payload, finished_results_reference)
    ids = Counter()
    fixtures = Counter()
    staged = []
    for row in rows:
        flags = set()
        if not isinstance(row, dict):
            staged.append((None, None, False, {"invalid_row"}))
            continue
        native_id = row.get("id")
        if type(native_id) is not int or native_id <= 0:
            flags.add("invalid_native_id")
            native_id = None
        else:
            ids[native_id] += 1
        home, away = row.get("homeTeam"), row.get("awayTeam")
        when = parse_time(row.get("kickoff_utc"))
        if when is None:
            flags.add("missing_or_invalid_offset_kickoff")
        teams_valid = text_field(home) and text_field(away) and home.casefold() != away.casefold()
        if not teams_valid:
            flags.add("invalid_ordered_teams")
        fixture = (when, home, away) if when is not None and teams_valid else None
        if fixture is not None:
            fixtures[fixture] += 1
        ft, ht = parse_score(row.get("score")), parse_score(row.get("ht_result"))
        if ft is None:
            flags.add("invalid_or_unusual_ft")
        if ht is None:
            flags.add("invalid_or_missing_ht")
        if ft is not None and ht is not None and any(h > f for h, f in zip(ht, ft)):
            flags.add("ht_exceeds_ft")
        # No conversion/inference of extra time, shootout or abandoned score.
        # The get_results endpoint claims finished results as a collection,
        # not row-level proof. An explicit documented match_status is required.
        if row.get("match_status") != FINAL_STATUS:
            flags.add("unverified_final_status")
        reference_status = "match_status" not in row or row.get("match_status") == FINAL_STATUS
        staged.append((native_id, fixture, reference_status, flags))
    counts = Counter()
    shape_ok = verified_final = reference_eligible = 0
    for native_id, fixture, reference_status, flags in staged:
        if native_id is not None and ids[native_id] > 1:
            flags.add("duplicate_native_id")
        if fixture is not None and fixtures[fixture] > 1:
            flags.add("duplicate_ordered_fixture")
        if fixture is not None:
            when, home, away = fixture
            if (when, away, home) in fixtures:
                flags.add("reversed_fixture_conflict")
        counts.update(flags)
        if not flags.difference({"unverified_final_status"}):
            shape_ok += 1
            if reference_provenance and reference_status:
                reference_eligible += 1
        if not flags:
            verified_final += 1
    return {"attribution": "Data by football-charts.com", "records": len(rows),
            "structurally_valid": shape_ok, "explicit_final_and_valid": verified_final,
            "declared_reference_provenance": reference_provenance,
            "historical_reference_eligible": reference_eligible,
            "quarantined": len(rows) - verified_final, "flag_counts": dict(sorted(counts.items())),
            "passed": bool(rows) and verified_final == len(rows),
            "production_authorized": False, "cross_provider_identity_verified": False}


class OfflineTests(unittest.TestCase):
    def row(self, **kw):
        base = dict(id=1, kickoff_utc="2026-01-01T12:00:00Z", homeTeam="Synthetic A",
                    awayTeam="Synthetic B", score="2:1", ht_result="1:0", match_status="ft")
        base.update(kw)
        return base

    def audit(self, *rows):
        return inspect_export(dict(league="synthetic", season="2026", count=len(rows), matches=list(rows)))

    def test_valid_shape_not_production_authorized(self):
        result = self.audit(self.row())
        self.assertTrue(result["passed"])
        self.assertFalse(result["production_authorized"])

    def test_missing_final_not_inferred_from_scores(self):
        row = self.row()
        del row["match_status"]
        result = self.audit(row)
        self.assertEqual(result["structurally_valid"], 1)
        self.assertEqual(result["quarantined"], 1)
        self.assertFalse(result["passed"])

    def test_invalid_status(self):
        for status in ("postponed", "cancelled", "aet", "penalties", "FT", None):
            self.assertFalse(self.audit(self.row(match_status=status))["passed"])

    def test_score_rejects_invalid_or_unusual(self):
        for score in ("2:1 (4:3)", "-1:0", "2-1", "2: 1", "2:1\n", False, None):
            self.assertFalse(self.audit(self.row(score=score))["passed"])

    def test_missing_or_impossible_ht(self):
        for ht in (None, "3:0", "1:2"):
            self.assertFalse(self.audit(self.row(ht_result=ht))["passed"])

    def test_duplicate_ids_poison_both(self):
        result = self.audit(self.row(), self.row(kickoff_utc="2026-01-02T12:00:00Z"))
        self.assertEqual(result["flag_counts"]["duplicate_native_id"], 2)
        self.assertEqual(result["quarantined"], 2)

    def test_duplicate_fixture_poison_both(self):
        result = self.audit(self.row(), self.row(id=2, kickoff_utc="2026-01-01T13:00:00+01:00"))
        self.assertEqual(result["flag_counts"]["duplicate_ordered_fixture"], 2)

    def test_reversed_teams_conflict(self):
        result = self.audit(self.row(), self.row(id=2, homeTeam="Synthetic B", awayTeam="Synthetic A"))
        self.assertEqual(result["flag_counts"]["reversed_fixture_conflict"], 2)

    def test_native_id_not_guessed(self):
        for native_id in (None, True, "1", -1, 0):
            self.assertFalse(self.audit(self.row(id=native_id))["passed"])

    def test_teams_required_and_distinct(self):
        for away in ("", "Synthetic A", "synthetic a", None, " Synthetic B"):
            self.assertFalse(self.audit(self.row(awayTeam=away))["passed"])

    def test_timezone_required(self):
        for value in (None, "2026-01-01T12:00:00", "2026-02-31T12:00:00Z", "2026-01-01"):
            self.assertFalse(self.audit(self.row(kickoff_utc=value))["passed"])

    def test_reference_scope_not_settlement(self):
        row = self.row()
        del row["match_status"]
        payload = dict(league="synthetic", season="2026", count=1, matches=[row],
                       attribution="Data by football-charts.com",
                       source_url="https://www.football-charts.com/leagues/synthetic/league")
        result = inspect_export(payload, finished_results_reference=True)
        self.assertEqual(result["historical_reference_eligible"], 1)
        self.assertEqual(result["explicit_final_and_valid"], 0)
        self.assertFalse(result["passed"])
        self.assertEqual(inspect_export(payload)["historical_reference_eligible"], 0)
        for status in ("scheduled", "aet", None):
            row["match_status"] = status
            self.assertEqual(inspect_export(payload, finished_results_reference=True)
                             ["historical_reference_eligible"], 0)
        del row["match_status"]
        row["score"] = "1:1 (4:3)"
        self.assertEqual(inspect_export(payload, finished_results_reference=True)
                         ["historical_reference_eligible"], 0)

    def test_reference_rejects_unverified_metadata(self):
        payload = dict(league="synthetic", season="2026", count=1, matches=[self.row()],
                       attribution="Data by football-charts.com",
                       source_url="https://www.football-charts.com.evil.invalid/leagues/fake/league")
        self.assertEqual(inspect_export(payload, finished_results_reference=True)
                         ["historical_reference_eligible"], 0)
        payload["source_url"] = "https://www.football-charts.com/leagues/synthetic/league"
        del payload["attribution"]
        self.assertEqual(inspect_export(payload, finished_results_reference=True)
                         ["historical_reference_eligible"], 0)

    def test_count_and_empty(self):
        with self.assertRaises(ValueError):
            inspect_export(dict(league="x", season="2026", count=1, matches=[]))
        self.assertFalse(self.audit()["passed"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", help="Local export JSON; - for stdin")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--finished-results-reference", action="store_true",
                        help="Attest input is an official finished-results export for reference only")
    args = parser.parse_args()
    if args.selftest:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(OfflineTests)
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    if args.path == "-":
        result = inspect_export(json.load(sys.stdin), finished_results_reference=args.finished_results_reference)
    elif args.path:
        with open(args.path, encoding="utf-8") as file:
            result = inspect_export(json.load(file), finished_results_reference=args.finished_results_reference)
    else:
        parser.error("provide a local JSON path, -, or --selftest")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
