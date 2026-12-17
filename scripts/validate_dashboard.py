"""Check that no file was cut short: every module parses and none holds a truncation placeholder.

Run from anywhere: python scripts/validate_dashboard.py
"""

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
paths = [REPO / "bot.py", *sorted((REPO / "spinback").rglob("*.py"))]
for path in paths:
    text = path.read_text(encoding="utf-8")
    lowered = text.lower()
    assert (
        "more lines in file" not in lowered
        and "todo: implement" not in lowered
        and "pass  # placeholder" not in lowered
    ), path
    ast.parse(text, filename=str(path))
print(f"AST validation passed for {len(paths)} files; no truncation placeholders found")
