"""Minimal threaded JSON API for the offline guard pipeline."""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from typing import Any

from ..config import Settings, WEB_DIR
from ..pipeline import GuardPipeline
from ..policy_compiler import load_policy

_LOG = logging.getLogger("yuguard.api")

#: Maximum number of concurrently served guard requests.
DEFAULT_MAX_WORKERS = 64


class _PerIpTokenBucket:
    """Small per-client token bucket; ``limit <= 0`` disables limiting."""

    def __init__(self, per_minute: int) -> None:
        self.limit = max(0, int(per_minute))
        self.rate = self.limit / 60.0
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()
        self._last_prune = time.monotonic()

    def allow(self, client: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            if now - self._last_prune > 300.0:
                self._buckets = {
                    key: value for key, value in self._buckets.items()
                    if now - value[1] < 300.0
                }
                self._last_prune = now
            tokens, last = self._buckets.get(client, (float(self.limit), now))
            tokens = min(float(self.limit), tokens + (now - last) * self.rate)
            if tokens < 1.0:
                self._buckets[client] = (tokens, now)
                return False
            self._buckets[client] = (tokens - 1.0, now)
            return True


def make_server(settings: Settings | None = None) -> ThreadingHTTPServer:
    settings = settings or Settings()
    policy = load_policy(settings.policy_path)
    pipeline = GuardPipeline(
        policy,
        pii_salt=settings.pii_salt,
        model_path=settings.model_path,
        max_calls=settings.max_calls,
        call_ttl_seconds=settings.call_ttl_seconds,
        asr_min_conf=settings.asr_min_conf,
        tier2_enabled=settings.tier2_enabled,
    )
    # Bounded worker pool: a burst of concurrent callers cannot spawn an
    # unbounded number of threads (slowloris / resource exhaustion guard).
    worker_slots = threading.BoundedSemaphore(max(0, int(settings.max_workers)))
    rate_limiter = _PerIpTokenBucket(settings.rate_limit_per_minute)

    class Handler(BaseHTTPRequestHandler):
        server_version = "YuGuard/1.0"
        protocol_version = "HTTP/1.1"
        timeout = settings.request_timeout_seconds

        def log_message(self, fmt: str, *args: Any) -> None:
            # Access logs omit raw paths and request bodies; structured logs are redacted by construction.
            _LOG.info(json.dumps({"ts": __import__("datetime").datetime.now().astimezone().isoformat(),
                                  "level": "INFO", "request_id": getattr(self, "request_id", ""),
                                  "method": getattr(self, "command", ""),
                                  "status": getattr(self, "_status", 0)}, separators=(",", ":")))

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
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if status == 429:
                self.send_header("Retry-After", "1")
            if status >= 400:
                self.send_header("Connection", "close")
                self.close_connection = True
            origin = self.headers.get("Origin", "")
            if origin and origin in settings.cors_allowlist:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def _auth(self) -> bool:
            path = urlsplit(self.path).path
            if not path.startswith("/v1/") or not settings.api_key:
                return True
            presented = self.headers.get("Authorization", "")
            expected = f"Bearer {settings.api_key}"
            # Constant-time comparison avoids leaking the key byte by byte.
            if not hmac.compare_digest(presented, expected):
                _LOG.warning(json.dumps({"level": "WARN", "event": "auth_failed",
                                         "request_id": getattr(self, "request_id", ""),
                                         "path": path}, separators=(",", ":")))
                return False
            return True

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
            client = str(self.client_address[0]) if self.client_address else "unknown"
            if not rate_limiter.allow(client):
                _LOG.warning(json.dumps({"level": "WARN", "event": "rate_limited",
                                         "request_id": self.request_id, "client": client},
                                        separators=(",", ":")))
                self._send(429, {"error": "rate_limited", "request_id": self.request_id})
                return False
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
            path = urlsplit(self.path).path
            if path in {"/", "/index.html"}:
                try:
                    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
                except OSError:
                    self._send(503, {"error": "frontend_unavailable", "request_id": self.request_id})
                    return
                self._send(200, html, "text/html")
            elif path == "/healthz":
                self._send(200, {"status": "ok", "request_id": self.request_id})
            elif path == "/readyz":
                # Cheap O(1) readiness: the audit head is exposed without a full
                # chain re-verification (which stays on /v1/audit/verify).
                check = pipeline.audit_health()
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
            path = urlsplit(self.path).path
            try:
                body = self._json_body()
                if path == "/v1/session/init":
                    result = pipeline.init_session(body)
                    self._send(200 if result.get("allowed", True) else 409, result | {"request_id": self.request_id})
                elif path == "/v1/session/end":
                    result = pipeline.end_session(str(body.get("call_id", "")))
                    self._send(200, result | {"request_id": self.request_id})
                elif path == "/v1/guard/check":
                    self._send(200, pipeline.check(body, self.request_id))
                else:
                    self._send(404, {"error": "not_found", "request_id": self.request_id})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send(400, {"error": "invalid_request", "detail": str(exc), "request_id": self.request_id})
            except Exception as exc:
                _LOG.error(json.dumps({"level": "ERROR", "request_id": self.request_id,
                                       "error": type(exc).__name__}, separators=(",", ":")))
                self._send(503, {"error": "guard_unavailable", "request_id": self.request_id})

    # Public demo credentials must never enable a network-wide listener.
    bind_host = settings.host if settings.api_key and settings.api_key != "123456" else "127.0.0.1"
    if settings.api_key == "123456":
        _LOG.warning(
            "YUGUARD_API_KEY is the public demo key '123456'; forcing loopback binding. "
            "Set a random YUGUARD_API_KEY before any shared-host or container deployment."
        )
    _LOG.info(
        json.dumps({"level": "INFO", "event": "server_start", "host": bind_host,
                    "port": settings.port, "console": f"http://{bind_host}:{settings.port}/"},
                   separators=(",", ":"))
    )

    class BoundedThreadingHTTPServer(ThreadingHTTPServer):
        """Threading server with a bounded number of concurrent workers."""

        daemon_threads = True
        request_queue_size = 128

        @staticmethod
        def _drain_request(request) -> None:
            """Consume a bounded request so closing sends FIN, not RST.

            Windows resets a socket closed with unread inbound data, which can
            discard an already-written 503 before the client reads it.  Draining
            the head (and a capped body) keeps the rejection deterministic
            without letting a slow client stall the accept loop.
            """

            deadline = time.monotonic() + 0.2
            data = b""
            try:
                while b"\r\n\r\n" not in data and len(data) < 65536:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    request.settimeout(min(0.05, remaining))
                    try:
                        chunk = request.recv(8192)
                    except OSError:
                        return
                    if not chunk:
                        return
                    data += chunk
                head, _, rest = data.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n")[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        try:
                            length = int(value.strip())
                        except ValueError:
                            length = 0
                        break
                remaining_body = min(max(length, 0), 262144) - len(rest)
                while remaining_body > 0:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return
                    request.settimeout(min(0.05, remaining))
                    try:
                        chunk = request.recv(min(65536, remaining_body))
                    except OSError:
                        return
                    if not chunk:
                        return
                    remaining_body -= len(chunk)
            finally:
                try:
                    request.settimeout(1.0)
                except OSError:
                    pass

        def process_request(self, request, client_address):  # type: ignore[override]
            # Acquire one worker slot; if the pool is saturated, answer 503 on
            # the accepted socket and close it without spawning a thread.
            acquired = worker_slots.acquire(blocking=False)
            if not acquired:
                _LOG.warning(json.dumps({"level": "WARN", "event": "worker_pool_saturated",
                                         "client": client_address[0]}, separators=(",", ":")))
                body = b'{"error":"server_busy"}\n'
                try:
                    self._drain_request(request)
                    request.sendall(
                        b"HTTP/1.1 503 Service Unavailable\r\n"
                        b"Content-Type: application/json; charset=utf-8\r\n"
                        b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
                        b"Connection: close\r\n\r\n" + body
                    )
                except OSError:
                    pass
                finally:
                    self.close_request(request)
                return
            try:
                super().process_request(request, client_address)
            except BaseException:
                worker_slots.release()
                raise

        def shutdown_request(self, request):  # type: ignore[override]
            try:
                super().shutdown_request(request)
            finally:
                worker_slots.release()

    server = BoundedThreadingHTTPServer((bind_host, settings.port), Handler)
    server.yuguard_pipeline = pipeline  # type: ignore[attr-defined]
    server.yuguard_policy = policy  # type: ignore[attr-defined]
    server.yuguard_worker_slots = worker_slots  # type: ignore[attr-defined]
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
