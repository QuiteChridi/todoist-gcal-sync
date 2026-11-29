"""Check a release tag against the project version and print its changelog section.

The release workflow runs this before publishing anything:

    python3 scripts/release_notes.py vX.Y.Z > notes.md

It exits non-zero, publishing nothing, when the tag isn't `v` plus the
version in `pyproject.toml`, or `CHANGELOG.md` has no notes for that version.
"""

import re
import sys
import tomllib
from pathlib import Path


class ReleaseRefused(Exception):
    pass


def release_notes(tag: str, pyproject_text: str, changelog_text: str) -> str:
    """Return the changelog section of the version `tag` names."""
    version = tomllib.loads(pyproject_text)["project"]["version"]
    if tag != f"v{version}":
        raise ReleaseRefused(f"tag {tag} doesn't match pyproject.toml's version {version}")
    heading = re.compile(rf"^## \[{re.escape(version)}\]")
    # The next version's heading, or the link definitions closing the file.
    end = re.compile(r"^(## |\[[^\]]+\]: )")
    section: list[str] = []
    inside = False
    for line in changelog_text.splitlines():
        if inside and end.match(line):
            break
        if inside:
            section.append(line)
        elif heading.match(line):
            inside = True
    notes = "\n".join(section).strip()
    if not notes:
        raise ReleaseRefused(f"CHANGELOG.md has no notes for {version}")
    return notes + "\n"


def main() -> None:
    [tag] = sys.argv[1:]
    root = Path(__file__).resolve().parent.parent
    try:
        notes = release_notes(
            tag,
            (root / "pyproject.toml").read_text(encoding="utf-8"),
            (root / "CHANGELOG.md").read_text(encoding="utf-8"),
        )
    except ReleaseRefused as refusal:
        sys.exit(f"release refused: {refusal}")
    sys.stdout.write(notes)


if __name__ == "__main__":
    main()
