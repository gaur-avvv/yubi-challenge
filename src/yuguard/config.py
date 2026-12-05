"""Runtime configuration, paths and environment policy.

All environment variables are read through this module so that the set of
knobs is discoverable in one place.  Nothing here imports a third-party
package.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Repository layout
# ---------------------------------------------------------------------------

PACKAGE_DIR = Path(__file__).resolve().parent
SRC_DIR = PACKAGE_DIR.parent
REPO_ROOT = SRC_DIR.parent

CONFIG_DIR = REPO_ROOT / "config"
DOCS_DIR = REPO_ROOT / "docs"
MODELS_DIR = REPO_ROOT / "models"
DATA_DIR = REPO_ROOT / "data"
TOOLS_DIR = REPO_ROOT / "tools"
TESTS_DIR = REPO_ROOT / "tests"
WEB_DIR = PACKAGE_DIR / "web"

DEFAULT_POLICY_PATH = CONFIG_DIR / "policy.toml"
DEFAULT_LEDGER_PATH = Path(os.environ.get("YUGUARD_LEDGER", REPO_ROOT / "var" / "yuguard.sqlite3"))
DEFAULT_MODEL_PATH = MODELS_DIR / "tier2_linear.json"
DEFAULT_BENCH_DIR = REPO_ROOT / "bench"

# ---------------------------------------------------------------------------
# Environment flags
# ---------------------------------------------------------------------------


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of the process configuration."""

    ledger_path: Path = DEFAULT_LEDGER_PATH
    policy_path: Path = DEFAULT_POLICY_PATH
    model_path: Path = DEFAULT_MODEL_PATH
    host: str = field(default_factory=lambda: os.environ.get("YUGUARD_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(os.environ.get("YUGUARD_PORT", "8000")))
    api_key: str | None = field(default_factory=lambda: os.environ.get("YUGUARD_API_KEY", "123456") or None)
    pii_salt: str = field(default_factory=lambda: os.environ.get("YUGUARD_PII_SALT", "yuguard-local-salt-v1"))
    enable_tamper_demo: bool = field(default_factory=lambda: _flag("YUGUARD_ENABLE_TAMPER_DEMO"))
    allow_chain_mismatch: bool = field(default_factory=lambda: _flag("YUGUARD_ALLOW_CHAIN_MISMATCH"))
    cors_allowlist: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip() for x in (os.environ.get("YUGUARD_CORS_ALLOWLIST") or "").split(",") if x.strip()
        )
    )
    judge_url: str | None = field(default_factory=lambda: os.environ.get("YUGUARD_JUDGE_URL") or None)
    judge_model: str | None = field(default_factory=lambda: os.environ.get("YUGUARD_JUDGE_MODEL") or None)
    judge_api_key: str | None = field(default_factory=lambda: os.environ.get("YUGUARD_JUDGE_API_KEY") or None)
    log_level: str = field(default_factory=lambda: os.environ.get("YUGUARD_LOG_LEVEL", "INFO"))
    log_json: bool = field(default_factory=lambda: _flag("YUGUARD_LOG_JSON", True))
    max_calls: int = field(default_factory=lambda: int(os.environ.get("YUGUARD_MAX_CALLS", "10000")))
    call_ttl_seconds: float = field(default_factory=lambda: float(os.environ.get("YUGUARD_CALL_TTL_SECONDS", "3600")))
    asr_min_conf: float = field(default_factory=lambda: float(os.environ.get("YUGUARD_ASR_MIN_CONF", "0.35")))
    tier2_enabled: bool = field(default_factory=lambda: _flag("YUGUARD_TIER2_ENABLED", True))
    max_workers: int = field(default_factory=lambda: int(os.environ.get("YUGUARD_MAX_WORKERS", "64")))
    request_timeout_seconds: float = field(default_factory=lambda: float(os.environ.get("YUGUARD_REQUEST_TIMEOUT", "10")))
    # Per-IP requests per minute; <= 0 disables the limiter.  The default is
    # deliberately high so ordinary test and demo traffic is never throttled.
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.environ.get("YUGUARD_RATE_LIMIT_PER_MINUTE", "6000")))

    @property
    def tamper_demo_enabled(self) -> bool:
        """Tamper demo is env-gated and additionally requires an explicit request."""
        return self.enable_tamper_demo


def load_settings() -> Settings:
    """Return the current process settings (re-read on every call)."""

    return Settings()
