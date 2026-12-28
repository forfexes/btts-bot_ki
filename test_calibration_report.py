import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import requests
import netrattler_calibration_report as cr


def test_summarize_detects_overconfident_model():
    rows = [{"probability": 70, "odds": 2.0, "status": "win" if i < 5 else "loss"} for i in range(10)]
    s = cr.summarize(cr.points(rows))
    assert s["n"] == 10 and s["model"] == 70.0 and s["real"] == 50.0
    assert s["best_model_weight"] == 0.0 and s["brier_market"] < s["brier_model"]


def test_ignores_bad_rows():
    assert cr.points([{"probability": None, "odds": 2, "status": "win"}, {"probability": 60, "odds": 1.0, "status": "win"},
                      {"probability": 60, "odds": 2, "status": "pending"}]) == []


class CalibrationIntegrityTests(unittest.TestCase):
    row = {"probability": 60, "odds": 2.0, "status": "win"}
    secret = "http://private.example/secret"

    def setUp(self):
        market_patch = patch.object(cr, "MARKETS", ("btts",))
        get_patch = patch.object(cr.requests, "get")
        post_patch = patch.object(cr.requests, "post")
        for patcher in (market_patch, get_patch, post_patch):
            self.addCleanup(patcher.stop)
        market_patch.start()
        self.get = get_patch.start()
        self.post = post_patch.start()
        self.stdout = io.StringIO()

    def response(self, rows=None, ok=True, decode_error=False):
        r = Mock(ok=ok)
        if decode_error:
            r.json.side_effect = ValueError(self.secret)
        else:
            r.json.return_value = rows
        return r

    def rejected(self, pages, expected_offset):
        self.get.side_effect = pages
        with contextlib.redirect_stdout(self.stdout):
            with self.assertRaises(RuntimeError) as cm:
                cr.main()
        self.assertIn(f"offset={expected_offset}", str(cm.exception))
        self.assertNotIn(self.secret, str(cm.exception))
        self.assertEqual("", self.stdout.getvalue())
        self.post.assert_not_called()

    def test_failed_first_page(self):
        self.rejected([self.response(ok=False)], 0)

    def test_failed_second_page(self):
        self.rejected([self.response([self.row] * 1000), self.response(ok=False)], 1000)

    def test_invalid_json(self):
        self.rejected([self.response(decode_error=True)], 0)

    def test_malformed_top_level(self):
        self.rejected([self.response({})], 0)

    def test_malformed_row(self):
        self.rejected([self.response([self.row, None])], 0)

    def test_transport_error_sanitized(self):
        self.rejected([requests.exceptions.ConnectionError(self.secret)], 0)

    def test_valid_empty(self):
        self.get.side_effect = [self.response([])]
        with contextlib.redirect_stdout(self.stdout):
            cr.main()
        self.post.assert_called_once()
        self.assertEqual({"n": 0}, self.post.call_args.kwargs["json"]["info"]["markets"]["btts"])

    def test_valid_paginated(self):
        self.get.side_effect = [self.response([self.row] * 1000), self.response([self.row])]
        with contextlib.redirect_stdout(self.stdout):
            cr.main()
        self.post.assert_called_once()
        self.assertEqual(cr.summarize(cr.points([self.row] * 1001)),
                         self.post.call_args.kwargs["json"]["info"]["markets"]["btts"])
        self.assertEqual(["0", "1000"], [c.kwargs["params"]["offset"] for c in self.get.call_args_list])

