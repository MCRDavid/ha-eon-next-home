"""Build scripts/get_api_key.bookmarklet.txt from scripts/get_api_key.js.

Run after changing get_api_key.js:  python scripts/make_bookmarklet.py
tests/test_bookmarklet.py fails if the two get out of step.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

SCRIPTS = Path(__file__).parent
SOURCE = SCRIPTS / "get_api_key.js"
TARGET = SCRIPTS / "get_api_key.bookmarklet.txt"
# Characters left readable; everything else (spaces, quotes, newlines, %, #) is encoded
SAFE = "()[]{}=>;,.:!?&|'+-*/_~$`@"


def build(source: str) -> str:
    """Drop comment lines and indentation, then encode as a javascript: URL."""
    lines = [line.strip() for line in source.splitlines()]
    code = "\n".join(line for line in lines if line and not line.startswith("//"))
    return "javascript:" + quote(code, safe=SAFE)


if __name__ == "__main__":
    TARGET.write_text(build(SOURCE.read_text(encoding="utf-8")) + "\n", encoding="utf-8")
    print(f"Wrote {TARGET.name}")
