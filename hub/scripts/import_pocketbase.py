"""Import a PocketBase JSON export (tasks, notes, items) through the hub's API.

Safe to repeat: a document imported before is skipped. Event facts are merged into
memory notes, so a re-run may restore facts you deleted.
A title held by any other note is a conflict: that record is not in the vault.
Exits 1 if any record was not imported, 2 if nothing could be started.
"""

import argparse
import html
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from va_contracts.hub import MemoryOp, NoteType, WriteMemoryRequest, WriteMemoryResponse

# Pure helpers: the titles must collide here exactly when they would on the hub.
from v4ult_hub.notes import fold_name
from v4ult_hub.vault_models import DocumentCreate, DocumentResponse, WriteResult
from v4ult_hub.vaultio import sanitize_name
from v4ult_hub.writer import one_line

SOURCE = "pocketbase-import"
COLLECTIONS = ("tasks", "notes", "items")
_ITEM_KINDS = ("checklist", "link", "information", "other", "event")
_EXISTS = "title already exists"
# One or two digits: "2026. A good year" is not a numbered list.
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d{1,2}[.)])\s+")

# Only these are markup. Anything else in angle brackets is text and stays.
_BLOCK = "p|h[1-6]|ul|ol|dl|blockquote|pre|table"
_LINE = "br|hr|div|li|tr|dt|dd|section|article|header|footer|nav|main|figure|figcaption|caption"
_INLINE = (
    "a|abbr|b|cite|code|col|colgroup|del|em|font|i|img|ins|mark|q|s|small|span|strike|strong|"
    "sub|sup|tbody|td|tfoot|th|thead|u|html|head|body|meta|title|link"
)
_ATTRS = r"""(?:"[^"]*"|'[^']*'|[^'"<>])*"""
_IS_HTML = re.compile(
    rf"</(?:{_BLOCK}|{_LINE}|{_INLINE})\s*>|<(?:br|hr|img)\b{_ATTRS}>", re.IGNORECASE
)
_HIDDEN_OPEN = re.compile(rf"<!--|<(script|style)\b{_ATTRS}>", re.IGNORECASE)
_HIDDEN_CLOSE = {
    "!": re.compile("-->"),
    "script": re.compile(r"</script\s*>", re.IGNORECASE),
    "style": re.compile(r"</style\s*>", re.IGNORECASE),
}
_ANCHOR_CLOSE = re.compile(r"</a\s*>", re.IGNORECASE)
_ANCHOR = re.compile(rf"<a(?=[\s/>])({_ATTRS})>(.*?)</a\s*>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(rf"<(/?)({_BLOCK}|{_LINE}|{_INLINE})(?=[\s/>])({_ATTRS})>", re.IGNORECASE)


class _Bad(ValueError):
    """Why a record or a file cannot be imported, in words safe to print."""


@dataclass
class Entry:
    """One record, and what to send for it."""

    collection: str
    record_id: str
    kind: str  # task, note, an item's kind, or "item" if that is unknown
    title: str = ""
    created: str = ""
    request: DocumentCreate | WriteMemoryRequest | None = None
    error: str = ""


@dataclass
class Result:
    entry: Entry
    status: str  # imported, merged, skipped, conflict, deferred, failed, not sent, would import
    detail: str = ""
    path: str = ""


# ---------------------------------------------------------------- text


def _attribute(attrs: str, name: str) -> str:
    found = re.search(
        rf"""(?<![\w-]){name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", attrs, re.IGNORECASE
    )
    return next((value for value in found.groups() if value is not None), "") if found else ""


def _link(match: re.Match) -> str:
    href, text = _attribute(match[1], "href"), match[2]
    if not href or href.startswith(("#", "javascript:")) or href == text.strip():
        return f"<span>{text}</span>"
    return f"<span>{text} ({href})</span>"


def _links(text: str) -> str:
    # Only up to the last "</a>": past it, every "<a" would scan to the end for nothing.
    end = 0
    for found in _ANCHOR_CLOSE.finditer(text):
        end = found.end()
    return _ANCHOR.sub(_link, text[:end]) + text[end:]


def _drop_hidden(text: str) -> str:
    """Without comments, scripts and styles, in one pass. An unclosed one stays."""
    kept, done, unclosed = [], 0, set()
    for opener in _HIDDEN_OPEN.finditer(text):
        kind = (opener[1] or "!").lower()
        if opener.start() < done or kind in unclosed:
            continue
        closer = _HIDDEN_CLOSE[kind].search(text, opener.end())
        if closer is None:  # none further on either: never search for this kind again
            unclosed.add(kind)
            continue
        kept.append(text[done : opener.start()])
        done = closer.end()
    return "".join([*kept, text[done:]])


def _inert(text: str) -> str:
    """No tag or comment can start in ``text``: Obsidian renders raw HTML, iframes too."""
    return re.sub(r"<(?=[A-Za-z/!])", "&lt;", text)


def _tag(match: re.Match) -> str:
    closing, name, attrs = match[1], match[2].lower(), match[3]
    if name == "img":
        src = _attribute(attrs, "src")
        src = "" if src.startswith("data:") else src
        alt = _attribute(attrs, "alt")
        return f"{alt} ({src})" if alt and src else alt or src
    if name == "li":
        return "" if closing else "\n- "
    if name in ("td", "th"):
        return " " if closing else ""
    if re.fullmatch(_BLOCK, name):
        return "\n\n"
    return "\n" if re.fullmatch(_LINE, name) else ""


def plain_text(content: str) -> str:
    """``content`` as text: HTML loses its markup, anything else is returned as typed."""
    content = content.replace("\r\n", "\n")
    if not _IS_HTML.search(content):
        return content.rstrip()
    text = re.sub(r"\n[ \t]+(?=<)", "\n", _drop_hidden(content))  # source indentation
    text = _TAG.sub(_tag, _links(text))
    text = html.unescape(text).replace("\xa0", " ")  # last: "&lt;p&gt;" is text
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"(?m)^-\n+", "- ", text)  # a paragraph inside a list item
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


def local_date(value: str, zone: tzinfo | None = None) -> str:
    """The day of a stored instant, here by default. Unreadable text comes back as it is."""
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(zone).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return value


def _plain_date(value: str) -> str:
    """The day of a date-only field, stored as UTC midnight: no time zone applies."""
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return value


# ---------------------------------------------------------------- mapping


def _text(record: dict, key: str) -> str:
    value = record.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _Bad(f"{key} is not text")
    return value


def _rows(data: dict, key: str) -> list[dict]:
    rows = data.get(key) or []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise _Bad(f"data.{key} is not a list of objects")
    return rows


def _tags(record: dict) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in _text(record, "tags").split(",") if t.strip()))


def _extras(record: dict) -> tuple[str, list[str], list[tuple[str, bool]]]:
    """An item's content, its ``key: value`` lines and its checklist."""
    data = record.get("data") or {}
    if not isinstance(data, dict):
        raise _Bad("data is not an object")
    url = one_line(_text(data, "url"))
    lines = [f"url: {url}"] if url else []
    for row in _rows(data, "fields"):
        key, value = (one_line(str(row.get(name) or "")) for name in ("key", "value"))
        if key or value:
            lines.append(f"{key}: {value}")
    checklist = [
        (one_line(_text(row, "text")), row.get("done") is True) for row in _rows(data, "checklist")
    ]
    content = _text(record, "content").replace("\r\n", "\n").strip("\n")
    return content, lines, [(text, done) for text, done in checklist if text]


def _document(entry: Entry, record: dict, folder: str, kind: str, body: str, **meta) -> None:
    meta["tags"] = _tags(record)
    meta["pocketbase_id"] = entry.record_id
    meta["pocketbase_created"] = entry.created
    entry.request = DocumentCreate(
        folder=folder,
        title=entry.title,
        type=kind,
        body=_inert(body),
        frontmatter={key: value for key, value in meta.items() if value},
        source=SOURCE,
    )


def _box(text: str, done: bool) -> str:
    return f"- [{'x' if done else ' '}] {text}"


def _event(entry: Entry, record: dict) -> None:
    content, lines, checklist = _extras(record)
    starts = _text(record, "starts_at").strip()
    facts = [f"Starts {local_date(starts)}"] if starts else []
    facts += [_LIST_MARKER.sub("", line) for line in content.split("\n")]
    # Beyond the plain mapping, so that nothing the record holds is lost.
    facts += lines + [f"{'Done' if done else 'To do'}: {text}" for text, done in checklist]
    if _tags(record):
        facts.append(f"Tags: {', '.join(_tags(record))}")
    ops = [
        MemoryOp(
            op="upsert", type=NoteType.event, entity=entry.title, fact=_inert(fact), source=SOURCE
        )
        for fact in map(one_line, facts)
        if fact.strip(". ")
    ]
    if not ops:
        raise _Bad("event has no date and no content")
    entry.request = WriteMemoryRequest(ops=ops)


def _map(entry: Entry, record: object) -> None:
    if not isinstance(record, dict):
        raise _Bad("not a record")
    entry.title = _inert(one_line(_text(record, "title")))  # the hub writes it as a heading
    if not entry.title:
        raise _Bad("no title")
    try:
        sanitize_name(entry.title)
    except ValueError:
        raise _Bad("title cannot be made into a file name") from None
    entry.created = _text(record, "created")
    if entry.collection == "tasks":
        status = _text(record, "status").strip()
        due = _text(record, "due_date").strip()
        meta = {"due": _plain_date(due) if due else "", "status": status}
        _document(entry, record, "Tasks", "task", _box(entry.title, status == "done"), **meta)
    elif entry.collection == "notes":
        _document(entry, record, "Notes", "note", plain_text(_text(record, "content")))
    elif entry.kind == "event":
        _event(entry, record)
    elif entry.kind in _ITEM_KINDS:
        content, lines, checklist = _extras(record)
        parts = [
            content,
            "\n".join(f"- {line}" for line in lines),
            "\n".join(_box(text, done) for text, done in checklist),
        ]
        folder, kind = ("Lists", "list") if entry.kind == "checklist" else ("Notes", "note")
        _document(entry, record, folder, kind, "\n\n".join(filter(None, parts)))
    else:
        raise _Bad("unknown or missing kind")


def _name_key(folder: str, title: str) -> tuple[str, str]:
    return folder, fold_name(sanitize_name(title))


def _numbered(title: str, number: int) -> str:
    """``title (number)``, shortened until the number survives the file name's length cap."""
    suffix = f"({number})"
    while title and not sanitize_name(f"{title} {suffix}").endswith(suffix):
        title = title[:-1].rstrip()
    return f"{title} {suffix}".strip()


def _make_titles_unique(entries: list[Entry]) -> None:
    """PocketBase allows twins; the hub would skip the second as already imported.

    Numbered oldest first, so a later export gives the old records the same names.
    """
    documents = [e for e in entries if isinstance(e.request, DocumentCreate)]
    documents.sort(key=lambda e: (e.created, COLLECTIONS.index(e.collection), e.record_id))
    taken = set()
    for entry in documents:
        folder, title, number = entry.request.folder, entry.title, 1
        while (key := _name_key(folder, title)) in taken:
            number += 1
            title = _numbered(entry.title, number)
        taken.add(key)
        entry.request = entry.request.model_copy(update={"title": title})


def plan(collections: dict[str, list]) -> list[Entry]:
    """One entry per record, in export order. A record that cannot be mapped says why."""
    entries = []
    for collection in COLLECTIONS:
        for number, record in enumerate(collections.get(collection, []), 1):
            fields = record if isinstance(record, dict) else {}
            record_id = str(fields.get("id") or f"#{number}")
            kind = collection.removesuffix("s")
            if collection == "items" and fields.get("kind") in _ITEM_KINDS:
                kind = fields["kind"]
            entry = Entry(collection, record_id, kind)
            try:
                _map(entry, record)
                # Text that cannot be encoded would fail on the way out: say so now.
                entry.request.model_dump_json().encode("utf-8")
            except _Bad as error:
                entry.error = str(error)
            except (ValueError, RecursionError):  # a library's message can quote the record
                entry.request, entry.error = None, "text is not usable"
            entries.append(entry)
    _make_titles_unique(entries)
    return entries


def load(directory: Path) -> tuple[dict[str, list], list[str]]:
    """The three collections, and notes about missing files. ``ValueError`` if unusable."""
    collections, notes = {}, []
    for name in COLLECTIONS:
        path = directory / f"{name}.json"
        if not path.is_file():
            collections[name] = []
            notes.append(f"NOTE {path.name} not found: no {name} to import")
            continue
        try:
            found = json.loads(path.read_text(encoding="utf-8-sig"))
        except (ValueError, RecursionError):
            raise ValueError(f"{path.name} is not valid UTF-8 JSON") from None
        if isinstance(found, dict) and isinstance(found.get("items"), list):
            total = found.get("totalItems")
            if isinstance(total, int) and total > len(found["items"]):
                raise ValueError(
                    f"{path.name} holds {len(found['items'])} of {total} records: export all"
                )
            found = found["items"]
        if not isinstance(found, list):
            raise _Bad(f"{path.name} is not a list of records")
        collections[name] = found
    if len(notes) == len(COLLECTIONS):
        raise ValueError(f"no tasks.json, notes.json or items.json in {directory}")
    return collections, notes


# ---------------------------------------------------------------- sending


def _taken(client: httpx.Client, headers: dict, entry: Entry) -> Result:
    """Who holds the title: this record, imported before, or some other note."""
    path = f"{entry.request.folder}/{sanitize_name(entry.request.title)}.md"
    response = client.get(f"/vault/v1/documents/{quote(path)}", headers=headers)
    if response.is_success:
        found = DocumentResponse.model_validate(response.json()).frontmatter
        if found.get("pocketbase_id") == entry.record_id:
            return Result(entry, "skipped", "already imported", path)
    elif response.status_code != 404:  # 404: held under a name in another case
        return Result(entry, "failed", f"title taken, and checking it gave {response.status_code}")
    return Result(entry, "conflict", "not imported: another note holds this title", path)


def _send_one(client: httpx.Client, headers: dict, entry: Entry) -> Result:
    document = isinstance(entry.request, DocumentCreate)
    route = "/vault/v1/documents" if document else "/v1/memory"
    response = client.post(route, json=entry.request.model_dump(mode="json"), headers=headers)
    if document and response.status_code == 409:
        return _taken(client, headers, entry)
    if not response.is_success:  # the body is not printed: it may quote the request
        return Result(entry, "failed", f"status {response.status_code}")
    if not document:
        answer = WriteMemoryResponse.model_validate(response.json())
        if answer.skipped:
            return Result(entry, "failed", ascii("; ".join(answer.skipped)))
        # "merged": the hub counts a fact that was already there as applied.
        return Result(entry, "deferred" if answer.deferred else "merged")
    written = WriteResult.model_validate(response.json())
    if written.status == "skipped":
        if (written.reason or "").startswith(_EXISTS):
            return _taken(client, headers, entry)
        return Result(entry, "failed", written.reason or "", written.path)
    status = "imported" if written.status == "applied" else "deferred"
    return Result(entry, status, path=written.path)


def send(client: httpx.Client, token: str, entries: list[Entry]) -> list[Result]:
    """Send every entry. Stops sending if the hub cannot be reached."""
    headers = {"Authorization": f"Bearer {token}"}
    results, lost = [], False
    for entry in entries:
        if entry.error:
            results.append(Result(entry, "failed", entry.error))
        elif lost:
            results.append(Result(entry, "not sent", "the hub could not be reached"))
        else:
            # An error's text can hold the headers: only its type is kept.
            try:
                results.append(_send_one(client, headers, entry))
            except httpx.TransportError as error:
                lost = True
                results.append(Result(entry, "failed", type(error).__name__))
            except (httpx.HTTPError, ValueError) as error:
                results.append(Result(entry, "failed", type(error).__name__))
    return results


def report(results: list[Result], dry_run: bool) -> int:
    """Print what needs attention, then counts per kind. 1 if a record was left out."""
    # ascii(): a Windows console cannot print every title.
    for result in results:
        entry = result.entry
        label = f"{entry.collection} {entry.record_id if entry.record_id.isascii() else '?'}"
        if entry.title:
            label += f" {entry.title!a}"
        if isinstance(entry.request, DocumentCreate) and entry.request.title != entry.title:
            print(f"RENAMED {label} to {entry.request.title!a}: another record has it")
        if result.status not in ("imported", "merged", "would import"):
            detail = f": {result.detail}" if result.detail else ""
            print(f"{result.status.upper()} {label}{detail}")
    events = Counter(
        fold_name(r.entry.title) for r in results if isinstance(r.entry.request, WriteMemoryRequest)
    )
    for title, count in events.items():
        if count > 1:
            print(f"NOTE {count} events share the title {title!a}: their facts share a note")
    counts = Counter((r.entry.kind, r.status) for r in results)
    for kind in dict.fromkeys(r.entry.kind for r in results):
        if dry_run:
            statuses = ("would import", "failed")
        elif kind == "event":
            statuses = ("merged", "deferred", "failed")
        else:
            statuses = ("imported", "skipped", "conflict", "deferred", "failed")
        line = ", ".join(f"{status} {counts[kind, status]}" for status in statuses)
        unsent = counts[kind, "not sent"]
        print(f"{kind}: {line}" + (f", not sent {unsent}" if unsent else ""))
    if events:
        print("events: facts are merged into memory notes; a re-run may restore facts you deleted")
    if dry_run:
        print("dry run: nothing was sent, so existing titles are not checked")
    elif any(r.status == "deferred" for r in results):
        print("deferred: the hub writes these later; run again to confirm")
    return 1 if any(r.status in ("conflict", "failed", "not sent") for r in results) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0], allow_abbrev=False)
    parser.add_argument("--export", type=Path, required=True, help="folder with the JSON files")
    parser.add_argument("--url", required=True, help="the hub, as http://host:port")
    parser.add_argument("--token", help="default: $V4ULT_HUB_TOKEN, which stays out of history")
    parser.add_argument("--dry-run", action="store_true", help="map and count, send nothing")
    args, extra = parser.parse_known_args(argv)
    if extra:  # never echoed: a stray word may be part of the token
        parser.error("unrecognized arguments")
    # Stripped: a stray newline would make the header illegal, and the error would quote it.
    token = (args.token or os.environ.get("V4ULT_HUB_TOKEN") or "").strip()
    if not token:
        parser.error("no token: set V4ULT_HUB_TOKEN or pass --token")
    if not re.fullmatch(r"[!-~]+", token):
        parser.error("the token must be printable ASCII without spaces")
    url = urlsplit(args.url)
    if url.scheme not in ("http", "https") or not url.hostname:
        parser.error("--url must be http://host:port")
    try:
        collections, notes = load(args.export)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    for note in notes:
        print(note)
    entries = plan(collections)
    if args.dry_run:
        results = [Result(e, "failed" if e.error else "would import", e.error) for e in entries]
        return report(results, dry_run=True)
    try:
        # trust_env=False: a proxy from the environment must not see the token.
        with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
            check = client.get(
                "/vault/v1/documents",
                params={"limit": 1},
                headers={"Authorization": f"Bearer {token}"},
            )
            if check.status_code != 200:
                print(f"the hub refused the request: status {check.status_code}")
                return 2
            results = send(client, token, entries)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        print(f"cannot reach the hub: {type(error).__name__}")
        return 2
    return report(results, dry_run=False)


if __name__ == "__main__":
    raise SystemExit(main())
