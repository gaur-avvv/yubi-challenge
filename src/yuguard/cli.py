"""Command-line entry points that remain usable without the HTTP layer."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .policy_compiler import load_policy


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yuguard", description="Offline recovery-call runtime guard")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="start the stdlib threaded API server")
    sub.add_parser("verify", help="verify the local audit hash chain")
    sub.add_parser("policy", help="compile and summarize the policy")
    sub.add_parser("test", help="run stdlib unittest suite")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings()
    if args.command == "policy":
        policy = load_policy(settings.policy_path)
        print(json.dumps({"version": policy.version, "rules": len(policy.rules), "policy_hash": policy.policy_hash}, indent=2))
        return 0
    if args.command == "verify":
        from .audit_ledger import AuditLedger
        audit = AuditLedger(settings.ledger_path)
        try:
            result = audit.verify()
        finally:
            audit.close()
        print(json.dumps(result, indent=2))
        return 0 if result.get("valid") else 1
    if args.command == "serve":
        from .api.server import serve
        serve(settings)
        return 0
    if args.command == "test":
        import unittest
        root = Path(__file__).resolve().parents[2]
        suite = unittest.defaultTestLoader.discover(str(root / "tests"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
