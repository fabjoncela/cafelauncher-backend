"""Disposable Chromium/browser-backend Runner receipt fixture.

The native ACK below is simulated. This does not qualify an installed Runner or
the browser's external-application consent flow.
"""

import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

import server


WINDOWS_BROWSER_IDENTITY = """
Object.defineProperty(navigator, 'platform', {configurable: true, get: () => 'Win32'});
Object.defineProperty(navigator, 'userAgentData', {
  configurable: true, get: () => ({platform: 'Windows'})
});
"""


class RunnerBrowserReview(unittest.TestCase):
    def test_passive_first_load_refresh_new_tab_and_session_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            cert, key = Path(root) / "cert.pem", Path(root) / "key.pem"
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                 "-days", "1", "-subj", "/CN=localhost",
                 "-addext", "subjectAltName=DNS:localhost",
                 "-keyout", str(key), "-out", str(cert)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            with patch.dict(os.environ, {
                "CAFELAUNCHER_DATA_DIR": root,
                "CAFELAUNCHER_RUNNER_READINESS_ENABLED": "0",
                "CAFELAUNCHER_RUNNER_READINESS_EXPLICIT_ENABLED": "1",
                "CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION": "0.7.17",
            }):
                server._initialize()
                httpd = server.BoundedHTTPServer(("127.0.0.1", 0), server.ApiHandler)
                origin = f"https://localhost:{httpd.server_address[1]}"
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.load_cert_chain(cert, key)
                httpd.socket = tls.wrap_socket(httpd.socket, server_side=True)
                with patch.dict(os.environ, {"CAFELAUNCHER_ACTION_ORIGIN": origin}):
                    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
                    worker.start()
                    try:
                        with sync_playwright() as playwright:
                            browser = playwright.chromium.launch(
                                headless=True,
                                channel=os.environ.get("CAFE_RUNNER_BROWSER_CHANNEL") or None,
                            )
                            context = browser.new_context(ignore_https_errors=True)
                            # CI Chromium runs on Linux; this test exercises the
                            # Windows-only browser path without an installed Runner.
                            context.add_init_script(WINDOWS_BROWSER_IDENTITY)
                            requests = []
                            page = context.new_page()
                            self.assertEqual(page.evaluate("navigator.userAgentData?.platform || navigator.platform"),
                                             "Windows")
                            page.on("request", lambda request: requests.append((request.method, request.url)))
                            card = page.locator("#runner-setup-card")
                            for operation in (lambda: page.goto(origin + "/"), page.reload):
                                with page.expect_response(lambda response: response.url.endswith(
                                        "/v1/actions/readiness/recent")):
                                    operation()
                                expect(page.locator("#runner-status")).to_contain_text("Runner connection not confirmed. Select Check connection to try again.")
                                expect(card).to_have_attribute("data-state", "unknown")
                                self.assertEqual(page.url, origin + "/")
                            other_tab = context.new_page()
                            other_tab.on("request", lambda request: requests.append((request.method, request.url)))
                            with other_tab.expect_response(lambda response: response.url.endswith(
                                    "/v1/actions/readiness/recent")):
                                other_tab.goto(origin + "/")
                            expect(other_tab.locator("#runner-status")).to_contain_text("Runner connection not confirmed. Select Check connection to try again.")
                            expect(other_tab.locator("#runner-setup-card")).to_have_attribute("data-state", "unknown")
                            self.assertFalse(any("/readiness/challenge" in url for _, url in requests))
                            self.assertFalse(any(method == "POST" and "/v1/actions/" in url
                                                 for method, url in requests))

                            # Simulate a native one-use ACK against the disposable
                            # backend to check browser/session receipt rendering.
                            challenge = other_tab.evaluate("""async () => {
                              const response = await fetch('/v1/actions/readiness/challenge/explicit', {
                                method: 'POST', credentials: 'same-origin',
                                headers: {'Content-Type':'application/json','X-Cafe-CSRF':csrfToken},
                                body:'{}'
                              });
                              return {status:response.status, body:await response.json()};
                            }""")
                            self.assertEqual(challenge["status"], 201, challenge["body"])
                            native = playwright.request.new_context(ignore_https_errors=True)
                            ack = native.post(origin + "/v1/actions/readiness/ack", data={
                                "protocolVersion": 1, "runnerVersion": "0.7.17",
                            }, headers={"Authorization": "Bearer " + challenge["body"]["ackCapability"],
                                        "Content-Type": "application/json"})
                            self.assertEqual(ack.status, 204)
                            self.assertEqual(native.post(origin + "/v1/actions/readiness/ack", data={
                                "protocolVersion": 1, "runnerVersion": "0.7.17",
                            }, headers={"Authorization": "Bearer " + challenge["body"]["ackCapability"],
                                        "Content-Type": "application/json"}).status, 404)
                            native.dispose()

                            page.reload()
                            expect(card).to_have_attribute("data-state", "ready")
                            expect(page.locator("#runner-status")).to_contain_text("0.7.17")
                            page.route("**/v1/actions/readiness/recent", lambda route: route.abort())
                            page.reload()
                            expect(card).to_have_attribute("data-state", "unknown")
                            page.unroute("**/v1/actions/readiness/recent")
                            page.route("**/v1/actions/readiness/recent", lambda route: route.fulfill(
                                status=200, content_type="application/json", body="not-json"))
                            page.reload()
                            expect(card).to_have_attribute("data-state", "unknown")
                            page.unroute("**/v1/actions/readiness/recent")
                            other_tab.reload()
                            expect(other_tab.locator("#runner-setup-card")).to_have_attribute("data-state", "ready")
                            isolated = browser.new_context(ignore_https_errors=True)
                            isolated.add_init_script(WINDOWS_BROWSER_IDENTITY)
                            isolated_page = isolated.new_page()
                            self.assertEqual(isolated_page.evaluate("navigator.userAgentData?.platform || navigator.platform"),
                                             "Windows")
                            isolated_requests = []
                            isolated_page.on("request", lambda request: isolated_requests.append((request.method, request.url)))
                            with isolated_page.expect_response(lambda response: response.url.endswith(
                                    "/v1/actions/readiness/recent")):
                                isolated_page.goto(origin + "/")
                            expect(isolated_page.locator("#runner-status")).to_contain_text("Runner connection not confirmed. Select Check connection to try again.")
                            expect(isolated_page.locator("#runner-setup-card")).to_have_attribute("data-state", "unknown")
                            self.assertFalse(any("/readiness/challenge" in url for _, url in isolated_requests))
                            self.assertFalse(any(method == "POST" and "/v1/actions/" in url
                                                 for method, url in isolated_requests))
                            isolated.close()
                            context.close()
                            browser.close()
                    finally:
                        httpd.shutdown()
                        worker.join(timeout=5)
                        httpd.server_close()


if __name__ == "__main__":
    unittest.main()
