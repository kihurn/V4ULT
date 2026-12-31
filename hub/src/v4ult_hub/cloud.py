"""A hosted chat model (NVIDIA's API) for Organise, "Clean up" and Ask, with private details
hidden first.

``allows`` says which notes may be sent at all: the folders in ``OPEN_FOLDERS``, less any note
named after the user or a person, or marked ``private: true``.

``CloudPlanner`` stands where the local ``Labeller`` does. It hides what it is
given itself, right before sending, so there is no way to send a note's words unhidden. The
answer comes back with placeholders, is cached that way, and is restored on the way out.

Hiding goes by patterns and by the names the vault knows. An unknown name in ordinary text is
not recognised and goes out as it is.
"""

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import requests

from v4ult_hub.documents import relative_path
from v4ult_hub.labels import Task, message
from v4ult_hub.lexicon import replace_file
from v4ult_hub.vault_layout import MEMORY_FOLDERS, NOTES, PROFILE, PROJECTS, STUDY
from v4ult_hub.vaultio import (
    FrontmatterError,
    load_frontmatter,
    read_file,
    split_note,
)

log = logging.getLogger(__name__)

# Folders whose notes may be sent. Any other, a new one too, stays here.
OPEN_FOLDERS = frozenset({NOTES, STUDY, PROJECTS, "topics", "activities", "comparisons", "Tasks"})
_MARK = re.compile(r"(?im)^private[ \t]*:[ \t]*[\"']?(?:true|yes|on|1)\b")

_PLACEHOLDER = re.compile(r"\[(?:person|email|phone|number|address|secret) \d+\]", re.IGNORECASE)
# A placeholder as a model may hand it back, brackets or not.
LEFTOVER = re.compile(r"\b(?:person|email|phone|number|address|secret)[ _]\d+\b", re.IGNORECASE)

# No pattern may use \s: a match must never run across the lines of a message.
_LABELLED = re.compile(
    r"(?im)(?:^|\|)[ \t]*(?:TITLE:[ \t]*)?(?:(?:[-*+>#]|\d{1,3}[.)]|\[[ x]\])[ \t]*)*"
    r"(?:\*\*|__)?[ \t]*"
    r"(?P<label>(?:(?:full|student|lecturer|tutor|member|partner)(?:['’]?s)?[ \t]+)?names?|student[ \t]+id|id[ \t]+no\.?|matric[ \t]+no\.?|lecturers?"
    r"|tutors?|prepared[ \t]+by|submitted[ \t]+by|(?:group[ \t]+)?members?|address)"
    r"[ \t]*(?:\*\*|__)?[ \t]*(?::|\||[ \t]-(?=[ \t]))[ \t]*(?:\*\*|__)?[ \t]*"
    r"(?P<value>[^\n]*?)[ \t|*_]*$"
)
_NAME_WORD = re.compile(r"(?<![^\W_])[^\W\d_a-z][^\W\d_]{2,}")
_SECRET = re.compile(
    r"(?i)(?<![a-z])(?:password|passwd|pwd|passcode|pin|token|secret|api[ _-]?key)s?"
    r"(?![a-z])[\"'*_]*[ \t]*"
    # After ":" or "=" the rest of the line (a passphrase has spaces); after "is" one word.
    r"(?:(?:[:=|]|(?<=[ \t])-(?=[ \t]))[ \t*\"']*+(?P<line>[^\n]*[^ \t\n*\"'|.,;])"
    r"|\bis\b[ \t*\"':=]*(?P<word>[^ \t\n\"']*[^ \t\n\"'.,;*]))"
)
_URL_LOGIN = re.compile(r"://([^/ \t\n:@]+:[^/ \t\n@]+)@")
_KEY_PREFIX = re.compile(r"\b(?:sk-|ghp_|nvapi-|AKIA)[A-Za-z0-9_-]{4,}")
# Shaped like a password: letters, a digit and a symbol in one word.
_SHAPED = re.compile(r"(?<!\S)(?=\S*[A-Za-z])(?=\S*\d)(?=\S*(?:[@#!%^&]|\w\$\w))\S{6,}")
_TOKEN = re.compile(r"(?<![\w+/=-])(?=[\w+/=-]*[A-Za-z])(?=[\w+/=-]*\d)[A-Za-z0-9_+/=-]{20,}")
_EMAIL = re.compile(r"(?<![\w.+%-])[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(
    r"\+\d{1,3}[ -]?\(\d{1,4}\)[ -]?\d{3,4}[ -]?\d{3,4}"
    r"|\(0\d{1,3}\)[ -]?\d{3,4}[ -]?\d{3,4}"
    r"|(?<![\d.])0\d{1,2}\.\d{3,4}\.\d{4}(?![\d.])"
)
_IC = re.compile(r"(?<!\d)\d{6}-?\d{2}-?\d{4}(?!\d)")
_DIGITS = re.compile(r"\+?\d(?:[ -]?\d){6,}")
# Blanked before looking for runs of digits: normal in networking and study notes.
_NOT_A_NUMBER = re.compile(
    r"(?<![\d-])(?:\d{4}-\d\d?-\d\d?|\d\d?-\d\d?-\d{4}|(?:19|20)\d\d-(?:19|20)\d\d)(?![\d-])"
    r"|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\d.])"
)
_STREET = re.compile(
    r"(?i:(?:(?:\bNo\.?[ \t]*\d+[A-Za-z]?(?:[-/]\d+)?[ \t]*,?|\b\d+[A-Za-z]?(?:[-/]\d+)?[ \t]*,)[ \t]*)?"
    r"\b(?:Jalan|Jln\.?|Lorong)[ \t]+[^,\n;|]+)"
    r"|\b\d{1,5}[A-Za-z]?,?[ \t]+(?:[A-Z][\w'.-]*[ \t]+){1,4}(?i:Street|Road|Avenue)\b"
)

_MY_NAME = re.compile(
    r"(?i)\bmy (?:full |github )?(?:user)?name is[ \t]+(.+?)"
    r"(?=(?<!\b\w)\.(?:[ \t]|$)|[,;(]|[ \t]+and[ \t]|$)",
    re.MULTILINE,
)
_I_LIVE = re.compile(r"(?i)\bI live at[ \t]+(.+?)[ \t.]*$", re.MULTILINE)

_PEOPLE = next(folder for kind, folder in MEMORY_FOLDERS.items() if kind.value == "person")


def _whole(value: str) -> re.Pattern:
    """``value`` as whole words, any case; an underscore ends a word."""
    body = r"[ \t]+".join(re.escape(word) for word in value.split())
    left = r"(?<![^\W_])" if value[:1].isalnum() else ""
    right = r"(?![^\W_])" if value[-1:].isalnum() else ""
    return re.compile(left + body + right, re.IGNORECASE)


def _aliases(text: str) -> list[str]:
    """A person note's other names. Frontmatter that cannot be read raises, never "none"."""
    head, body = split_note(text)[2:]
    if head is None:
        if body.lstrip().startswith("---"):
            raise FrontmatterError("frontmatter is never closed")
        return []
    found = load_frontmatter(head).get("aliases") or []
    return [str(a) for a in (found if isinstance(found, list) else [found]) if a is not None]


def _marked_private(text: str) -> bool:
    """``private: true`` in the frontmatter; frontmatter that cannot be read counts as marked."""
    head = split_note(text)[2]
    if head is None:
        return text.lstrip("\ufeff \t\r\n").startswith("---") and bool(_MARK.search(text))
    try:
        found = load_frontmatter(head).get("private")
    except FrontmatterError:
        return True
    return bool(found) and str(found).casefold() not in ("false", "no", "off", "0")


def _words(name: str) -> set[str]:
    """The parts of a name of several words, and the name without its marks."""
    words = re.findall(r"[^\W\d_]+", name)
    if len(words) < 2:
        return set()
    return {" ".join(words), *(word for word in words if len(word) >= 3)}


class Hider:
    """Swaps private details for placeholders and back. One per organise request: it reads the
    vault when made, and a file it cannot read raises, so that nothing is sent."""

    def __init__(self, vault: Path) -> None:
        self._known: list[tuple[re.Pattern, str]] = []  # (pattern, kind)
        self._hidden: dict[str, str] = {}  # value -> placeholder
        self._values: dict[str, str] = {}  # placeholder -> value
        self._said: set[str] = set()  # capitalised words of names the note itself labels
        self._vault = vault
        names: set[str] = set()
        for path in sorted((vault / _PEOPLE).rglob("*.md")):
            names |= {path.stem, *_aliases(path.read_text(encoding="utf-8"))}
        self._people = [_whole(n) for name in names for n in (name, *_words(name)) if n.strip()]
        address: set[str] = set()
        profile = vault / PROFILE
        if profile.exists():
            text = profile.read_text(encoding="utf-8").replace("*", "")
            names |= {found[1] for found in _MY_NAME.finditer(text)}
            for found in _I_LIVE.finditer(text):
                address |= {p.strip() for p in re.split(r"[,;]", found[1]) if len(p.strip()) >= 5}
        for name in list(names):
            names |= _words(name)
        for kind, values in (("address", address), ("person", names)):
            for value in sorted(values, key=len, reverse=True):
                if len(value.strip()) >= 2:
                    self._known.append((_whole(value.strip()), kind))

    def allows(self, rel: str, *texts: str) -> bool:
        """Whether the note ``rel`` may be sent; ``texts`` are what the caller has of it. Also
        learns the names the note itself labels, so that a part of it can be hidden as well."""
        try:
            rel = relative_path(rel)
        except (PermissionError, ValueError):
            return False
        stem = PurePosixPath(rel).stem
        if rel.split("/")[0] not in OPEN_FOLDERS or "/" not in rel:
            return False
        if re.match(r"(?i)me(?![^\W_])", stem) or any(p.search(stem) for p in self._people):
            return False
        path = self._vault / rel
        if path.exists():
            if not path.resolve().is_relative_to(self._vault.resolve() / rel.split("/")[0]):
                return False
            try:
                saved, _ = read_file(path)
            except (OSError, ValueError):
                return False
            if saved is None:
                return False
            texts = (saved, *texts)
        if any(_marked_private(text) for text in texts):
            return False
        for text in texts:
            self.hide(text)
        return True

    def _spans(self, text: str) -> list[tuple[int, int, str]]:
        spans: list[tuple[int, int, str]] = []

        def add(pattern: re.Pattern, kind: str, within: str = text) -> None:
            spans.extend((m.start(), m.end(), kind) for m in pattern.finditer(within))

        for found in _LABELLED.finditer(text):
            label = found["label"].casefold()
            kind = "address" if label == "address" else "person"
            if "id" in label.split() or label.startswith(("id", "matric")):
                kind = "number"
            spans.append((*found.span("value"), kind))
            if kind == "person":  # one member's name, or a first name, may stand alone elsewhere
                self._said |= set(_NAME_WORD.findall(_PLACEHOLDER.sub(" ", found["value"])))
        for found in _SECRET.finditer(text):
            spans.append((*found.span("line" if found["line"] else "word"), "secret"))
        spans.extend((*found.span(1), "secret") for found in _URL_LOGIN.finditer(text))
        add(_KEY_PREFIX, "secret")
        add(_TOKEN, "secret")
        add(_SHAPED, "secret")
        add(_STREET, "address")
        add(_EMAIL, "email")
        add(_PHONE, "phone")
        add(_IC, "number")
        blanked = _NOT_A_NUMBER.sub(lambda m: "x" * len(m[0]), text)
        for found in _DIGITS.finditer(blanked):
            kind = "phone" if found[0].startswith(("+", "0")) else "number"
            spans.append((found.start(), found.end(), kind))
        for pattern, kind in self._known:
            add(pattern, kind)
        for word in self._said:
            add(re.compile(rf"(?<![^\W_]){re.escape(word)}(?![^\W_])"), "person")
        # A value already hidden once (a labelled name, a password) is hidden wherever it is.
        for value, placeholder in self._hidden.items():
            if len(value) >= 4:
                add(_whole(value), placeholder[1:].split()[0])
        return spans

    def hide(self, text: str) -> str:
        # Again until nothing changes: a value found once (a labelled name) may stand elsewhere.
        while (hidden := self._hide_once(text)) != text:
            text = hidden
        return text

    def _hide_once(self, text: str) -> str:
        # Only ones issued here: a note's own "[phone 0123456789]" is still a number.
        done = [m.span() for m in _PLACEHOLDER.finditer(text) if m[0].lower() in self._values]
        merged: list[list] = []  # [start, end, kind], overlaps joined
        for start, end, kind in sorted(self._spans(text), key=lambda s: (s[0], -s[1])):
            if merged and start < merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end, kind])
        out, at = [], 0
        for start, end, kind in merged:
            # What is a placeholder already stays; only the text around it is hidden.
            for skip_from, skip_to in [
                *(d for d in done if d[1] > start and d[0] < end),
                (end, end),
            ]:
                piece = text[start : max(start, skip_from)]
                value = piece.strip()
                if any(c.isalnum() for c in value):
                    lead = start + len(piece) - len(piece.lstrip())
                    out += [text[at:lead], self._placeholder(value, kind)]
                    at = lead + len(value)
                start = max(start, skip_to)
        return "".join(out) + text[at:]

    def _placeholder(self, value: str, kind: str) -> str:
        if value not in self._hidden:
            count = 1 + sum(p.startswith(f"[{kind} ") for p in self._values)
            self._hidden[value] = f"[{kind} {count}]"
            self._values[self._hidden[value]] = value
        return self._hidden[value]

    def restore(self, text: str) -> str:
        return _PLACEHOLDER.sub(lambda m: self._values.get(m[0].lower(), m[0]), text)


def _each_string(value: object, change: Callable[[str], str]) -> object:
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_each_string(item, change) for item in value]
    if isinstance(value, dict):
        return {key: _each_string(item, change) for key, item in value.items()}
    return value


_CACHE_LOCK = threading.Lock()
_CACHE_ENTRIES = 2_000
_BATCH = 12  # questions to a request; the service limits requests, not their size


class CloudPlanner:
    """``ask_json`` and ``deadline`` as ``plan.ask`` calls them on a ``Labeller``."""

    engine = "nvidia"  # as the dashboard is told

    def __init__(
        self,
        url: str,
        key: str,
        model: str,
        hider: Hider,
        data_dir: Path,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url.rstrip("/") + "/chat/completions"
        self._key, self._model, self._clock = key, model, clock
        self.hider = hider
        self.answered = False  # whether any answer came back
        self._store = data_dir / "format" / "cloud-plans.json"

    def deadline(self, budget_s: float = 60.0) -> float:
        return self._clock() + budget_s

    def hide(self, text: str) -> str:
        return self.hider.hide(text)

    def answers(self, asked: list[tuple[Task, list[str]]], deadline: float) -> list[list[object]]:
        """For each ``(task, questions)``, an answer per question; None where there is none."""
        result: list[list[object]] = []
        for task, questions in asked:
            found: list[object] = []
            for at in range(0, len(questions), _BATCH):
                chunk = questions[at : at + _BATCH]
                got = self.ask_json(
                    task.version,
                    f"{task.prompt}\nThere are {len(chunk)} numbered questions. Reply as JSON: "
                    '{"answers": [one answer for each, in order]}.',
                    message(chunk),
                    {
                        "type": "object",
                        "properties": {
                            "answers": {
                                "type": "array",
                                "items": task.answer,
                                "minItems": len(chunk),
                                "maxItems": len(chunk),
                            }
                        },
                        "required": ["answers"],
                        "additionalProperties": False,
                    },
                    num_ctx=0,
                    num_predict=40 + 30 * len(chunk),
                    deadline=deadline,
                )
                answers = got.get("answers") if got else None
                if (
                    not isinstance(answers, list)
                    or len(answers) != len(chunk)
                    or not all(map(task.valid, answers))
                ):
                    answers = [None] * len(chunk)
                found += answers
            result.append(found)
        return result

    def ask_json(
        self,
        version: str,
        system: str,
        user: str,
        schema: dict,
        *,
        num_ctx: int,
        num_predict: int,
        deadline: float,
    ) -> dict | None:
        """One whole answer shaped by ``schema``, or None. ``num_ctx`` is the local model's."""
        user = self.hider.hide(user)
        asked = json.dumps([self._url, self._model, version, system, schema, user])
        digest = hashlib.sha256(asked.encode()).hexdigest()
        cached = self._read().get(digest)
        if isinstance(cached, dict):
            self.answered = True
            return _each_string(cached, self.hider.restore)
        left = deadline - self._clock()
        if left <= 1:
            return None
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "seed": 1,
            "max_tokens": num_predict + 1000,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "plan", "strict": True, "schema": schema},
            },
        }
        # Errors are logged by type only: their text can quote the key.
        try:
            with requests.Session() as session:
                session.trust_env = False  # a netrc entry would replace the key
                reply = session.post(
                    self._url,
                    json=body,
                    headers={"Authorization": f"Bearer {self._key}"},
                    timeout=(3, left),
                    allow_redirects=False,
                )
            if reply.status_code != 200:
                log.warning("cloud model refused: HTTP %d", reply.status_code)
                return None
            choice = reply.json()["choices"][0]
            if choice.get("finish_reason") != "stop":
                log.warning("cloud model did not finish its answer")
                return None
            found = json.loads(choice["message"]["content"])
        except requests.RequestException as error:
            log.warning("cloud model unavailable: %s", type(error).__name__)
            return None
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError) as error:
            log.warning("cloud model gave an unusable answer: %s", type(error).__name__)
            return None
        if not isinstance(found, dict):
            log.warning("cloud model gave an unusable answer: not an object")
            return None
        self._save(digest, found)
        self.answered = True
        return _each_string(found, self.hider.restore)

    def _read(self) -> dict:
        try:
            found = json.loads(self._store.read_bytes())
            return found if isinstance(found, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            log.warning("ignoring the unreadable cloud cache")
            return {}

    def _save(self, digest: str, answer: dict) -> None:
        with _CACHE_LOCK:
            cache = self._read() | {digest: answer}
            try:
                replace_file(
                    self._store, json.dumps(dict(list(cache.items())[-_CACHE_ENTRIES:])).encode()
                )
            except OSError:
                log.warning("could not save the cloud cache")
