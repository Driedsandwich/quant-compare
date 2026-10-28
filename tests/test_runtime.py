"""Regression checks of the local runtime. Synthetic data, not detection-accuracy evidence."""
from pathlib import Path
from unittest.mock import patch
from datetime import date, timedelta
import contextlib
import csv
import http.client
import io
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app
import beta_service as service
from result_report import render_report, VERDICTS

EXPECTED = {
    "cost": "COST_CONDITION_RECONCILED", "match": "MATCH_WITHIN_TOLERANCE",
    "unresolved": "UNRESOLVED_DIFFERENCES", "accounting": "INPUT_INCONSISTENT",
    "context": "CONTEXT_MISMATCH", "coverage": "COVERAGE_MISMATCH",
}


def set_meta(payload, side, **changes):
    meta = json.loads(payload[side]["meta"])
    meta.update(changes)
    payload[side]["meta"] = json.dumps(meta, ensure_ascii=False)


def set_cell(payload, side, row, column, value):
    rows = list(csv.reader(io.StringIO(payload[side]["csv"])))
    rows[row + 1][rows[0].index(column)] = str(value)
    output = io.StringIO(newline="")
    csv.writer(output).writerows(rows)
    payload[side]["csv"] = output.getvalue()


def huge_payload(split=False, cost=False):
    """Actual accounting-consistent CSV: two 1e154 days compound to finite 1e308."""
    payload = service.sample_payload("match")
    for side in ("a", "b"):
        bps = 5 if cost and side == "b" else 0
        set_meta(payload, side, cost_bps=bps)
        daily = 0.0 if split and side == "a" else 1e154
        fee = bps / 10_000
        rows = [payload[side]["csv"].splitlines()[0]]
        for i in range(2):
            entry, exit_turnover = (1, 0) if i == 0 else (0, 1)
            net = (1 - entry * fee) * (1 + daily) * (1 - exit_turnover * fee) - 1
            rows.append(f"2021-01-0{i + 4},{daily},1,{daily},{net},{entry},{exit_turnover},2020-12-{i + 28}")
        payload[side]["csv"] = "\n".join(rows) + "\n"
    return payload


class ServiceTests(unittest.TestCase):
    def test_huge_finite_totals_and_counterfactual_render_without_infinity(self):
        for cost in (False, True):
            with self.subTest(cost=cost):
                result = service.compare_texts(huge_payload(cost=cost))
                self.assertEqual(result["verdict"], "COST_CONDITION_RECONCILED" if cost else "MATCH_WITHIN_TOLERANCE")
                self.assertEqual(result["totals"]["A"], 1e308)
                self.assertTrue(math.isfinite(result["totals"]["B_minus_A_pp"]))
                report = render_report(result)
                self.assertIn("1e+310%", report)
                self.assertNotIn("inf%", report.lower())
                self.assertNotIn("infinity", report.lower())
                json.dumps(result, allow_nan=False)
                if cost:
                    self.assertEqual(result["counterfactual"]["total_return"], 1e308)
                    self.assertGreaterEqual(report.count("1e+310%"), 2)

    def test_nonfinite_comparison_result_is_structured_error(self):
        with self.assertRaises(service.InputError) as error:
            service.compare_texts(huge_payload(split=True))
        self.assertEqual(error.exception.code, "NONFINITE_RESULT")
        self.assertIsNone(error.exception.side)
        self.assertTrue(error.exception.hint)

    def test_result_validation_reaches_nested_numbers(self):
        for value in (float("inf"), float("-inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(service.InputError) as error:
                service.validate_result_numbers({"outer": [{"nested": [value]}]})
            self.assertEqual(error.exception.code, "NONFINITE_RESULT")
        service.validate_result_numbers({"outer": [1e308, 10 ** 400, "Infinity is text", None]})

    def test_all_six_verdicts_and_reports(self):
        self.assertEqual(set(EXPECTED.values()), set(VERDICTS))
        for case, expected in EXPECTED.items():
            with self.subTest(case=case):
                result = service.compare_texts(service.sample_payload(case))
                self.assertEqual(result["verdict"], expected)
                report = render_report(result)
                self.assertIn(expected, report)
                self.assertIn("投資助言", report)
                self.assertIn("合成例", report)
                self.assertNotIn("<script", report)
                self.assertNotIn("http://", report)
                self.assertNotIn("https://", report)
                if case in ("accounting", "context", "coverage"):
                    self.assertNotIn("totals", result)
                    self.assertIn("累積値を算出していません", report)

    def test_hand_checked_totals(self):
        result = service.compare_texts(service.sample_payload("cost"))
        self.assertAlmostEqual(result["totals"]["A"], .04395526125, places=13)
        self.assertAlmostEqual(result["totals"]["B"], .045, places=13)
        self.assertAlmostEqual(result["totals"]["B_minus_A_pp"], .104473875, places=11)
        self.assertLessEqual(result["counterfactual"]["max_daily_residual"], 1e-10)
        self.assertEqual(result["counterfactual"]["runs"], 1)

    def test_html_escapes_labels_and_metadata(self):
        payload = service.sample_payload("cost")
        hostile = '<img src=x onerror="alert(1)"><script>bad()</script>&'
        set_meta(payload, "a", label=hostile, data_id=hostile)
        result = service.compare_texts(payload)
        report = render_report(result)
        self.assertNotIn(hostile, report)
        self.assertIn("&lt;img", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertIn("&quot;", report)
        self.assertNotIn("<script", report)

    def test_exact_binary_boundary(self):
        for value in ("0.5", "1e-1000", "0.99999999999999999999", "1.00000000000000000001"):
            with self.subTest(value=value):
                payload = service.sample_payload("match")
                set_cell(payload, "b", 0, "position", value)
                with self.assertRaises(service.InputError) as error:
                    service.compare_texts(payload)
                self.assertEqual(error.exception.code, "UNSUPPORTED_POSITION_BINARY_ONLY")
                self.assertEqual(error.exception.side, "B")

    def test_request_shape_is_exact(self):
        for payload in ([], {}, {"a": {}, "b": {}, "extra": 1}, {"a": {"meta": {}, "csv": ""}, "b": {"meta": "", "csv": ""}}, {"a": {"meta": "", "csv": "", "path": "/"}, "b": {"meta": "", "csv": ""}}):
            with self.subTest(payload=payload), self.assertRaises(service.InputError) as error:
                service.compare_texts(payload)
            self.assertEqual(error.exception.code, "REQUEST_SCHEMA")

    def test_invalid_json_and_nonfinite_metadata(self):
        for raw in ('{', '{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}', '[' * 2000):
            payload = service.sample_payload("match")
            payload["a"]["meta"] = raw
            with self.subTest(raw=raw[:30]), self.assertRaises(service.InputError) as error:
                service.compare_texts(payload)
            self.assertEqual(error.exception.code, "INVALID_JSON")
            self.assertEqual(error.exception.side, "A")

    def test_invalid_unicode(self):
        for raw in ('{"label":"\\ud800"}', '\ud800'):
            payload = service.sample_payload("match")
            payload["a"]["meta"] = raw
            with self.assertRaises(service.InputError) as error:
                service.compare_texts(payload)
            self.assertEqual(error.exception.code, "INVALID_UTF8")
            self.assertEqual(error.exception.side, "A")

    def test_dates_numbers_and_unsupported_unit(self):
        for column, value, code in (("date", "2021-02-30", "INPUT_PARSE_ERROR"), ("date", "2020-12-31", "DUPLICATE_OR_UNSORTED_DATE"), ("net_return", "missing", "INPUT_PARSE_ERROR"), ("net_return", "NaN", "NONFINITE_NUMBER")):
            payload = service.sample_payload("match")
            set_cell(payload, "b", 0, column, value)
            with self.subTest(column=column, value=value), self.assertRaises(service.InputError) as error:
                service.compare_texts(payload)
            self.assertEqual(error.exception.code, code)
            self.assertEqual(error.exception.side, "B")
        payload = service.sample_payload("match")
        set_meta(payload, "a", return_unit="percent")
        with self.assertRaises(service.InputError) as error:
            service.compare_texts(payload)
        self.assertEqual(error.exception.code, "UNSUPPORTED_UNIT_OR_COST_MODEL")

    def test_utf8_byte_limits(self):
        for key, raw in (("meta", "あ" * 6667), ("csv", "x" * (service.MAX_CSV_BYTES + 1))):
            payload = service.sample_payload("match")
            payload["b"][key] = raw
            with self.subTest(key=key), self.assertRaises(service.InputError) as error:
                service.compare_texts(payload)
            self.assertEqual(error.exception.code, "INPUT_TOO_LARGE")
            self.assertEqual(error.exception.side, "B")

    def test_row_limit(self):
        payload = service.sample_payload("match")
        header = payload["a"]["csv"].splitlines()[0]
        start = date(2021, 1, 1)
        payload["a"]["csv"] = header + "\n" + "\n".join(f"{start + timedelta(days=i)},0,0,0,0,0,0,2020-12-28" for i in range(20_001))
        with self.assertRaises(service.InputError) as error:
            service.compare_texts(payload)
        self.assertEqual(error.exception.code, "TOO_MANY_ROWS")

    def test_temp_inputs_are_removed_on_success_and_error(self):
        original = tempfile.TemporaryDirectory
        seen = []
        def tracked(*args, **kwargs):
            result = original(*args, **kwargs)
            seen.append(Path(result.name))
            return result
        with patch.object(service.tempfile, "TemporaryDirectory", tracked):
            service.compare_texts(service.sample_payload("cost"))
            payload = service.sample_payload("match")
            payload["b"]["csv"] = "bad"
            with self.assertRaises(service.InputError):
                service.compare_texts(payload)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(not path.exists() for path in seen))

    def test_templates_are_readable_synthetic_examples(self):
        payload = service.read_pair(ROOT / "templates", ROOT / "templates")
        self.assertIn("SYNTHETIC_TEMPLATE", payload["a"]["meta"])
        self.assertEqual(service.compare_texts(payload)["verdict"], "MATCH_WITHIN_TOLERANCE")


class CLITests(unittest.TestCase):
    def invoke(self, a, b, out):
        return subprocess.run([sys.executable, str(ROOT / "cli.py"), str(a), str(b), "--out", str(out)], text=True, capture_output=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=15)

    def test_cli_huge_finite_and_nonfinite_results_do_not_crash(self):
        for split in (False, True):
            with self.subTest(split=split), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for side, texts in huge_payload(split=split).items():
                    source = root / side
                    source.mkdir()
                    (source / "meta.json").write_text(texts["meta"], encoding="utf-8")
                    (source / "returns.csv").write_text(texts["csv"], encoding="utf-8")
                out = root / "output"
                result = self.invoke(root / "a", root / "b", out)
                self.assertNotIn("Traceback", result.stderr)
                if split:
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(json.loads(result.stderr)["error"]["code"], "NONFINITE_RESULT")
                    self.assertFalse(out.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    saved = json.loads((out / "result.json").read_text())
                    self.assertEqual(saved["totals"]["A"], 1e308)
                    report = (out / "report.html").read_text()
                    self.assertIn("1e+310%", report)
                    self.assertNotIn("inf%", report.lower())

    def test_cli_writes_both_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory, "result")
            result = self.invoke(ROOT / "samples/cost/A", ROOT / "samples/cost/B", out)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((out / "result.json").read_text())["verdict"], "COST_CONDITION_RECONCILED")
            self.assertTrue((out / "report.html").read_text().startswith("<!doctype html>"))
            original = (out / "result.json").read_bytes()
            refused = self.invoke(ROOT / "samples/cost/A", ROOT / "samples/cost/B", out)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("OUTPUT_EXISTS", refused.stderr)
            self.assertEqual((out / "result.json").read_bytes(), original)

    def test_cli_unresolved_is_success_and_invalid_input_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.invoke(ROOT / "samples/unresolved/A", ROOT / "samples/unresolved/B", Path(directory, "valid"))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("UNRESOLVED_DIFFERENCES", result.stdout)
            out = Path(directory, "invalid")
            invalid = self.invoke(Path(directory, "absent"), ROOT / "samples/cost/B", out)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("INPUT_FILE_UNREADABLE", invalid.stderr)
            self.assertNotIn(directory, invalid.stderr)
            self.assertFalse(out.exists())


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = app.LocalServer(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def post_headers(self, **changes):
        headers = {"Origin": self.server.origin, "Content-Type": "application/json", "X-CSRF-Token": self.server.csrf_token}
        headers.update(changes)
        return headers

    def test_http_huge_finite_and_nonfinite_results_do_not_crash(self):
        for split in (False, True):
            with self.subTest(split=split):
                status, _, body = self.request("POST", "/api/compare", json.dumps(huge_payload(split=split)).encode(), self.post_headers())
                response = json.loads(body)
                if split:
                    self.assertEqual(status, 400)
                    self.assertFalse(response["ok"])
                    self.assertEqual(response["error"]["code"], "NONFINITE_RESULT")
                else:
                    self.assertEqual(status, 200)
                    self.assertTrue(response["ok"])
                    self.assertEqual(response["result"]["totals"]["A"], 1e308)
                    self.assertIn("1e+310%", response["report_html"])
                    self.assertNotIn("inf%", response["report_html"].lower())

    def test_info_loopback_and_security_headers(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, headers, body = self.request("GET", "/api/info")
        self.assertEqual(status, 200)
        info = json.loads(body)
        self.assertEqual(info["version"], service.VERSION)
        self.assertEqual(info["csrf_token"], self.server.csrf_token)
        self.assertEqual({x["id"] for x in info["cases"]}, set(EXPECTED))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_all_http_samples_use_same_compare_path(self):
        for case, verdict in EXPECTED.items():
            with self.subTest(case=case):
                status, _, body = self.request("GET", "/api/sample?case=" + case)
                self.assertEqual(status, 200)
                payload = json.loads(body)
                self.assertIsInstance(payload["a"]["meta"], str)
                status, _, body = self.request("POST", "/api/compare", body, self.post_headers())
                self.assertEqual(status, 200)
                response = json.loads(body)
                self.assertTrue(response["ok"])
                self.assertEqual(response["result"]["verdict"], verdict)
                self.assertIn(verdict, response["report_html"])

    def test_host_origin_and_csrf(self):
        for changes, expected in (({"Host": "evil.example"}, "HOST_REJECTED"), ({"Origin": "https://evil.example"}, "ORIGIN_REJECTED"), ({"Origin": "null"}, "ORIGIN_REJECTED"), ({"X-CSRF-Token": "incorrect"}, "CSRF_REJECTED"), ({"X-CSRF-Token": "é"}, "CSRF_REJECTED")):
            with self.subTest(changes=changes):
                status, _, body = self.request("POST", "/api/compare", b"{}", self.post_headers(**changes))
                self.assertEqual(status, 403)
                self.assertEqual(json.loads(body)["error"]["code"], expected)
        status, _, body = self.request("POST", "/api/compare", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"]["code"], "ORIGIN_REJECTED")

    def test_body_content_type_chunked_and_size_limits(self):
        cases = [({"Content-Type": "text/plain"}, b"{}", 415, "CONTENT_TYPE_REJECTED"),
                 ({"Transfer-Encoding": "chunked"}, b"0\r\n\r\n", 400, "TRANSFER_ENCODING_REJECTED"),
                 ({"Content-Length": str(service.MAX_BODY_BYTES + 1)}, b"", 413, "REQUEST_TOO_LARGE"),
                 ({"Content-Length": "-1"}, b"", 400, "INVALID_CONTENT_LENGTH"),
                 ({}, b"{", 400, "INVALID_JSON"),
                 ({}, b"\xff", 400, "INVALID_UTF8"),
                 ({}, b'{"a":1,"a":2}', 400, "INVALID_JSON")]
        for headers, data, status_expected, code in cases:
            with self.subTest(code=code):
                status, _, body = self.request("POST", "/api/compare", data, self.post_headers(**headers))
                self.assertEqual(status, status_expected)
                self.assertEqual(json.loads(body)["error"]["code"], code)

    def test_duplicate_length_and_host_rejected(self):
        for name, value, code in (("Host", f"127.0.0.1:{self.server.server_port}", "HOST_REJECTED"), ("Content-Length", "2", "INVALID_CONTENT_LENGTH")):
            with self.subTest(name=name):
                conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
                conn.putrequest("POST", "/api/compare")
                for header, header_value in self.post_headers().items():
                    conn.putheader(header, header_value)
                conn.putheader("Content-Length", "2")
                conn.putheader(name, value)
                conn.endheaders(b"{}")
                response = conn.getresponse()
                self.assertIn(response.status, (400, 403))
                self.assertEqual(json.loads(response.read())["error"]["code"], code)
                conn.close()

    def test_no_traversal_directory_listing_or_source_exposure(self):
        for path in ("/../compare_core.py", "/%2e%2e/compare_core.py", "/samples/", "/app.py", "/api/sample?case=../../", "/api/sample?case=cost&case=match", "/templates/meta.json?other=1"):
            with self.subTest(path=path):
                status, _, _ = self.request("GET", path)
                self.assertIn(status, (400, 404))
        status, headers, body = self.request("GET", "/templates/meta.json")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn("SYNTHETIC_TEMPLATE", body.decode())

    def test_invalid_input_gives_side_and_hint(self):
        payload = service.sample_payload("cost")
        set_cell(payload, "a", 0, "position", "0.99999999999999999999")
        status, _, body = self.request("POST", "/api/compare", json.dumps(payload).encode(), self.post_headers())
        self.assertEqual(status, 400)
        error = json.loads(body)["error"]
        self.assertEqual(error["side"], "A")
        self.assertEqual(error["code"], "UNSUPPORTED_POSITION_BINARY_ONLY")
        self.assertTrue(error["hint"])

    def test_no_request_logging(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.request("GET", "/PRIVATE_PATH_SENTINEL")
            self.request("POST", "/api/compare", b"PRIVATE_BODY_SENTINEL", self.post_headers())
        self.assertEqual(stderr.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
