"""Measure lexical overlap between independent JSONL training and eval sets."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

_TOKEN = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def load_texts(path: Path) -> list[str]:
    texts = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            text = row["text"]
            if not isinstance(text, str):
                raise ValueError("text must be a string")
            texts.append(text)
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            raise ValueError(f"{path}:{line_number}: invalid JSONL row: {exc}") from exc
    if not texts:
        raise ValueError(f"no text rows in {path}")
    return texts


def tokens(texts: list[str]) -> list[str]:
    return [token.lower() for text in texts for token in _TOKEN.findall(text)]


def ngrams(sequence: list[str], size: int = 5) -> set[tuple[str, ...]]:
    return {tuple(sequence[i:i + size]) for i in range(max(0, len(sequence) - size + 1))}


def measure_texts(train_texts: list[str], eval_texts: list[str]) -> dict[str, float | int | bool]:
    if not train_texts or not eval_texts:
        raise ValueError("training and eval text lists must both be non-empty")
    train, heldout = tokens(train_texts), tokens(eval_texts)
    train_set, eval_set = set(train), set(heldout)
    union = train_set | eval_set
    token_jaccard = len(train_set & eval_set) / len(union) if union else 0.0
    train_grams = set().union(*(ngrams(_TOKEN.findall(text.lower())) for text in train_texts))
    eval_grams = set().union(*(ngrams(_TOKEN.findall(text.lower())) for text in eval_texts))
    containment = len(train_grams & eval_grams) / len(eval_grams) if eval_grams else 0.0
    return {"train_tokens": len(train), "eval_tokens": len(heldout),
            "token_jaccard": token_jaccard, "fivegram_containment": containment,
            "pass": token_jaccard <= 0.15 and containment <= 0.30}


def audit(train_path: Path, eval_path: Path) -> dict[str, float | int | bool]:
    return measure_texts(load_texts(train_path), load_texts(eval_path))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("train", type=Path)
    parser.add_argument("eval", type=Path)
    args = parser.parse_args()
    result = audit(args.train, args.eval)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
