"""Move an existing vault to the Pi Brain layout: ``Assistant/Profile.md`` and ``Assistant/Memory/``.

A dry run by default: it prints each move and relink and writes nothing. ``--apply`` does them.
It refuses if a target already exists. A note changes only in the link targets that moved
(wiki links and embeds); every other byte stays. Safe to run again. Stop the hub first.
"""

import argparse
import os
import re
import sys
from pathlib import Path

from va_contracts.hub import NoteType

from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE

_OLD_FOLDERS = {
    NoteType.person: "People",
    NoteType.place: "Places",
    NoteType.preference: "Preferences",
    NoteType.event: "Events",
}
# The target of a wiki link or embed, up to its ``#``, ``|``, escaped ``|`` or ``]]``.
_TARGET = re.compile(rb"(\[\[)([^\[\]|#\\\r\n]+)(?=[#|\\\]])")


def plan_moves(vault: Path) -> dict[str, str]:
    """Old path -> new path, for each file that is still where it was."""
    moves = {"Assistant/Profile.md": PROFILE}
    for kind, old in _OLD_FOLDERS.items():
        folder = vault / "Assistant/Memory" / old
        if folder.is_dir():
            for path in sorted(p for p in folder.iterdir() if p.is_file()):
                moves[f"Assistant/Memory/{old}/{path.name}"] = f"{MEMORY_FOLDERS[kind]}/{path.name}"
    return {old: new for old, new in moves.items() if (vault / old).is_file()}


def relink(data: bytes, links: dict[str, str]) -> tuple[bytes, list[tuple[str, str]]]:
    """``data`` with the moved link targets replaced, and the (old, new) of each."""
    done: list[tuple[str, str]] = []

    def swap(match: re.Match[bytes]) -> bytes:
        target = match.group(2).decode("utf-8", "replace")
        key = target.strip().removesuffix(".md")
        new = links.get(key)
        if new is None:
            return match.group(0)
        suffix = ".md" if target.strip().endswith(".md") else ""
        done.append((target, new + suffix))
        return match.group(1) + (new + suffix).encode()

    return _TARGET.sub(swap, data), done


def _notes(vault: Path):
    for path in sorted(vault.rglob("*.md")):
        rel = path.relative_to(vault)
        if not any(part.startswith(".") for part in rel.parts):
            yield path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("vault", type=Path)
    parser.add_argument("--apply", action="store_true", help="write; the default only prints")
    args = parser.parse_args(argv)
    vault: Path = args.vault

    moves = plan_moves(vault)
    clashes = [new for new in moves.values() if (vault / new).exists()]
    if clashes:
        print("refusing: already exists:", *clashes, sep="\n  ", file=sys.stderr)
        return 1
    links = {old.removesuffix(".md"): new.removesuffix(".md") for old, new in moves.items()}

    for path in _notes(vault):
        data = path.read_bytes()
        new_data, done = relink(data, links)
        for old, new in done:
            print(f"relink {path.relative_to(vault).as_posix()}: [[{old}]] -> [[{new}]]")
        if done and args.apply:
            tmp = path.with_name(f".{path.name}.migrate")
            tmp.write_bytes(new_data)
            os.replace(tmp, path)
    for old, new in moves.items():
        print(f"move {old} -> {new}")
        if args.apply:
            (vault / new).parent.mkdir(parents=True, exist_ok=True)
            os.rename(vault / old, vault / new)
    if args.apply:
        for old in {Path(old).parent for old in moves}:
            try:
                (vault / old).rmdir()  # only when now empty
            except OSError:
                pass
        for old in (Path("Assistant/Memory"),):
            try:
                (vault / old).rmdir()
            except OSError:
                pass
    elif moves:
        print("dry run: nothing written; add --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
