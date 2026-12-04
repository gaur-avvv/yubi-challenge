"""YuGuard — runtime verification framework for autonomous AI voice agents.

Design constraints (see docs/ARCHITECTURE.md):
  * Zero third-party runtime dependencies — Python 3.12 standard library only.
  * The core package never imports the HTTP layer; the CLI, tests and
    benchmark all run headless.
  * Every audit row is redacted before it is hashed, and the decision function
    has exactly one failure exit: REVIEW (never ALLOW).
"""

__version__ = "1.0.0"

__all__ = ["__version__"]
