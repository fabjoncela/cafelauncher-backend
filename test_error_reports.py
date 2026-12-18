"""Error reporting tests: no external services, accounts, or real diagnostics."""
import json
import threading
import unittest
from unittest.mock import patch

import error_reports
import server


def example(**values):
    return {"reportId": "1" * 32, "version": "0.7.13", "component": "Web Runner",
            "action": "play-exec", "step": "powershell-host", "result": "failed",
            "elapsedMs": 234, **values}


class ErrorReportTests(unittest.TestCase):
    def test_activation_is_production_only_or_exact_opt_in(self):
        active = "https://fabjon-hp.tail681ec9.ts.net:10000"
        private = "https://fabjon-hp.tail681ec9.ts.net:9443"
        with patch.dict(error_reports.os.environ, {}, clear=True):
            self.assertTrue(error_reports.configured(active))
            self.assertFalse(error_reports.configured(private))
            self.assertFalse(error_reports.configured("https://example.test"))
            self.assertFalse(error_reports.configured())
        for override in ("off", "", "https://not-allowed.example"):
            with patch.dict(error_reports.os.environ, {"CAFELAUNCHER_ERROR_REPORT_DSN": override}):
                self.assertFalse(error_reports.configured(active))
        with patch.dict(error_reports.os.environ, {"CAFELAUNCHER_ERROR_REPORT_DSN": error_reports.CAFE_DSN}):
            self.assertTrue(error_reports.configured("https://example.test"))

    def test_bounded_clean_envelope(self):
        raw = error_reports.build_envelope(example())
        header, item, data = raw.splitlines()
        self.assertEqual(json.loads(header)["event_id"], "1" * 32)
        self.assertEqual(json.loads(item)["length"], len(data))
        self.assertEqual(json.loads(data)["tags"], {"component": "Web Runner",
                         "action": "play-exec", "step": "powershell-host", "result": "failed"})
        self.assertEqual(json.loads(data)["extra"], {"elapsed_ms": 234})
        self.assertLess(len(raw), 1024)
        for mutation in ({"version": "192.168.1.9"}, {"action": "sensitive"},
                         {"elapsedMs": True}, {"elapsedMs": 900001}, {"step": "private.example"},
                         {"component": ["Web Runner"]}, {"logs": r"C:\Users\private\file"},
                         {"cookies": "private"}, {"reportId": "0" * 32},
                         {"component": "Dashboard", "step": "powershell-host"}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                error_reports.build_envelope(example(**mutation))

    def test_only_local_fixture_can_mark_an_envelope_as_a_test(self):
        with self.assertRaises(ValueError):
            error_reports.build_envelope(example(labeled_test=True))
        event = json.loads(error_reports.build_envelope(example(), labeled_test=True).splitlines()[2])
        self.assertTrue(event["message"].startswith("[TEST]"))
        self.assertEqual(event["environment"], "test")

    def test_daily_cap(self):
        now = [0]
        relay = error_reports.ReportRelay(lambda _body: None, lambda: now[0])
        for identifier in range(1, 25):
            self.assertEqual(relay.submit(example(reportId=f"{identifier:032x}"))[0], 200)
            now[0] += 61
        self.assertEqual(relay.submit(example(reportId="f"*32))[0], 429)
        now[0] += 86400
        self.assertEqual(relay.submit(example(reportId="f"*32))[0], 200)

    def test_idempotence_budget_and_timeout(self):
        calls = []
        now = [20]

        def sender(body):
            calls.append(body)
            if json.loads(body.splitlines()[0])["event_id"] == "2" * 32:
                raise TimeoutError("private upstream detail")

        relay = error_reports.ReportRelay(sender, lambda: now[0])
        self.assertEqual(relay.submit(example())[0], 200)
        self.assertEqual(relay.submit(example())[0], 200)
        self.assertEqual(relay.submit(example(result="partial"))[0], 409)
        uncertain = example(reportId="2" * 32)
        status, message = relay.submit(uncertain)
        self.assertEqual(status, 502)
        self.assertNotIn("private", message)
        self.assertEqual(relay.submit(uncertain)[0], 502)
        for char in "34":
            self.assertEqual(relay.submit(example(reportId=char * 32))[0], 200)
        self.assertEqual(relay.submit(example(reportId="5" * 32))[0], 429)
        self.assertEqual(len(calls), 4)
        now[0] += 61
        self.assertEqual(relay.submit(example(reportId="5" * 32))[0], 200)

    def test_concurrent_limit_with_pending_dedupe(self):
        gate = threading.Event()
        started = [threading.Event(), threading.Event()]
        calls = []

        def sender(_envelope):
            index = len(calls)
            calls.append(index)
            started[index].set()
            if not gate.wait(2):
                raise TimeoutError()

        relay = error_reports.ReportRelay(sender)
        threads = []
        try:
            for n, char in enumerate("12"):
                worker = threading.Thread(target=relay.submit, args=(example(reportId=char * 32),))
                threads.append(worker)
                worker.start()
                self.assertTrue(started[n].wait(1))
            self.assertEqual(relay.submit(example())[0], 409)
            self.assertEqual(relay.submit(example(reportId="3" * 32))[0], 429)
        finally:
            gate.set()
            for worker in threads:
                worker.join(1)
        self.assertEqual(calls, [0, 1])

    def test_fixed_https_post_no_follow_no_proxy_or_inbound_headers(self):
        with patch("error_reports.urllib.request.build_opener") as build:
            opener = build.return_value
            opener.open.return_value.__enter__.return_value.status = 200
            error_reports._post_sentry(b"fixture")
            proxy, no_redirect = build.call_args.args
            request = opener.open.call_args.args[0]
            self.assertEqual(proxy.proxies, {})
            self.assertIsNone(no_redirect.redirect_request(request, None, 302, "", {}, "https://elsewhere.example/"))
            self.assertTrue(request.full_url.startswith("https://"))
            self.assertEqual(set(request.headers), {"Content-type", "User-agent", "X-sentry-auth"})
            self.assertEqual(request.data, b"fixture")
            self.assertEqual(opener.open.call_args.kwargs, {"timeout": 5})
