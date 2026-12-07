"""Move a vault to the Pi Brain layout: ``Assistant/Profile.md`` and ``Assistant/Memory/``.

Deploy order: stop the hub, pull, let the vault sync, run this (a dry run first, then
``--apply``), then start the hub. A restarted new hub has already seeded ``me/me.md``; that
untouched seed is replaced by the old profile.

A dry run by default: it prints each move and relink and writes nothing. ``--apply`` does them.
It refuses if a target already exists, unless that is an untouched seed. A note changes only in
the link targets that moved (wiki links and embeds); every other byte stays. Links it cannot
tell are the moved notes (bare names, other case, Markdown-style) are listed, never changed.
Safe to run again.
"""

import argparse
import os
import re
import sys
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from va_contracts.hub import NoteType

from v4ult_hub import vaultio
from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE

_OLD_FOLDERS = {
    NoteType.person: "People",
    NoteType.place: "Places",
    NoteType.preference: "Preferences",
    NoteType.event: "Events",
}
# The target of a wiki link or embed, up to its ``#``, ``|``, escaped ``|`` or ``]]``.
_TARGET = re.compile(rb"(\[\[)([^\[\]|#\\\r\n]+)(?=[#|\\\]])")
_MD_LINK = re.compile(rb"\]\(<?([^)>\r\n]+)")
_DATE = r"\d{4}-\d{2}-\d{2}"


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
        raw = match.group(2).decode("utf-8", "replace")
        target = raw.strip()
        new = links.get(target.removesuffix(".md"))
        if new is None:
            return match.group(0)
        suffix = ".md" if target.endswith(".md") else ""
        done.append((target, new + suffix))
        lead, trail = raw[: len(raw) - len(raw.lstrip())], raw[len(raw.rstrip()) :]
        return match.group(1) + (lead + new + suffix + trail).encode()

    return _TARGET.sub(swap, data), done


def unrelinked(data: bytes, links: dict[str, str]) -> list[str]:
    """Links that may point at a moved note but that ``relink`` leaves as they are."""
    exact = {old.casefold(): old for old in links}
    renamed = {PurePosixPath(o).name: PurePosixPath(n).name for o, n in links.items()}
    found = []
    for match in _TARGET.finditer(data):
        target = match.group(2).decode("utf-8", "replace").strip()
        key = target.removesuffix(".md").removesuffix(".MD")
        other_case = key.casefold() in exact and target.removesuffix(".md") != exact[key.casefold()]
        if other_case or renamed.get(key, key) != key:  # a bare name whose file got a new name
            found.append(f"[[{target}]]")
    for match in _MD_LINK.finditer(data):
        target = unquote(match.group(1).decode("utf-8", "replace")).strip()
        if target.casefold().removesuffix(".md") in exact:
            found.append(f"]({target})")
    return found


def _is_seed(vault: Path, rel: str) -> bool:
    """Whether ``rel`` still holds exactly what the hub seeded, whatever the day."""
    seed = vaultio._SEEDS.get(rel)
    path = vault / rel
    if seed is None or not path.is_file():
        return False
    pattern = re.escape(seed).replace(re.escape("{today}"), _DATE)
    return re.fullmatch(pattern, path.read_bytes().decode("utf-8", "replace")) is not None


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
    clashes = [n for n in moves.values() if (vault / n).exists() and not _is_seed(vault, n)]
    if clashes:
        print("refusing: already exists:", *clashes, sep="\n  ", file=sys.stderr)
        return 1
    links = {old.removesuffix(".md"): new.removesuffix(".md") for old, new in moves.items()}

    for path in _notes(vault):
        data = path.read_bytes()
        new_data, done = relink(data, links)
        name = path.relative_to(vault).as_posix()
        for old, new in done:
            print(f"relink {name}: [[{old}]] -> [[{new}]]")
        for link in unrelinked(data, links):
            print(f"not relinked: {name}: {link}")
        if done and args.apply:
            tmp = path.with_name(f".{path.name}.migrate")
            tmp.write_bytes(new_data)
            os.replace(tmp, path)
    for old, new in moves.items():
        print(f"move {old} -> {new}")
        if args.apply:
            (vault / new).parent.mkdir(parents=True, exist_ok=True)
            (vault / new).unlink(missing_ok=True)  # only an untouched seed gets this far
            os.rename(vault / old, vault / new)
    if args.apply:
        for folder in {Path(old).parent for old in moves} | {Path("Assistant/Memory")}:
            try:
                (vault / folder).rmdir()  # only when now empty
            except OSError:
                pass
    elif moves:
        print("dry run: nothing written; add --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
