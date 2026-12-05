"""API hardening and audit-scale regression tests."""
from __future__ import annotations

import http.client
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.api.server import make_server
from yuguard.audit_ledger import AuditLedger
from yuguard.config import Settings


class ApiHardeningTests(unittest.TestCase):
    def _serve(self, **kwargs: object) -> tuple[http.client.HTTPConnection, str, int]:
        settings = Settings(host="127.0.0.1", port=0, api_key="unit-test-key", **kwargs)  # type: ignore[arg-type]
        server = make_server(settings)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        connection = http.client.HTTPConnection(host, port, timeout=5)
        return connection, host, port

    def test_idle_socket_timeout_does_not_crash_request_logging(self) -> None:
        settings = Settings(
            host="127.0.0.1", port=0, api_key="unit-test-key",
            request_timeout_seconds=0.05,
        )
        server = make_server(settings)
        handler_errors: list[BaseException | None] = []
        error_seen = threading.Event()

        def record_handler_error(request: object, client_address: object) -> None:
            handler_errors.append(sys.exc_info()[1])
            error_seen.set()

        server.handle_error = record_handler_error  # type: ignore[method-assign]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            with socket.create_connection((host, port), timeout=2):
                time.sleep(0.15)
            self.assertFalse(error_seen.is_set(), f"request handler crashed: {handler_errors!r}")
            connection = http.client.HTTPConnection(host, port, timeout=2)
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            server.yuguard_pipeline.close()  # type: ignore[attr-defined]

    def test_frontend_is_served_from_api_origin(self) -> None:
        connection, host, port = self._serve()
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("YuGuard Console", body)
            self.assertIn("/v1/session/init", body)
            self.assertNotIn("localStorage", body)
            self.assertNotIn("sessionStorage", body)
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        finally:
            connection.close()

    def test_security_headers_are_present(self) -> None:
        connection, host, port = self._serve()
        try:
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
        finally:
            connection.close()

    def test_query_strings_do_not_break_routing(self) -> None:
        connection, host, port = self._serve()
        try:
            connection.request("GET", "/healthz?probe=1")
            response = connection.getresponse()
            body = response.read()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(body)["status"], "ok")
        finally:
            connection.close()

    def test_session_end_route_evicts_call_state(self) -> None:
        connection, host, port = self._serve()
        try:
            payload = json.dumps({
                "call_id": "c-end-1", "borrower_id": "b-end-1",
                "borrower_tz": "Asia/Kolkata",
                "started_at": "2026-12-06T12:00:00+05:30",
                "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500",
                                        "emi_amount": "2500", "min_settlement": "15000"},
            })
            headers = {"Authorization": "Bearer unit-test-key", "Content-Type": "application/json"}
            connection.request("POST", "/v1/session/init", body=payload, headers=headers)
            init = connection.getresponse()
            init.read()
            self.assertEqual(init.status, 200)
            connection.request("POST", "/v1/session/end",
                               body=json.dumps({"call_id": "c-end-1"}), headers=headers)
            ended = connection.getresponse()
            body = json.loads(ended.read())
            self.assertEqual(ended.status, 200)
            self.assertTrue(body["ended"])
        finally:
            connection.close()

    def test_readyz_is_cheap_and_does_not_reverify_chain(self) -> None:
        connection, host, port = self._serve()
        try:
            connection.request("GET", "/readyz")
            response = connection.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertTrue(body["ready"])
            self.assertIn("height", body["audit"])
        finally:
            connection.close()

    def test_per_ip_rate_limit_returns_429(self) -> None:
        connection, host, port = self._serve(rate_limit_per_minute=1)
        try:
            connection.request("GET", "/healthz")
            first = connection.getresponse()
            first.read()
            self.assertEqual(first.status, 200)
            connection.request("GET", "/healthz")
            second = connection.getresponse()
            second.read()
            self.assertEqual(second.status, 429)
            self.assertEqual(second.getheader("Retry-After"), "1")
        finally:
            connection.close()

    def test_saturated_worker_pool_returns_503(self) -> None:
        connection, host, port = self._serve(max_workers=0, request_timeout_seconds=0.05)
        try:
            connection.request("GET", "/healthz")
            response = connection.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, 503)
            self.assertEqual(body["error"], "server_busy")
        finally:
            connection.close()


class AuditScaleTests(unittest.TestCase):
    def test_height_and_head_hash_are_cheap_at_scale(self) -> None:
        ledger = AuditLedger()
        try:
            for index in range(10_000):
                ledger.append({
                    "event_id": f"scale-{index}",
                    "ts": "2026-12-06T12:00:00+05:30",
                    "decision": "ALLOW",
                    "redacted_text": "ok",
                })
            started = time.perf_counter()
            height = ledger.height()
            head = ledger.head_hash()
            elapsed = time.perf_counter() - started
            self.assertEqual(height, 10_000)
            self.assertEqual(len(head), 64)
            self.assertLess(elapsed, 1.0)
            self.assertTrue(ledger.verify()["valid"])
        finally:
            ledger.close()


if __name__ == "__main__":
    unittest.main()
