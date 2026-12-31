"""Where the hub keeps things in the vault (the Pi Brain layout), and the generated ``index.md``."""

from pathlib import Path

from va_contracts.hub import NoteType

PROFILE = "me/me.md"
MEMORY_FOLDERS = {
    NoteType.person: "people",
    NoteType.place: "places",
    NoteType.preference: "preferences",
    NoteType.event: "events",
}
INBOX = "inbox"
LOG = "Log"  # day summaries
PROJECTS = "projects"
NOTES = "Notes"
STUDY = "Study"
INDEX = "index.md"
# The folders the index lists, in this order.
INDEX_FOLDERS = (
    "me",
    "projects",
    "people",
    "topics",
    "activities",
    "comparisons",
    "places",
    "preferences",
    "events",
)

_README = """# Vault

Start here. Everything the assistant knows is in this vault as plain Markdown.

- `index.md` is a map of every page, by folder. The hub rebuilds it each night.
- `me/` is about you: `me.md` is the profile.
- `people/`, `places/`, `preferences/`, `events/` hold facts the assistant saved.
- `projects/`, `topics/`, `activities/`, `comparisons/` are pages for you and your agents.
- `inbox/` holds free text waiting for you to file.
- `Notes/` and `Tasks/` are your own notes and reminders.
- `Study/` holds your study notes.
- `Log/` holds day summaries.
- `Assistant/` is the hub's own machinery. Leave it alone.
"""

_AGENTS = """# Agents

How to use this vault.

## Read order

1. `README.md`
2. `index.md`
3. The pages you need, starting with `me/me.md`.

## Writing

- Change memory only with `write_memory`. It saves at once, so send only what the user said or
  confirmed.
- Change a page with `replace_document`: read it first, and send back its `version`.
- Put anything else in `inbox/` with `add_to_inbox`.
- Never edit `me/` or `people/` pages directly.

## Privacy

- Do not copy private facts from `me/` into replies to anyone but the user.
"""

SEEDS = {
    "README.md": _README,
    "AGENTS.md": _AGENTS,
}


def is_memory(rel: str) -> bool:
    """Whether ``rel`` is the profile or a fact note, which only the memory writer changes."""
    folded = rel.casefold()
    return folded == PROFILE or folded.split("/")[0] in MEMORY_FOLDERS.values()


GENERATED = "---\ngenerated: true\n---\n"


def _link(folder: str, stem: str) -> str:
    # By path: a user's own "Me" note would otherwise take the profile's link.
    return "me/me|me" if f"{folder}/{stem}.md" == PROFILE else stem


def build_index(vault: Path) -> str:
    """The text of ``index.md``: a link to each page directly in the index folders."""
    lines = [GENERATED + "# Index", ""]
    for folder in INDEX_FOLDERS:
        try:
            stems = sorted(
                (
                    p.stem
                    for p in (vault / folder).iterdir()
                    if p.suffix == ".md" and not p.name.startswith(".") and p.is_file()
                ),
                key=str.casefold,
            )
        except OSError:
            continue
        if stems:
            lines += [f"## {folder}", *(f"- [[{_link(folder, stem)}]]" for stem in stems), ""]
    return "\n".join(lines)
