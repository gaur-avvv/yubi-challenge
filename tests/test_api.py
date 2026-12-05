"""Loopback-only HTTP adapter smoke tests."""
from __future__ import annotations

import http.client
import os
from unittest.mock import patch
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.api.server import make_server
from yuguard.config import Settings


class ApiTests(unittest.TestCase):
    def test_demo_key_default_and_explicit_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Settings().api_key, "123456")
        with patch.dict(os.environ, {"YUGUARD_API_KEY": "custom-test-key"}):
            self.assertEqual(Settings().api_key, "custom-test-key")

    def test_demo_key_forces_loopback_even_with_wildcard_host(self):
        server = make_server(Settings(host="0.0.0.0", port=0, api_key="123456"))
        try:
            self.assertEqual(server.server_address[0], "127.0.0.1")
        finally:
            server.server_close()
            server.yuguard_pipeline.close()

    def test_demo_key_emits_startup_warning(self):
        with self.assertLogs("yuguard.api", level="WARNING") as captured:
            server = make_server(Settings(host="127.0.0.1", port=0, api_key="123456"))
            try:
                self.assertTrue(any("123456" in message for message in captured.output))
            finally:
                server.server_close()
                server.yuguard_pipeline.close()

    def test_custom_key_emits_no_demo_key_warning(self):
        with self.assertLogs("yuguard.api", level="INFO") as captured:
            server = make_server(Settings(host="127.0.0.1", port=0, api_key="custom-test-key"))
            try:
                self.assertFalse(any("123456" in message for message in captured.output))
            finally:
                server.server_close()
                server.yuguard_pipeline.close()

    def test_unauthenticated_mode_forces_loopback_binding(self):
        server = make_server(Settings(host="0.0.0.0", port=0, api_key=None))
        try:
            self.assertIn(server.server_address[0], {"127.0.0.1", "::1"})
        finally:
            server.server_close()
            server.yuguard_pipeline.close()

    def test_health_and_optional_v1_bearer_auth(self):
        server = make_server(Settings(host="127.0.0.1", port=0, api_key="local-test-key"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host, port = server.server_address
        try:
            connection = http.client.HTTPConnection(host, port, timeout=3)
            connection.request("GET", "/healthz")
            health = connection.getresponse()
            self.assertEqual(health.status, 200)
            self.assertIn("X-Request-Id", health.headers)
            health.read()
            connection.close()

            connection = http.client.HTTPConnection(host, port, timeout=3)
            connection.request("GET", "/v1/audit/verify")
            denied = connection.getresponse()
            self.assertEqual(denied.status, 401)
            denied.read()
            connection.close()

            connection = http.client.HTTPConnection(host, port, timeout=3)
            connection.request("GET", "/v1/audit/verify", headers={"Authorization": "Bearer local-test-key"})
            accepted = connection.getresponse()
            self.assertEqual(accepted.status, 200)
            accepted.read()
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            server.yuguard_pipeline.close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
