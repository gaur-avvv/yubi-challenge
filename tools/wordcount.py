"""Count words in a Markdown deliverable and enforce the challenge limit."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

_WORD = re.compile(r"[\w]+(?:[’'-][\w]+)*", re.UNICODE)


def count_words(path: Path) -> int:
    return len(_WORD.findall(path.read_text(encoding="utf-8")))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--max", type=int, default=800)
    args = parser.parse_args()
    count = count_words(args.path)
    print(f"{count} words (limit {args.max})")
    return 0 if count <= args.max else 1


if __name__ == "__main__":
    raise SystemExit(main())
