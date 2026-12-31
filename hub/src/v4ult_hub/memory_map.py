"""The notes, the links between them and what agents just touched, for the dashboard's map."""

import asyncio
import hashlib
import json
import threading
import time

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from v4ult_hub.access_log import AccessLog
from v4ult_hub.store import Store

_POLL_S = 0.5
_MOST_WAIT_S = 20.0
_ROWS = 30


class MemoryMap:
    def __init__(self, store: Store, access: AccessLog) -> None:
        self._store = store
        self._access = access
        self._lock = threading.Lock()
        self._mark: int | None = None
        self._graph: tuple[str, list[str], list[tuple[int, int]]] = ("", [], [])

    def graph(self) -> tuple[str, list[str], list[tuple[int, int]]]:
        """``(version, note paths, links as pairs of positions)``; read again only after a write."""
        with self._lock:
            mark = self._store.changes()  # first: a write during the read is seen next time
            if mark != self._mark:
                notes, pairs = self._store.graph()
                at = {path: i for i, path in enumerate(notes)}
                links = sorted({tuple(sorted((at[a], at[b]))) for a, b in pairs})
                # Of the content: an edit that moves no link must not make the map start over.
                version = hashlib.sha256(json.dumps([notes, links]).encode()).hexdigest()[:16]
                self._mark, self._graph = mark, (version, notes, links)
            return self._graph

    def answer(self, version: str, after: int | None) -> dict:
        now, notes, links = self.graph()
        last = self._access.last()
        # An id from before the log was lost: there is nothing between it and now.
        rows = [] if after is not None and after >= last else self._access.since(after or 0, _ROWS)
        return {
            "version": now,
            "notes": None if version == now else notes,
            "links": None if version == now else links,
            "last": rows[-1]["id"] if rows else last,
            "access": rows,
        }

    def is_new(self, version: str, after: int | None) -> bool:
        return self.graph()[0] != version or self._access.last() != after


def map_router(memory_map: MemoryMap, closing, route_class) -> APIRouter:
    api = APIRouter(route_class=route_class)

    # "async", so a held request takes no worker thread from the others.
    @api.get("/map")
    async def get_map(version: str = "", after: int | None = None, wait: float = 0) -> dict:
        until = time.monotonic() + (min(wait, _MOST_WAIT_S) if wait > 0 else 0)  # NaN: no wait
        while time.monotonic() < until and not closing():
            if await run_in_threadpool(memory_map.is_new, version, after):
                break
            await asyncio.sleep(_POLL_S)
        return await run_in_threadpool(memory_map.answer, version, after)

    return api
