#!/usr/bin/env python3
"""Generate changelog.json from git tags for the Telegram Mini App.

Reads annotated git tags (CalVer format), extracts their messages,
and writes a JSON file that the webapp serves as the changelog.

Usage:
    python scripts/generate_changelog.py
"""

import json
import subprocess
import sys
from pathlib import Path

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "src" / "webapp" / "changelog.json"
MAX_TAGS = 20


def get_tags() -> list[dict]:
    """Read git tags sorted by CalVer (newest first), return changelog entries."""
    result = subprocess.run(
        ["git", "tag", "-l", "--sort=-version:refname", "--format=%(tag)|||%(contents)"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Error running git tag: {result.stderr}", file=sys.stderr)
        sys.exit(1)

    entries = []
    current_tag = None
    current_lines: list[str] = []

    for line in result.stdout.splitlines():
        if "|||" in line:
            # Save previous tag
            if current_tag:
                entries.append(_make_entry(current_tag, current_lines))
            parts = line.split("|||", 1)
            current_tag = parts[0].strip()
            first_line = parts[1].strip() if len(parts) > 1 else ""
            current_lines = [first_line] if first_line else []
        else:
            # Continuation line of current tag's message
            if current_tag:
                stripped = line.strip()
                if stripped:
                    current_lines.append(stripped)

    # Don't forget the last tag
    if current_tag:
        entries.append(_make_entry(current_tag, current_lines))

    return entries[:MAX_TAGS]


def _make_entry(tag: str, lines: list[str]) -> dict:
    """Build a changelog entry from a tag name and message lines."""
    # CalVer tag like "2026.03.03" or "2026.03.03.2" -> date "2026.03.03"
    parts = tag.split(".")
    date = ".".join(parts[:3]) if len(parts) >= 3 else tag
    return {
        "version": tag,
        "date": date,
        "entries": [line for line in lines if line],
    }


def main():
    entries = get_tags()
    if not entries:
        print("No git tags found, writing empty changelog.", file=sys.stderr)
        entries = []

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n")
    print(f"Wrote {len(entries)} releases to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
