"""Minimal threaded JSON API for the offline guard pipeline."""
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..config import Settings
from ..pipeline import GuardPipeline
from ..policy_compiler import load_policy

_LOG = logging.getLogger("yuguard.api")


def make_server(settings: Settings | None = None) -> ThreadingHTTPServer:
    settings = settings or Settings()
    policy = load_policy(settings.policy_path)
    pipeline = GuardPipeline(policy, pii_salt=settings.pii_salt)

    class Handler(BaseHTTPRequestHandler):
        server_version = "YuGuard/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Access logs omit raw paths and request bodies; structured logs are redacted by construction.
            _LOG.info(json.dumps({"ts": __import__("datetime").datetime.now().astimezone().isoformat(),
                                  "level": "INFO", "request_id": getattr(self, "request_id", ""),
                                  "method": self.command, "status": getattr(self, "_status", 0)}, separators=(",", ":")))

        def _send(self, status: int, payload: Any, content_type: str = "application/json") -> None:
            if content_type == "application/json":
                body = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            else:
                body = str(payload).encode("utf-8")
            self._status = status
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Request-Id", self.request_id)
            origin = self.headers.get("Origin", "")
            if origin and origin in settings.cors_allowlist:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def _auth(self) -> bool:
            if not self.path.startswith("/v1/") or not settings.api_key:
                return True
            return self.headers.get("Authorization", "") == f"Bearer {settings.api_key}"

        def _json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1_000_000:
                raise ValueError("request body exceeds 1 MB")
            data = self.rfile.read(length)
            value = json.loads(data.decode("utf-8"))
            if not isinstance(value, dict):
                raise ValueError("JSON request body must be an object")
            return value

        def _prepare(self) -> bool:
            self.request_id = self.headers.get("X-Request-Id") or str(uuid.uuid4())
            if not self._auth():
                self._send(401, {"error": "unauthorized", "request_id": self.request_id})
                return False
            return True

        def do_OPTIONS(self) -> None:
            if not self._prepare():
                return
            self._status = 204
            self.send_response(204)
            self.send_header("Allow", "GET, POST, OPTIONS")
            self.send_header("Content-Length", "0")
            origin = self.headers.get("Origin", "")
            if origin and origin in settings.cors_allowlist:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Request-Id")
                self.send_header("Vary", "Origin")
            self.end_headers()

        def do_GET(self) -> None:
            if not self._prepare():
                return
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                self._send(200, {"status": "ok", "request_id": self.request_id})
            elif path == "/readyz":
                check = pipeline.verify_audit()
                self._send(200 if check.get("valid") else 503,
                           {"ready": bool(check.get("valid")), "policy_hash": policy.policy_hash, "audit": check,
                            "request_id": self.request_id})
            elif path == "/metrics":
                metrics = pipeline.metrics()
                lines = [f"yuguard_turns_total {metrics['turns_total']}",
                         f"yuguard_audit_chain_height {metrics['audit_chain_height']}",
                         f"yuguard_detector_errors_total {metrics['detector_errors_total']}"]
                for decision, count in sorted(metrics["decisions_total"].items()):
                    lines.append(f'yuguard_decisions_total{{decision="{decision}"}} {count}')
                self._send(200, "\n".join(lines) + "\n", "text/plain")
            elif path == "/v1/audit/verify":
                self._send(200, pipeline.verify_audit() | {"request_id": self.request_id})
            elif path == "/v1/metrics":
                self._send(200, pipeline.metrics() | {"request_id": self.request_id})
            else:
                self._send(404, {"error": "not_found", "request_id": self.request_id})

        def do_POST(self) -> None:
            if not self._prepare():
                return
            try:
                body = self._json_body()
                if self.path == "/v1/session/init":
                    result = pipeline.init_session(body)
                    self._send(200 if result.get("allowed", True) else 409, result | {"request_id": self.request_id})
                elif self.path == "/v1/guard/check":
                    self._send(200, pipeline.check(body, self.request_id))
                else:
                    self._send(404, {"error": "not_found", "request_id": self.request_id})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send(400, {"error": "invalid_request", "detail": str(exc), "request_id": self.request_id})
            except Exception as exc:
                _LOG.error(json.dumps({"level": "ERROR", "request_id": self.request_id,
                                       "error": type(exc).__name__}, separators=(",", ":")))
                self._send(503, {"error": "guard_unavailable", "request_id": self.request_id})

    bind_host = settings.host if settings.api_key else "127.0.0.1"
    server = ThreadingHTTPServer((bind_host, settings.port), Handler)
    server.daemon_threads = True
    server.yuguard_pipeline = pipeline  # type: ignore[attr-defined]
    server.yuguard_policy = policy  # type: ignore[attr-defined]
    return server


def serve(settings: Settings | None = None) -> None:
    server = make_server(settings)
    try:
        if not (settings or Settings()).api_key:
            _LOG.warning("YUGUARD_API_KEY unset; loopback-only unauthenticated mode")
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        server.yuguard_pipeline.close()  # type: ignore[attr-defined]
