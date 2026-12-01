"""Import an Apple Notes export (Markdown files and Attachments/) into the vault.

A dry run unless --apply. Run it on the machine that holds the vault: notes go through
the hub's API, attachments are copied into the vault because the API takes only notes.
Nothing is overwritten. Safe to repeat: what was imported before is skipped.

The export has no dates, so the hub stamps the day of the import.

Link suggestions are written to --preview. They change nothing unless the approved ones
come back through --links, and then only in notes that this run creates.

Exits 1 if anything was left out or is broken, 2 if nothing could be started.
"""

import argparse
import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import httpx

from v4ult_hub.autolink import link_fact
from v4ult_hub.indexer import is_ignored
from v4ult_hub.notes import extract_links, fold_name, link_stem
from v4ult_hub.vault_models import DocumentCreate, DocumentResponse, WriteResult
from v4ult_hub.vaultio import sanitize_name
from v4ult_hub.writer import one_line

SOURCE = "apple-notes-import"
FOLDER = "Notes"
# Beside the notes, so the export's relative "Attachments/..." references need no rewrite.
ATTACHMENTS = "Attachments"
_REF = re.compile(r"!?\[[^\]\n]*\]\(\s*<?([^)\n>]+?)>?\s*\)")
_NEW_LINK = re.compile(r"\[\[([^\[\]|]+)(?:\|([^\[\]]+))?\]\]")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
_HEADING = re.compile(r"\s{0,3}#{1,6}(\s|$)")
_LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
_SMALL = 1024


@dataclass
class Note:
    name: str  # file name in the export
    title: str = ""
    text: str = ""
    status: str = "would import"
    detail: str = ""
    odd: list[str] = field(default_factory=list)

    @property
    def path(self) -> str:
        return f"{FOLDER}/{sanitize_name(self.title)}.md"


@dataclass
class Attachment:
    name: str
    data: bytes
    status: str = "would copy"

    @property
    def path(self) -> str:
        return f"{FOLDER}/{ATTACHMENTS}/{self.name}"


# ---------------------------------------------------------------- reading


def _repaired(name: str) -> str:
    """``name`` as it was before an unzip read its UTF-8 bytes as code page 437."""
    try:
        return name.encode("cp437").decode("utf-8")
    except UnicodeError:
        return name


def load(export: Path, titles: dict[str, str]) -> tuple[list[Note], list[Attachment], list[str]]:
    """The notes, the attachments, and every other entry of the export."""
    notes, attachments, other = [], [], []
    for path in sorted(export.rglob("*")):
        if path.is_dir():
            continue
        parts = path.relative_to(export).parts
        if len(parts) == 2 and parts[0] == ATTACHMENTS and not parts[1].startswith("."):
            attachments.append(Attachment(parts[1], path.read_bytes()))
        elif len(parts) == 1 and path.suffix.lower() == ".md" and not parts[0].startswith("."):
            notes.append(_note(path, titles.get(path.name)))
        else:
            other.append("/".join(parts))
    unknown = titles.keys() - {note.name for note in notes}
    if unknown:
        raise ValueError(f"--title names no note in the export: {sorted(unknown)!a}")
    taken: dict[str, str] = {}
    for note in notes:
        if note.status != "would import":
            continue
        key = fold_name(note.path)
        if key in taken:
            note.status, note.detail = "clash", f"same title as the export's {taken[key]!a}"
        else:
            taken[key] = note.name
    return notes, attachments, other


def _note(path: Path, title: str | None) -> Note:
    note = Note(path.name, one_line(title if title is not None else path.stem))
    try:
        note.text = path.read_bytes().decode("utf-8")
        file_stem = sanitize_name(note.title)
    except UnicodeDecodeError:
        note.status, note.detail = "failed", "not UTF-8"
        return note
    except ValueError:
        note.status, note.detail = "failed", "title cannot be made into a file name"
        return note
    if file_stem != note.title:
        note.odd.append(f"file name differs from the title: {file_stem!a}")
    if _repaired(note.title) != note.title:
        note.odd.append(f"name looks mangled by the unzip; it likely was {_repaired(note.title)!a}")
    if not note.text.strip():
        note.odd.append("empty note")
    if re.search(r"<[A-Za-z/!]", note.text):
        note.odd.append("holds '<' text that a Markdown viewer may read as HTML (kept as is)")
    return note


def references(text: str) -> list[str]:
    """The attachment names a note points at, in order."""
    found = []
    for target in _REF.findall(text):
        target = unquote(target).removeprefix("./")
        if target.startswith(f"{ATTACHMENTS}/"):
            found.append(target.removeprefix(f"{ATTACHMENTS}/"))
    return list(dict.fromkeys(found))


def attachment_notes(notes: list[Note], attachments: list[Attachment]) -> tuple[list[str], bool]:
    """What is odd about the attachments, and whether a reference is broken."""
    have = {a.name for a in attachments}
    used = {ref for note in notes for ref in references(note.text)}
    lines = [
        f"broken reference in {note.name!a}: {ref!a} is not in the export"
        for note in notes
        for ref in references(note.text)
        if ref not in have
    ]
    broken = bool(lines)
    digests: dict[str, str] = {}
    for item in attachments:
        if item.name not in used:
            lines.append(f"{item.name!a} is referenced by no note (copied anyway)")
        if len(item.data) < _SMALL:
            lines.append(f"{item.name!a} is only {len(item.data)} bytes: it may be blank")
        digest = hashlib.sha256(item.data).hexdigest()
        if digest in digests:
            lines.append(f"{item.name!a} is identical to {digests[digest]!a}")
        digests.setdefault(digest, item.name)
    return lines, broken


# ---------------------------------------------------------------- link suggestions


def vault_notes(vault: Path) -> list[str]:
    """Paths of the user's notes already in the vault: not the hub's own, nothing hidden."""
    found = []
    for path in sorted(vault.rglob("*.[mM][dD]")):
        rel = path.relative_to(vault).as_posix()
        hidden = any(part.startswith(".") for part in rel.split("/"))
        mine = not (hidden or is_ignored(rel) or rel.startswith("Assistant/"))
        if mine and path.is_file():
            found.append(rel)
    return found


def _line_links(line: str, linked: str) -> list[tuple[int, str, str]]:
    """``(column, phrase, link)`` for each link that is in ``linked`` but not in ``line``."""
    found, grown = [], 0
    for match in _NEW_LINK.finditer(linked):
        column = match.start() - grown
        if line.startswith(match[0], column):
            continue  # typed by the user
        phrase = match[2] or match[1]
        found.append((column, phrase, match[0]))
        grown += len(match[0]) - len(phrase)
    return found


def suggest(notes: list[Note], existing: list[str]) -> list[dict]:
    """One suggestion per note and target, at its first usable place. Changes nothing."""
    sources = [n for n in notes if n.status in ("would import", "already imported")]
    paths = dict.fromkeys([*existing, *(n.path for n in sources)])
    targets = [(path, []) for path in paths]
    found = []
    for note in sources:
        done = {link_stem(target) for target in extract_links(note.text)}
        fence = ""
        for number, line in enumerate(note.text.split("\n"), 1):
            marker = _FENCE.match(line)
            if marker:
                if not fence:
                    fence = marker[1]
                elif marker[1].startswith(fence):
                    fence = ""
                continue
            indented = line.startswith(("    ", "\t")) and not _LIST_ITEM.match(line)
            if fence or indented or _HEADING.match(line):
                continue
            bare = line.rstrip("\r")
            linked = link_fact(bare, targets, note.path, lambda path: True)
            for column, phrase, link in _line_links(bare, linked):
                target = link[2:-2].split("|")[0]
                if link_stem(target) in done or _in_reference(bare, column):
                    continue
                done.add(link_stem(target))
                if bare.lstrip().startswith("|"):  # a bare pipe would split a table cell
                    link = link.replace("|", "\\|")
                found.append(
                    {
                        "id": len(found) + 1,
                        "note": note.name,
                        "path": note.path,
                        "line": number,
                        "column": column,
                        "phrase": phrase,
                        "target": target,
                        "link": link,
                        # One ordinary word: likely to match by chance.
                        "common_word": target.isalpha() and not target.isupper(),
                        "context": bare,
                    }
                )
    return found


def _in_reference(line: str, column: int) -> bool:
    """Inside a Markdown link whose text holds brackets, which ``link_fact`` misses."""
    return any(match.start() <= column < match.end() for match in _REF.finditer(line))


def apply_links(notes: list[Note], approved: list[dict]) -> None:
    """Edit the text to be sent. A note whose approved links do not fit is not sent."""
    by_name = {note.name: note for note in notes}
    unknown = sorted({s["note"] for s in approved} - by_name.keys())
    if unknown:
        raise ValueError(f"--links names notes that are not in the export: {unknown!a}")
    for name, note in by_name.items():
        mine = sorted(
            (s for s in approved if s["note"] == name),
            key=lambda s: (s["line"], s["column"]),
            reverse=True,  # right to left, so the earlier places stay put
        )
        lines = note.text.split("\n")
        for item in mine:
            row, start = item["line"] - 1, item["column"]
            end = start + len(item["phrase"])
            if not (0 <= row < len(lines) and lines[row][start:end] == item["phrase"]):
                note.status, note.detail = "failed", f"suggestion {item['id']} no longer fits"
                break
            lines[row] = lines[row][:start] + item["link"] + lines[row][end:]
        else:
            note.text = "\n".join(lines)


# ---------------------------------------------------------------- the hub and the vault


def request_for(note: Note) -> DocumentCreate:
    """The hub writes "# title" itself, so the note's own such line is not sent twice."""
    first, _, rest = note.text.partition("\n")
    # rstrip: Apple Notes ends lines with spaces.
    body = rest if first.rstrip() == f"# {note.title}" else note.text
    return DocumentCreate(
        folder=FOLDER,
        title=note.title,
        type="note",
        body=body,
        frontmatter={"apple_notes_file": note.name},
        source=SOURCE,
    )


def change_to_text(note: Note) -> str:
    """How the text under the frontmatter will differ from the file."""
    request = request_for(note)
    body = request.body.replace("\r\n", "\n").rstrip("\n")
    written = f"# {note.title}\n" + (f"{body}\n" if body.strip() else "")
    if written == note.text:
        return ""
    first, newline, rest = note.text.partition("\n")
    if written == first.rstrip() + newline + rest:
        return "spaces after the heading dropped"
    if written == f"# {note.title}\n{note.text}":
        return "heading line added"
    if written.rstrip("\n") == note.text.rstrip("\n"):
        return "final newline added or trimmed"
    if written == f"# {note.title}\n" + note.text.rstrip("\n") + "\n":
        return "heading line added, final newline added or trimmed"
    return "heading, line endings or blank lines differ"


def _holder(client: httpx.Client, note: Note) -> tuple[str, str]:
    """Is the note's title free, ours from an earlier run, or another note's?"""
    response = client.get(f"/vault/v1/documents/{quote(note.path)}")
    if response.status_code == 404:
        return "would import", ""
    if not response.is_success:
        return "failed", f"checking the title gave status {response.status_code}"
    found = DocumentResponse.model_validate(response.json())
    if found.frontmatter.get("apple_notes_file") == note.name:
        return "already imported", found.path
    return "clash", f"{found.path!a} exists; not overwritten"


def check(client: httpx.Client, vault: Path, notes: list[Note], files: list[Attachment]) -> None:
    """Read-only: what the hub and the vault already hold."""
    for note in notes:
        if note.status == "would import":
            note.status, note.detail = _holder(client, note)
    for item in files:
        target = vault / item.path
        if os.path.lexists(target):
            same = target.is_file() and target.read_bytes() == item.data
            item.status = "already imported" if same else "clash"


def send(client: httpx.Client, vault: Path, notes: list[Note], files: list[Attachment]) -> None:
    proven = False
    for note in notes:
        if note.status != "would import":
            continue
        response = client.post("/vault/v1/documents", json=request_for(note).model_dump())
        if response.status_code == 409:
            note.status, note.detail = _holder(client, note)
            if note.status == "would import":  # the title is held, yet nothing can be read
                note.status, note.detail = "clash", "title already exists"
            continue
        if not response.is_success:  # the body is not printed: it may quote the note
            note.status, note.detail = "failed", f"status {response.status_code}"
            continue
        result = WriteResult.model_validate(response.json())
        note.status = {"applied": "imported"}.get(result.status, result.status)
        note.detail = result.reason or ""
        if result.status == "applied" and not proven:
            if not (vault / result.path).is_file():
                raise ValueError(
                    f"the hub wrote {result.path!a} but it is not under --vault: "
                    "the hub and the vault do not match. Stopped after that one note."
                )
            proven = True
    for item in files:
        if item.status == "would copy":
            item.status = _copy(vault, item)


def _copy(vault: Path, item: Attachment) -> str:
    """Create the file, never replacing one; a half-written one is removed."""
    target = vault / item.path
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.parent.resolve().is_relative_to(vault.resolve()):
        return "failed: the folder leads outside the vault"
    try:
        file = target.open("xb")
    except FileExistsError:
        return "clash"
    try:
        with file:
            file.write(item.data)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return "imported"


# ---------------------------------------------------------------- report


def render(
    notes: list[Note],
    files: list[Attachment],
    other: list[str],
    odd: list[str],
    existing: list[str],
    suggestions: list[dict],
) -> str:
    """The report. No note bodies: those are only in suggestions.json."""
    lines = ["Notes"]
    for note in notes:
        target = note.path if note.status != "failed" else "-"
        parts = [f"{note.status}: {note.name!a} -> {target!a}"]
        if note.detail:
            parts.append(note.detail)
        if note.status == "would import":
            parts.append(change_to_text(note) or "text unchanged")
        lines.append("  " + " | ".join(parts))
        lines += [f"    odd: {text}" for text in note.odd]
        stem = fold_name(Path(note.path).stem) if note.status == "would import" else None
        lines += [
            f"    odd: {path!a} has the same name, so links to it are ambiguous"
            for path in existing
            if stem
            and fold_name(Path(path).stem) == stem
            and fold_name(path) != fold_name(note.path)
        ]
    lines.append("Attachments")
    lines += [f"  {a.status}: {a.path!a} ({len(a.data)} bytes)" for a in files]
    lines += [f"  odd: {text}" for text in odd]
    lines += [f"not imported, neither a note nor an attachment: {name!a}" for name in other]
    for label, items in (("notes", notes), ("attachments", files)):
        counts = Counter(item.status for item in items)
        summary = ", ".join(f"{status} {count}" for status, count in sorted(counts.items()))
        lines.append(f"{label}: {len(items)} total: {summary}")
    common = sum(s["common_word"] for s in suggestions)
    lines.append(f"link suggestions: {len(suggestions)}, of which {common} on a single common word")
    return "\n".join(lines)


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0], allow_abbrev=False)
    parser.add_argument("--export", type=Path, required=True, help="folder with the .md files")
    parser.add_argument("--vault", type=Path, required=True, help="the hub's vault folder")
    parser.add_argument("--url", required=True, help="the hub, as http://host:port")
    parser.add_argument("--apply", action="store_true", help="write; without it, only report")
    parser.add_argument("--links", type=Path, help="approved entries of suggestions.json")
    parser.add_argument("--preview", type=Path, help="folder for report.txt and suggestions.json")
    parser.add_argument(
        "--title", action="append", default=[], metavar="FILE=TITLE", help="rename one note"
    )
    args, extra = parser.parse_known_args(argv)
    if extra:  # never echoed: a stray word may be part of the token
        parser.error("unrecognized arguments")
    token = os.environ.get("V4ULT_HUB_TOKEN", "").strip()
    if not re.fullmatch(r"[!-~]+", token):
        parser.error("set V4ULT_HUB_TOKEN to the hub's token")
    url = urlsplit(args.url)
    if url.scheme not in ("http", "https") or not url.hostname:
        parser.error("--url must be http://host:port")
    if not args.export.is_dir() or not args.vault.is_dir():
        parser.error("--export and --vault must be folders")
    if args.preview and args.preview.resolve().is_relative_to(args.vault.resolve()):
        parser.error("--preview must be outside the vault")
    if any("=" not in pair for pair in args.title):
        parser.error("--title must be FILE=TITLE")
    try:
        notes, files, other = load(args.export, dict(p.split("=", 1) for p in args.title))
        odd, broken = attachment_notes(notes, files)
        approved = json.loads(args.links.read_text(encoding="utf-8")) if args.links else []
        existing = vault_notes(args.vault)
        # trust_env=False: a proxy from the environment must not see the token.
        client = client or httpx.Client(base_url=args.url, timeout=30, trust_env=False)
        client.headers["Authorization"] = f"Bearer {token}"
        probe = client.get("/vault/v1/documents", params={"limit": 1})
        if probe.status_code != 200:
            print(f"the hub refused the request: status {probe.status_code}")
            return 2
        check(client, args.vault, notes, files)
        suggestions = suggest(notes, existing)
        late = sorted(
            {s["note"] for s in approved} & {n.name for n in notes if n.status != "would import"}
        )
        apply_links(notes, approved)
        if args.apply:
            send(client, args.vault, notes, files)
    except httpx.HTTPError as error:  # its text can hold the headers: only the type
        print(f"the hub could not be reached or answered badly: {type(error).__name__}")
        print("some notes may have been written; run again to see which")
        return 2
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"stopped: {error}")
        return 2
    text = render(notes, files, other, odd, existing, suggestions)
    text += "".join(f"\nlinks not applied, the note is not new: {name!a}" for name in late)
    text += "" if args.apply else "\ndry run: nothing was written"
    print(text)
    if args.preview:
        args.preview.mkdir(parents=True, exist_ok=True)
        (args.preview / "report.txt").write_text(text + "\n", encoding="utf-8")
        (args.preview / "suggestions.json").write_text(
            json.dumps(suggestions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    good = ("would import", "would copy", "imported", "already imported")
    left_out = any(item.status not in good for item in [*notes, *files])
    return 1 if left_out or broken or other or late else 0


if __name__ == "__main__":
    raise SystemExit(main())
