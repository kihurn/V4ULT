"""Web Push for reminders: the subscriptions, the once-a-minute scheduler and its routes."""

import base64
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Depends, HTTPException
from py_vapid import Vapid
from pydantic import AfterValidator, BaseModel, StringConstraints
from pywebpush import WebPushException, webpush

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import is_ignored
from v4ult_hub.schedule import ZONE as _ZONE
from v4ult_hub.schedule import push_due
from v4ult_hub.vault_api import GuardedRoute

log = logging.getLogger(__name__)

_LATE_S = 6 * 3600  # how late a missed reminder may still go out
_KEEP_S = 7 * 24 * 3600  # sent records: far past _LATE_S, after which they cannot matter
MAX_TRIES = 30  # failed minutes before a reminder is given up
_EVERY_S = 60.0
_TIMEOUT_S = 10  # a hung connection must not stop the scheduler

# Takes a subscription and the payload, and ``ttl`` if one is wanted; raises ``Gone`` or,
# to be retried, anything else.
Sender = Callable[..., None]
# Takes the time now; gives ``(time due, name, payload)``. A name is sent once.
Source = Callable[[float], Iterable[tuple[float, str, dict]]]


class Gone(Exception):
    """The push service no longer knows the subscription."""


_PUSH_HOSTS = {"web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com"}
_PUSH_DOMAINS = (".push.services.mozilla.com", ".notify.windows.com")


class _NoRedirects(requests.Session):
    """A redirect would take the hub's POST to a host the allowlist never saw."""

    def post(self, url: str, **given):
        return super().post(url, allow_redirects=False, **given)


def _push_service(endpoint: str) -> str:
    """``endpoint`` if the hub may post to it: https, on a browser's push service."""
    url = urlparse(endpoint)  # ``ValueError``, so a 422, if it cannot be parsed
    host = url.hostname or ""
    if not (
        url.scheme == "https"
        # Nothing but the name (and the https port): the HTTP library reads a backslash
        # or a user name differently, and could connect somewhere else.
        and url.netloc.lower() in (host, f"{host}:443")
        and re.fullmatch(r"[a-z0-9.-]+", host)
        and (host in _PUSH_HOSTS or host.endswith(_PUSH_DOMAINS))
    ):
        raise ValueError("not a push service")
    return endpoint


_Key = Annotated[str, StringConstraints(min_length=1, max_length=256)]


class _Keys(BaseModel):
    p256dh: _Key
    auth: _Key


class _Subscription(BaseModel):
    """``PushSubscription.toJSON()``; what else it carries is ignored."""

    # The hub posts to this address.
    endpoint: Annotated[str, StringConstraints(max_length=2048), AfterValidator(_push_service)]
    keys: _Keys


class _Endpoint(BaseModel):
    endpoint: str


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _public_key(vapid: Vapid) -> str:
    """What the browser wants as ``applicationServerKey``."""
    return _b64(
        vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
    )


def generate_keys() -> tuple[str, str]:
    """A new VAPID pair as ``(public, private)``, both base64url."""
    vapid = Vapid()
    vapid.generate_keys()
    secret = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    return _public_key(vapid), _b64(secret)


def web_push_sender(vapid: Vapid, subject: str) -> Sender:
    def send(subscription: dict, data: str, ttl: int = _LATE_S) -> None:
        try:
            with _NoRedirects() as session:
                webpush(
                    subscription,
                    data,
                    vapid_private_key=vapid,
                    vapid_claims={"sub": subject},  # new each time: the library writes into it
                    ttl=ttl,  # the library's default, 0, drops it if the phone is unreachable now
                    timeout=_TIMEOUT_S,
                    headers={"Urgency": "high"},
                    requests_session=session,
                )
        except WebPushException as error:
            if error.status_code in (404, 410):
                raise Gone from None
            raise

    return send


def _load(path: Path) -> dict:
    # A damaged file raises: read as empty, it would send everything again.
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")  # private to the hub's user
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _when(value: object) -> datetime | None:
    """A ``remind`` value: text, or what YAML made of it. A date alone names no time."""
    if isinstance(value, str) and len(value) > len("2026-12-01"):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=_ZONE)


def _due_value(value: object) -> date | datetime | None:
    """A ``due`` value: a day or a time, as text or as what YAML made of it."""
    if isinstance(value, str):
        day_only = len(value) == len("2026-12-01")
        value = (date if day_only else datetime).fromisoformat(value)
    if isinstance(value, datetime):
        return value.astimezone(_ZONE) if value.tzinfo else value.replace(tzinfo=_ZONE)
    return value if isinstance(value, date) else None


def _minute(at: datetime) -> str:
    return at.astimezone(_ZONE).strftime("%Y-%m-%dT%H:%M")


def _reminder(path: str, title: str, meta: dict) -> tuple[float, str, dict] | None:
    """The push at the note's ``remind`` time."""
    at = _when(meta.get("remind"))
    if at is None:
        return None
    stamp, remind = at.timestamp(), _minute(at)
    due = str(meta.get("due") or "")
    payload = {"title": title, "path": path, "remind": remind, "due": due}
    # shortcut: a renamed note sends again within the 6 hours, this and the current ``due``
    # slot (once, under the new path as its tag); track notes by an id in their
    # frontmatter if that ever bothers.
    return stamp, f"{path}\n{remind}", payload


def _scheduled(
    path: str, title: str, meta: dict, now: float, since: float
) -> tuple[float, str, dict] | None:
    """The push the note's ``due`` and ``category`` ask for by now, none from before
    ``since``. A deadline without a ``due`` is due at its ``remind`` time.
    """
    category = "deadline" if str(meta.get("category")).strip().lower() == "deadline" else "event"
    due = meta.get("due")
    if due in (None, ""):
        at = _when(meta.get("remind")) if category == "deadline" else None
        start = at and at.astimezone(_ZONE)
    else:
        start = _due_value(due)
    if start is None:
        return None
    timed = isinstance(start, datetime)
    end = None if timed else start + timedelta(days=1)
    found = push_due(category, start, end, now, since)
    if found is None:
        return None
    at, overdue = found
    if at < since:  # from before these pushes were first looked at
        return None
    payload = {
        "title": f"Overdue: {title}" if overdue else title,
        "path": path,
        "remind": _minute(start) if timed else "",
        "due": str(due or ""),
    }
    # Named by its minute like a ``remind``: one push when the two fall together.
    return at, f"{path}\n{_minute(datetime.fromtimestamp(at, _ZONE))}", payload


def _reminders(vault: Path, now: float, since: float) -> Iterator[tuple[float, str, dict]]:
    """``(time, name, payload)`` of the pushes of every open note in ``Tasks/``."""
    root = vault.resolve()
    for file in sorted((vault / "Tasks").rglob("*.[mM][dD]")):
        rel = file.relative_to(vault).as_posix()
        if any(part.startswith(".") for part in rel.split("/")) or is_ignored(rel):
            continue
        try:
            if not file.resolve().is_relative_to(root):
                continue
            head = vaultio.split_note(vaultio.read_file(file)[0] or "")[2]
            meta = vaultio.load_frontmatter(head or "")
            if str(meta.get("status")).strip().lower() == "done":
                continue
        except (OSError, ValueError, OverflowError, RecursionError) as error:
            log.debug("no reminder from %s: %s", rel, type(error).__name__)
            continue
        taken = None  # the name of the ``remind`` push
        # Apart: a bad ``remind`` must not cost the ``due`` pushes, nor the reverse.
        try:
            found = _reminder(rel, file.stem, meta)
            if found:
                taken = found[1]
                yield found
        except (ValueError, OverflowError, RecursionError) as error:
            log.debug("no reminder from %s: %s", rel, type(error).__name__)
        try:
            found = _scheduled(rel, file.stem, meta, now, since)
            if found and found[1] != taken:
                yield found
        except (ValueError, OverflowError, RecursionError) as error:
            log.debug("no due push from %s: %s", rel, type(error).__name__)


class Push:
    """State is JSON files in ``<data_dir>/push/``. They cannot be rebuilt."""

    def __init__(
        self,
        vault: Path,
        data_dir: Path,
        public_key: str | None,
        sender: Sender | None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.public_key = public_key
        self.sources: list[Source] = []  # besides the reminders in the vault
        self._vault = vault
        self._subscribers = data_dir / "push" / "subscriptions.json"
        self._sent = data_dir / "push" / "sent.json"
        self._since = data_dir / "push" / "since.json"
        self._sender = sender
        self._clock = clock
        self._lock = threading.Lock()  # the routes and the scheduler share the subscriptions

    @classmethod
    def from_settings(cls, settings: HubSettings) -> "Push":
        """Disabled, and saying why in the log, unless the two keys are a pair."""
        public = settings.vapid_public_key
        private = settings.vapid_private_key and settings.vapid_private_key.get_secret_value()
        sender = None
        if public and private:
            try:
                vapid = Vapid.from_string(private)
                if _public_key(vapid) != public:
                    raise ValueError("not a pair")
                sender = web_push_sender(vapid, settings.vapid_subject)
            except Exception as error:  # noqa: BLE001 - a bad key must not stop the hub
                # The type only: the text of a key error may quote the key.
                log.error("push is off: the VAPID keys do not work (%s)", type(error).__name__)
        elif public or private:
            log.error("push is off: only one of the two VAPID keys is set")
        return cls(settings.vault_path, settings.data_dir, public, sender)

    @property
    def enabled(self) -> bool:
        return bool(self.public_key and self._sender)

    # -- subscriptions

    def subscriptions(self) -> list[dict]:
        with self._lock:
            return list(_load(self._subscribers).values())

    def subscribe(self, subscription: dict) -> None:
        with self._lock:
            known = _load(self._subscribers)
            known[subscription["endpoint"]] = subscription
            _save(self._subscribers, known)

    def unsubscribe(self, endpoint: str) -> None:
        with self._lock:
            known = _load(self._subscribers)
            if known.pop(endpoint, None) is not None:
                _save(self._subscribers, known)

    # -- sending

    def deliver(
        self,
        payload: dict,
        ttl: int | None = None,
        skip: Callable[[dict], bool] | None = None,
    ) -> dict[str, int]:
        """Send to every subscription, dropping those the push service has forgotten.

        ``ttl``: seconds the push service keeps it. ``skip``: true for one to leave out.
        """
        count = {"sent": 0, "removed": 0, "failed": 0}
        data = json.dumps(payload)
        options = {} if ttl is None else {"ttl": ttl}
        for subscription in self.subscriptions():
            if skip and skip(subscription):
                continue
            try:
                self._sender(subscription, data, **options)
                count["sent"] += 1
            except Gone:
                self.unsubscribe(subscription["endpoint"])
                count["removed"] += 1
            except Exception as error:  # noqa: BLE001 - one device must not stop the rest
                # No error text: it can hold the endpoint, which is a secret address.
                status = getattr(error, "status_code", None)
                log.warning("push failed: %s %s", type(error).__name__, status or "")
                count["failed"] += 1
        return count

    def tick(self) -> None:
        """Send what has come due. Only the scheduler thread calls this."""
        if not self.subscriptions():
            return  # nothing is marked, so a subscription made in time still gets them
        now = self._clock()
        old = _load(self._sent)
        sent = {key: mark for key, mark in old.items() if now - mark["at"] <= _KEEP_S}
        if sent != old:
            _save(self._sent, sent)
        since = _load(self._since).get("at")
        if since is None:  # the first look: earlier slots and overdue tasks are not news
            since = now
            _save(self._since, {"at": since})
        for at, name, payload in self._due(now, since):
            if 0 <= now - at <= _LATE_S:
                self._send_once(sent, at, name, payload)

    def _due(self, now: float, since: float) -> Iterator[tuple[float, str, dict]]:
        yield from _reminders(self._vault, now, since)
        for source in self.sources:
            try:
                items = list(source(now))
            except Exception as error:  # noqa: BLE001 - one source must not stop the rest
                log.error("could not check a push source: %s", type(error).__name__)
                continue
            yield from items

    def _send_once(self, sent: dict, at: float, name: str, payload: dict) -> None:
        key = hashlib.sha256(name.encode("utf-8", "surrogateescape")).hexdigest()
        mark = sent.get(key, {"at": at, "tries": 0, "done": False})
        if mark["done"]:
            return
        # Marked first: if the hub dies mid-send, a lost reminder beats a repeated one.
        sent[key] = mark | {"done": True}
        _save(self._sent, sent)
        count = self.deliver(payload)
        if count["sent"]:
            return
        tries = mark["tries"] + bool(count["failed"])
        sent[key] = mark | {"tries": tries, "done": tries >= MAX_TRIES}
        _save(self._sent, sent)
        if tries >= MAX_TRIES:
            log.error("gave up on a reminder after %d tries", tries)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("could not check the reminders")
            stop.wait(_EVERY_S)


def router(push: Push) -> APIRouter:
    def configured() -> None:
        if not push.enabled:
            raise HTTPException(503, "push is not configured")

    api = APIRouter(
        prefix="/app/v1/push", route_class=GuardedRoute, dependencies=[Depends(configured)]
    )

    @api.get("/key")
    def key() -> dict[str, str]:
        return {"key": push.public_key}

    @api.post("/subscribe", status_code=204)
    def subscribe(body: _Subscription) -> None:
        push.subscribe(body.model_dump())

    @api.delete("/subscribe", status_code=204)
    def unsubscribe(body: _Endpoint) -> None:
        push.unsubscribe(body.endpoint)

    @api.post("/test")
    def test() -> dict[str, int]:
        return push.deliver({"title": "Test notification", "path": "", "remind": "", "due": ""})

    return api
