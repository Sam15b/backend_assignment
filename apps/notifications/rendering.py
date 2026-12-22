"""Placeholder parsing (``{{first_name}}``) and rendering."""

import re

VAR_RE = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")


def extract_variables(*texts: str | None) -> list[str]:
    """Variable names in order of first appearance, de-duplicated."""
    seen: dict[str, None] = {}
    for text in texts:
        for match in VAR_RE.finditer(text or ""):
            seen.setdefault(match[1], None)
    return list(seen)
