"""Link the entity names in facts already under ``Assistant/Memory/``, as the writer now does.

A dry run by default: it prints the diff and writes nothing. ``--apply`` writes, on the
writer's safe path: only the fact lines change, a note changed in the last few seconds is
skipped, and each fact is logged in the Changelog. Safe to run again.

It builds its own throwaway index and never opens the hub's. Run it on the machine that
holds the vault.
"""

import argparse
import difflib
import sys
import tempfile
import time
from pathlib import Path

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer, is_ignored
from v4ult_hub.store import Store
from v4ult_hub.writer import linked_fact, list_items

_SOURCE = "backfill_links"
_FOLDERS = {"People": "person", "Places": "place", "Preferences": "preference", "Events": "event"}


def link_note(store: Store, vault: Path, rel: str, text: str) -> tuple[str, list[str]]:
    """The note's new text and the facts that changed, as they read before.

    Edits the content of fact lines in place: every other byte stays, whatever the
    frontmatter or line endings look like.
    """
    lines = text.split("\n")
    body = vaultio.split_note(text)[3].split("\n")
    first = len(lines) - len(body)  # the body is always the tail of the note
    changed = []
    for number, (_, fact) in list_items(body).items():
        line = lines[first + number]
        kept = line.removesuffix("\r")
        end = line[len(kept) :]
        linked = linked_fact(store, vault, fact, rel)
        if linked != fact and kept.endswith(fact):
            lines[first + number] = kept[: len(kept) - len(fact)] + linked + end
            changed.append(fact)
    return "\n".join(lines), changed


def _memory_notes(vault: Path) -> list[tuple[str, str]]:
    """``(path, type)`` of the real files directly in the memory folders."""
    root = vault.resolve()
    found = []
    for folder, kind in _FOLDERS.items():
        for path in sorted((vault / "Assistant/Memory" / folder).glob("*")):
            rel = path.relative_to(vault).as_posix()
            # Through a symlink, "inside Assistant/" could be one of the user's notes.
            if path.is_file() and not is_ignored(rel) and path.resolve() == root / rel:
                found.append((rel, kind))
    return found


def run(settings: HubSettings, store: Store, indexer: Indexer, apply: bool) -> int:
    vault = settings.vault_path
    notes = facts = skipped = 0
    for rel, kind in _memory_notes(vault):
        path = vault / rel
        try:
            text, digest = vaultio.read_file(path)
            if text is None:
                continue
            new, changed = link_note(store, vault, rel, text)
            if not changed:
                continue
            diff = difflib.unified_diff(
                text.splitlines(), new.splitlines(), f"a/{rel}", f"b/{rel}", lineterm=""
            )
            print("\n".join(diff))
            if apply:
                # After the read: an edit before it shows up here, one after it in the hash.
                if vaultio.is_human_recent(
                    path, indexer, time.time(), settings.human_edit_grace_s, vault=vault
                ):
                    reason = "edited just now"
                elif not vaultio.atomic_write(path, new, digest, indexer, vault=vault):
                    reason = "changed while linking"
                else:
                    reason = None
                if reason:
                    print(f"SKIPPED {rel}: {reason}")
                    skipped += 1
                    continue
        except UnicodeDecodeError:
            print(f"SKIPPED {rel}: not valid UTF-8")
            skipped += 1
            continue
        except OSError as error:
            print(f"SKIPPED {rel}: {error.strerror or type(error).__name__}")
            skipped += 1
            continue
        notes += 1
        facts += len(changed)
        if apply:
            for fact in changed:
                try:
                    vaultio.append_changelog(
                        vault, "link", f"{kind}/{path.stem}", fact, _SOURCE, time.time
                    )
                except OSError as error:  # the note is written all the same
                    print(f"NOTE {rel}: changed but not logged: {error.strerror}")
    verb = "changed" if apply else "would change (dry run: nothing written)"
    print(f"{notes} notes, {facts} facts {verb}; {skipped} skipped")
    return 1 if skipped else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="write the changes shown")
    args = parser.parse_args(argv)
    if not args.vault.is_dir():
        parser.error(f"no such vault: {args.vault}")
    sys.stdout.reconfigure(errors="replace")
    with tempfile.TemporaryDirectory(prefix="v4ult-backfill-") as data:
        settings = HubSettings(vault_path=args.vault, data_dir=Path(data), token="unused")
        embedder = HashEmbedder()  # search is not used: no model to load
        store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)
        indexer = Indexer(settings, store, embedder)
        try:
            # The whole vault: a namesake anywhere decides where a link would lead. Not
            # full_reindex, which would count every note as just changed.
            for path in sorted(args.vault.rglob("*.md")):
                rel = path.relative_to(args.vault).as_posix()
                if path.is_file() and not is_ignored(rel):
                    indexer.index_path(rel)
            return run(settings, store, indexer, args.apply)
        finally:
            store.close()  # Windows cannot delete an open database


if __name__ == "__main__":
    raise SystemExit(main())
