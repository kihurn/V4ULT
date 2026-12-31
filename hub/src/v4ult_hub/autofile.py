"""Files and links notes by itself: nightly, and when the user runs the check.

Links go to project, person and place pages. A study note gets a ``subject``, a study note left
in ``Notes/`` moves to ``Study/``, and the study overview lists them. No language model: names
are matched, and notes are compared by the search embeddings.

A note's text is never rewritten: only link brackets, or the ``subject`` line, change. Every
change is recorded in the data directory, can be undone, and is not made again once it is gone.
"""

import hashlib
import json
import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath

from v4ult_hub import vaultio
from v4ult_hub.autolink import _LINK_SYNTAX
from v4ult_hub.cleanup import Change, Done, Names, Result, link_candidates, scan
from v4ult_hub.config import HubSettings
from v4ult_hub.documents import DocumentWriter, entry_named
from v4ult_hub.embed import Embedder
from v4ult_hub.indexer import Indexer, is_conflict
from v4ult_hub.lexicon import replace_file
from v4ult_hub.notes import fold_name
from v4ult_hub.vault_layout import NOTES, STUDY, is_memory

log = logging.getLogger(__name__)

_SOURCE = "autofile"
_QUIET_S = 600.0  # a note just written may still be open somewhere
# A device that edits a note under its old name saves a second copy, so a move waits longer.
_MOVE_QUIET_S = 12 * 3600.0
_SHOWN_S = 30 * 86400.0
_SHOWN = 200

# How alike two notes must be (cosine), and how much more than to any other subject's notes.
# Set on 23 study notes and 11 others: none wrong, and no other note came above 0.81.
_SAME = 0.82
_SAME_MOVE = 0.90
_GAP = 0.08
_PIECE, _PIECES = 1200, 8  # characters to a piece, pieces to a note
_MIN_TEXT = 40  # less says too little to compare

_NEW_SUBJECT_NOTES = 3
_CODE = re.compile(r"[A-Z][A-Z0-9]{1,7}")
_NOT_CODES = frozenset({"FAQ", "TODO", "NEW", "OLD", "PDF", "THE", "MY", "WEEK", "PART", "NOTES"})

# A link or embed that depends on where the note is.
_BESIDE = re.compile(
    r"\]\([ \t]*<?(?!https?:|mailto:|#)|!\[\[[^\]|]*\.(?:png|jpe?g|gif|webp|pdf)", re.IGNORECASE
)

OVERVIEW = f"{STUDY}/Study overview.md"
_START, _END = "<!-- subjects -->", "<!-- /subjects -->"
_LIST_LINE = re.compile(r"- \*\*([^*\n]+):\*\* (.*)")
_ITEMS = re.compile(r"(?:(?:\[\[[^\[\]\n]*\]\]|\*\*[^*\n]+\*\*)(?:, |$))*")


def _words(text: str) -> list[str]:
    """``PaloAlto Notes`` as Palo, Alto, Notes."""
    return re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text))


def subject_in_title(title: str, subjects: list[str]) -> str | None:
    """The one subject whose whole name is in ``title``; None if there are two or none."""
    words = _words(title)
    found = []
    for subject in subjects:
        wanted = _words(subject)
        # IT and AI are subjects, "it" is a word.
        same = str if subject.isupper() else str.casefold
        have, want = [same(w) for w in words], [same(w) for w in wanted]
        if want and any(have[i : i + len(want)] == want for i in range(len(have))):
            found.append(subject)
    return found[0] if len(found) == 1 else None


@dataclass
class Note:
    rel: str
    subject: object  # as the frontmatter has it; None if it has none
    meta: dict
    body: str

    @property
    def title(self) -> str:
        return PurePosixPath(self.rel).stem


def nearest(
    vector: list[float], anchors: list[tuple[str, list[float]]]
) -> tuple[str, float, float]:
    """``(subject, similarity, lead over the next subject)`` of the most alike note."""
    best: dict[str, float] = {}
    for subject, other in anchors:
        alike = sum(a * b for a, b in zip(vector, other, strict=True))
        best[subject] = max(alike, best.get(subject, -1.0))
    if not best:
        return "", 0.0, 0.0
    [(subject, alike), *rest] = sorted(best.items(), key=lambda pair: -pair[1])
    return subject, alike, alike - (rest[0][1] if rest else 0.0)


def _subject_line(subject: str) -> str:
    line = f"subject: {subject}"
    try:
        plain = vaultio.load_frontmatter(line) == {"subject": subject}
    except vaultio.FrontmatterError:
        plain = False
    return line if plain else f"subject: {json.dumps(subject, ensure_ascii=False)}"


def set_subject(text: str, subject: str) -> str | None:
    """``text`` with the subject in its frontmatter and no other byte changed, or None."""
    line = _subject_line(subject)
    try:
        bom, newline, head, body = vaultio.split_note(text)
        if head is None:
            return f"{bom}---{newline}{line}{newline}---{newline}{text.removeprefix(bom)}"
        if vaultio.join_note(bom, newline, head, body) != text:  # mixed line endings
            return None
        return vaultio.join_note(
            bom, newline, vaultio.set_frontmatter(head, {"subject": line}), body
        )
    except vaultio.FrontmatterError:
        return None


def drop_subject(text: str, subject: str, *, made: bool) -> str | None:
    """Undo ``set_subject``. ``made`` says it also made the frontmatter block."""
    bom, newline, head, body = vaultio.split_note(text)
    if head is None or vaultio.join_note(bom, newline, head, body) != text:
        return None
    try:
        if vaultio.load_frontmatter(head).get("subject") != subject:
            return None
    except vaultio.FrontmatterError:
        return None
    lines = head.split("\n")
    kept = [line for line in lines if not line.startswith("subject:")]
    if len(kept) != len(lines) - 1:
        return None
    if made and not kept:
        return bom + body.replace("\n", newline)
    return vaultio.join_note(bom, newline, "\n".join(kept), body)


def overview_text(text: str, groups: list[tuple[str, list[str]]]) -> str:
    """``text`` with the list between the markers replaced; other bytes stay.

    The first time, the markers go around the list that is there. With neither, no change.
    What the user wrote after a subject's links stays there.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    remarks = {}
    for line in text.splitlines():
        found = _LIST_LINE.fullmatch(line.rstrip())
        if found and (remark := _ITEMS.sub("", found[2], count=1)):
            remarks[found[1].casefold()] = (found[1], remark)
    rows = []
    for name, links in groups:
        _, remark = remarks.pop(name.casefold(), ("", ""))
        rows.append(f"- **{name}:** {', '.join([*links, *filter(None, [remark])])}{newline}")
    rows += [f"- **{name}:** {remark}{newline}" for name, remark in remarks.values()]
    if text.count(_START) == text.count(_END) == 1:
        start = text.index(_START) + len(_START)
        end = text.index(_END)
        if start > end:
            return text
        return text[:start] + newline + "".join(rows) + text[end:]
    if _START in text or _END in text:
        return text
    lines = text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if _LIST_LINE.match(line)]
    if not hits or hits != list(range(hits[0], hits[-1] + 1)):
        return text
    block = [f"{_START}{newline}", *rows, f"{_END}{newline}"]
    return "".join([*lines[: hits[0]], *block, *lines[hits[-1] + 1 :]])


@dataclass
class _Run:
    """One pass over the vault."""

    notes: list[str]
    names: Names
    dismissed: set[str]
    ages: dict[str, float]  # seconds since each note changed, as the run began
    record: list[dict] = field(default_factory=list)


class Autofile:
    def __init__(
        self,
        settings: HubSettings,
        indexer: Indexer,
        writer: DocumentWriter,
        embedder: Embedder,
        clock: Callable[[], float],
    ) -> None:
        self._vault = settings.vault_path
        self._data = settings.data_dir / "cleanup"
        self._grace_s = settings.human_edit_grace_s
        self._indexer = indexer
        self._writer = writer
        self._embedder = embedder
        self._clock = clock
        self._working = threading.Lock()  # a run or an undo, one at a time
        self._files = threading.Lock()

    # -- a run

    def run(self, dismissed: set[str]) -> list[Change]:
        """Link, label, move, list; what it changed. ``dismissed`` holds the suggestions the user
        turned down."""
        with self._working:
            before = {entry["id"] for entry in self._load("auto.json", [])}
            listed: list[Change] = []
            notes, names = scan(self._vault)
            now = self._clock()
            ages = {}
            for rel in notes:
                try:
                    ages[rel] = abs(now - (self._vault / rel).stat().st_mtime)
                except OSError:
                    continue
            run = _Run(notes, names, dismissed, ages, self._load("auto.json", []))
            for step in (self._link, self._label, self._list):
                try:
                    listed += step(run) or []
                except Exception:  # one failed step must not stop the others
                    log.exception("autofile: %s failed", step.__name__)
        made = [Change(**done.model_dump()) for done in self.done() if done.id not in before]
        return made[::-1] + listed

    def _link(self, run: _Run) -> None:
        for rel in run.notes:
            # Root notes are the vault's own guides; facts are linked as they are saved.
            if "/" not in rel or is_memory(rel) or not self._may_change(run, rel, _QUIET_S):
                continue
            try:
                self._link_note(run, rel)
            except (OSError, ValueError):
                log.exception("could not link %s", rel)

    def _link_note(self, run: _Run, rel: str) -> None:
        text, digest = vaultio.read_file(self._vault / rel)
        if text is None:
            return
        gone = {
            entry["detail"]
            for entry in run.record
            if entry["kind"] == "link"
            and entry["path"] == rel
            # Agents' working memories are replaced whole when they change, links and all.
            and (entry["undone"] or not rel.split("/")[0].endswith(" memory"))
        }
        made: list[dict] = []
        fixed = text
        while True:
            found = next(
                (
                    hit
                    for hit in link_candidates(rel, fixed, run.names)
                    if hit.item.id not in run.dismissed and hit.item.detail not in gone
                ),
                None,
            )
            if found is None or found.fixed is None:
                break
            start = next(i for i, (a, b) in enumerate(zip(fixed, found.fixed)) if a != b)
            length = found.fixed.index("]]", start) + 2 - start
            link = found.fixed[start : start + length]
            grown = len(found.fixed) - len(fixed)
            gone.add(found.item.detail)
            made.append(
                self._entry(
                    "link",
                    rel,
                    found.item.detail,
                    was=fixed[start : start + length - grown],
                    now=link,
                )
            )
            fixed = found.fixed
        if made and self._write(rel, fixed, digest, "link", ", ".join(m["detail"] for m in made)):
            run.names.add_links(rel, fixed)
            details = {m["detail"] for m in made}
            run.record = [
                e
                for e in run.record
                if not (e["kind"] == "link" and e["path"] == rel and e["detail"] in details)
            ]
            self._remember(run, made)

    def _label(self, run: _Run) -> None:
        study, others = self._read(run, STUDY), self._read(run, NOTES)
        # Labels that rest on likeness are no evidence themselves: a mistake would spread.
        guessed = {e["path"]: e["now"] for e in run.record if e.get("alike") and not e["undone"]}
        labelled = [n for n in study if isinstance(n.subject, str) and n.subject.strip()]
        anchors = [n for n in labelled if guessed.get(n.rel) != n.subject]
        subjects = list(dict.fromkeys(n.subject.strip() for n in anchors))
        if not subjects:
            return
        handled = {e["path"] for e in run.record if e["kind"] in ("subject", "move")}
        todo = [
            n
            for n in study
            if n.subject is None and n.rel not in handled and not _is_overview(n.title)
        ]
        others = [
            n
            for n in others
            if n.subject is None and n.rel not in handled and n.meta.get("type") in (None, "note")
        ]
        vectors = self._vectors([*anchors, *todo, *others])
        near = [(n.subject.strip(), vectors[n.rel]) for n in anchors if n.rel in vectors]

        def alike(note: Note) -> tuple[str, float, float]:
            return nearest(vectors[note.rel], near) if note.rel in vectors else ("", 0.0, 0.0)

        unsorted = []
        for note in todo:
            if not self._may_change(run, note.rel, _QUIET_S):
                continue
            subject = subject_in_title(note.title, subjects)
            by_likeness = subject is None
            if by_likeness:
                found, same, gap = alike(note)
                subject = found if same >= _SAME and gap >= _GAP else None
            if subject is None:
                unsorted.append(note)
            else:
                self._set(run, note.rel, subject, by_likeness)
        for note, subject in _new_subjects(unsorted):
            self._set(run, note.rel, subject, False)
        for note in others:
            found, same, gap = alike(note)
            named = subject_in_title(note.title, subjects)
            sure = (same >= _SAME_MOVE and gap >= _GAP) or (named and named == found)
            if sure and self._may_change(run, note.rel, _MOVE_QUIET_S):
                self._move(run, note, found)

    def _set(self, run: _Run, rel: str, subject: str, alike: bool) -> None:
        text, digest = vaultio.read_file(self._vault / rel)
        fixed = set_subject(text, subject) if text is not None else None
        if fixed is None:
            return
        if self._write(rel, fixed, digest, "subject", subject):
            entry = self._entry("subject", rel, f"Subject: {subject}", now=subject)
            entry |= {"alike": alike, "made": vaultio.split_note(text)[2] is None}
            self._remember(run, [entry])

    def _move(self, run: _Run, note: Note, subject: str) -> None:
        source = self._vault / note.rel
        to = f"{STUDY}/{PurePosixPath(note.rel).name}"
        text, digest = vaultio.read_file(source)
        if (
            text is None
            or _BESIDE.search(text)
            or entry_named(self._vault / STUDY, PurePosixPath(to).name)
            or self._named_by_path(run, note.rel)
        ):
            return
        if not self._rename(note.rel, to, digest):
            return
        fixed = set_subject(text, subject)
        if fixed is None or not self._write(to, fixed, digest, "subject", subject):
            fixed = None
        self._log("move", note.rel, f"to {to}")
        for entry in run.record:
            if entry["path"] == note.rel:
                entry["path"] = to
        entry = self._entry("move", to, f"Moved from {NOTES} to {STUDY}", was=note.rel)
        entry |= {"now": subject if fixed else "", "alike": True}
        entry["made"] = vaultio.split_note(text)[2] is None
        self._remember(run, [entry])
        run.notes[run.notes.index(note.rel)] = to
        run.ages[to] = run.ages.pop(note.rel)

    def _named_by_path(self, run: _Run, rel: str) -> bool:
        """Whether a note may link ``rel`` by its folder, which a move would break."""
        stem = rel.removesuffix(".md")
        wanted = {stem.casefold(), stem.replace(" ", "%20").casefold()}
        for other in run.notes:
            text = (self._vault / other).read_text("utf-8", errors="replace").casefold()
            if any(path in text for path in wanted):
                return True
        return False

    def _list(self, run: _Run) -> list[Change] | None:
        if OVERVIEW not in run.notes or not self._may_change(run, OVERVIEW, _QUIET_S):
            return
        text, digest = vaultio.read_file(self._vault / OVERVIEW)
        if text is None:
            return
        groups: dict[str, tuple[str, list[str]]] = {}  # folded subject -> its name and notes
        for note in self._read(run, STUDY):
            if _is_overview(note.title) and note.subject is None:
                continue
            subject = str(note.subject).strip() if note.subject is not None else ""
            group = groups.setdefault(subject.casefold(), (subject or "Unsorted", []))
            group[1].append(note.rel)
        order = sorted(groups, key=lambda key: (not key, key))
        rows = [
            (groups[k][0], [_link_to(rel, run.names) for rel in sorted(groups[k][1], key=_by_name)])
            for k in order
        ]
        fixed = overview_text(text, rows)
        if fixed != text:
            entry = "subject list updated"
            if self._write(OVERVIEW, fixed, digest, "overview", entry):
                title = PurePosixPath(OVERVIEW).stem
                return [Change(kind="list", path=OVERVIEW, title=title, detail=entry.capitalize())]
        return None

    # -- reading

    def _read(self, run: _Run, folder: str) -> list[Note]:
        found = []
        for rel in run.notes:
            if not rel.startswith(f"{folder}/") or is_conflict(rel):
                continue
            try:
                text, _ = vaultio.read_file(self._vault / rel)
                if text is None:
                    continue
                _, _, head, body = vaultio.split_note(text)
                meta = vaultio.load_frontmatter(head or "")
            except (OSError, ValueError, vaultio.FrontmatterError):
                continue
            found.append(Note(rel, meta.get("subject"), meta, body))
        return found

    def _vectors(self, notes: list[Note]) -> dict[str, list[float]]:
        """One vector per note with enough text, kept between runs by content."""
        known = self._load("vectors.json", {})
        kept, found = {}, {}
        for note in notes:
            if len(note.body.strip()) < _MIN_TEXT:
                continue
            text = note.body[: _PIECE * _PIECES]
            parts = json.dumps([self._embedder.name, _PIECE, note.title, text])
            key = hashlib.sha256(parts.encode()).hexdigest()
            vector = known.get(key)
            if vector is None:
                pieces = [
                    f"{note.title}\n{text[at : at + _PIECE]}" for at in range(0, len(text), _PIECE)
                ]
                vector = _mean(self._embedder.embed(pieces))
            kept[key] = found[note.rel] = vector
        if kept.keys() != known.keys():
            self._save("vectors.json", kept)
        return found

    # -- changing

    def _may_change(self, run: _Run, rel: str, quiet_s: float) -> bool:
        if is_conflict(rel) or run.ages.get(rel, 0.0) < quiet_s:
            return False
        try:
            self._writer.check_writable(rel)
        except PermissionError:
            return False
        return True

    def _write(self, rel: str, text: str, digest: str | None, op: str, entry: str) -> bool:
        path = self._vault / rel
        if vaultio.is_human_recent(
            path, self._indexer, self._clock(), self._grace_s, vault=self._vault
        ):
            return False
        if not vaultio.atomic_write(path, text, digest, self._indexer, vault=self._vault):
            return False
        self._log(op, rel, entry)
        return True

    def _rename(self, rel: str, to: str, digest: str | None) -> bool:
        source, target = self._vault / rel, self._vault / to
        # The rename keeps the time: marked first, the watcher does not take it for the user's.
        self._indexer.mark_own_write(to, source.stat().st_mtime)
        if not vaultio.move_if_unchanged(source, target, digest):
            return False
        for changed in (rel, to):
            try:
                self._indexer.index_path(changed)
            except Exception:
                log.exception("moved %s but could not index it; the watcher will", rel)
        return True

    def _log(self, op: str, rel: str, entry: str) -> None:
        try:
            vaultio.append_changelog(
                self._vault, op, rel, entry, _SOURCE, self._clock, indexer=self._indexer
            )
        except OSError:  # the change is made; reporting failure would be wrong
            log.exception("changed %s but could not log it", rel)

    # -- the record
    #
    # shortcut: it follows a note by path, so a link removed from a note the user then renames
    # comes back once. Keep an id in the note if that ever matters.

    def _entry(self, kind: str, rel: str, detail: str, *, was: str = "", now: str = "") -> dict:
        at = datetime.fromtimestamp(self._clock()).astimezone().isoformat(timespec="seconds")
        key = json.dumps([kind, rel, detail, at]).encode()
        return {
            "id": hashlib.sha256(key).hexdigest()[:16],
            "at": at,
            "kind": kind,
            "path": rel,
            "detail": detail,
            "was": was,
            "now": now,
            "undone": False,
        }

    def _remember(self, run: _Run, entries: list[dict]) -> None:
        """Saved at once: a crash must not lose what can be undone."""
        run.record += entries
        self._save("auto.json", run.record)

    def done(self) -> list[Done]:
        """The last 30 days' changes that still stand, newest first."""
        since = self._clock() - _SHOWN_S
        found = [
            Done(
                id=e["id"],
                at=e["at"],
                kind=e["kind"],
                path=e["path"],
                title=PurePosixPath(e["path"]).stem,
                detail=(
                    f"Linked to {e['detail'].split(' -> ')[0]}"
                    if e["kind"] == "link"
                    else e["detail"]
                ),
            )
            for e in self._load("auto.json", [])
            if not e["undone"] and datetime.fromisoformat(e["at"]).timestamp() >= since
        ]
        return found[::-1][:_SHOWN]

    def undo(self, ids: list[str]) -> list[Result]:
        with self._working:
            record = self._load("auto.json", [])
            results = []
            for id in dict.fromkeys(ids):
                entry = next((e for e in record if e["id"] == id and not e["undone"]), None)
                if entry is None:
                    results.append(Result(id=id, status="stale", detail="no longer in the list"))
                    continue
                try:
                    status, detail = self._undo(entry, record)
                except (OSError, ValueError, PermissionError):
                    log.exception("could not undo %s", id)
                    status, detail = "failed", "the hub could not undo this"
                if status == "applied":
                    entry["undone"] = True
                    self._save("auto.json", record)
                results.append(Result(id=id, status=status, detail=detail))
            return results

    def _undo(self, entry: dict, record: list[dict]) -> tuple[str, str]:
        rel = entry["path"]
        self._writer.check_writable(rel)
        text, digest = vaultio.read_file(self._vault / rel)
        if text is None:
            return "stale", "the note is no longer there"
        if entry["kind"] == "link":
            if entry["now"] not in text:
                return "applied", "the link was already gone"
            fixed = text.replace(entry["now"], entry["was"], 1)
        elif entry["now"]:
            fixed = drop_subject(text, entry["now"], made=entry["made"])
            if fixed is None and entry["kind"] == "subject":
                return "stale", "the subject was changed since"
        else:
            fixed = None
        if entry["kind"] == "move":
            back = entry["was"]
            self._writer.check_writable(back)
            if entry_named((self._vault / back).parent, PurePosixPath(back).name):
                return "stale", "its old place is taken"
            if not self._rename(rel, back, digest):
                return "stale", "the note changed just now"
            self._log("move", rel, f"to {back} (undone)")
            for other in record:
                if other["path"] == rel:
                    other["path"] = back
            rel = back
            if fixed is None:  # the user's own subject by now: it goes along
                return "applied", "note moved back"
        if not self._write(rel, fixed, digest, "undo", entry["detail"]):
            # A note already moved back is where the user wants it.
            return (
                ("applied", "note moved back, its subject stayed")
                if entry["kind"] == "move"
                else ("stale", "the note was edited just now")
            )
        return "applied", "undone"

    # -- the data directory

    def _load(self, name: str, default):
        with self._files:
            try:
                return json.loads((self._data / name).read_text(encoding="utf-8"))
            except FileNotFoundError:
                return default
            except ValueError:
                log.exception("ignoring unreadable %s", name)
                return default

    def _save(self, name: str, value: object) -> None:
        with self._files:
            self._data.mkdir(parents=True, exist_ok=True)
            replace_file(self._data / name, json.dumps(value).encode())


def _is_overview(title: str) -> bool:
    return title.casefold().endswith("overview")


def _new_subjects(unsorted: list[Note]) -> list[tuple[Note, str]]:
    """Unsorted notes whose titles start with the same code, once there are enough of them."""
    codes = {}
    for note in unsorted:
        first = _words(note.title)[:1]
        if first and _CODE.fullmatch(first[0]) and first[0] not in _NOT_CODES:
            codes[note.rel] = first[0]
    counts = Counter(codes.values())
    return [
        (note, codes[note.rel])
        for note in unsorted
        if counts[codes.get(note.rel)] >= _NEW_SUBJECT_NOTES
    ]


def _by_name(rel: str) -> str:
    return PurePosixPath(rel).stem.casefold()


def _link_to(rel: str, names: Names) -> str:
    stem = PurePosixPath(rel).stem
    if _LINK_SYNTAX.search(stem):
        return f"**{stem.replace('*', '')}**"
    if len(names.stems.get(fold_name(stem), [])) > 1:
        return f"[[{rel.removesuffix('.md')}|{stem}]]"
    return f"[[{stem}]]"


def _mean(vectors: list[list[float]]) -> list[float]:
    def unit(vector: list[float]) -> list[float]:
        length = math.hypot(*vector) or 1.0
        return [value / length for value in vector]

    return unit([sum(column) for column in zip(*map(unit, vectors), strict=True)])
