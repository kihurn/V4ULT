"""Staged memory writes: agents propose, the user accepts or rejects."""

import hashlib
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from fastapi.routing import APIRoute
from pydantic import BaseModel, TypeAdapter
from va_contracts.hub import MemoryOp

from .cleanup import Ids, Result, Results
from .writer import MemoryWriter


class Staged(BaseModel):
    id: str
    received_at: str  # ISO 8601 with offset
    op: MemoryOp


_FILE = TypeAdapter(list[Staged])
log = logging.getLogger(__name__)


def _op_id(op: MemoryOp) -> str:
    # source is left out so two agents proposing the same change share one entry
    return hashlib.sha256(op.model_dump_json(exclude={"source"}).encode()).hexdigest()[:16]


class Inbox:
    def __init__(self, path: Path, writer: MemoryWriter, clock=time.time):
        self.path, self.writer, self.clock = path, writer, clock
        self._lock = threading.Lock()

    def _load(self) -> list[Staged]:
        try:
            return _FILE.validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return []
        except ValueError:  # keep the bad bytes: starting empty must not overwrite them
            bad = self.path.with_name(f"{self.path.name}.corrupt-{int(self.clock())}")
            os.replace(self.path, bad)
            log.error("inbox file is unreadable; moved to %s and starting empty", bad)
            return []

    def _save(self, items: list[Staged]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(_FILE.dump_json(items))
        os.replace(tmp, self.path)

    def stage(self, ops: list[MemoryOp]) -> list[str]:
        with self._lock:
            items = self._load()
            have = {s.id for s in items}
            now = datetime.fromtimestamp(self.clock()).astimezone().isoformat()
            ids = []
            for op in ops:
                sid = _op_id(op)
                ids.append(sid)
                if sid not in have:
                    have.add(sid)
                    items.append(Staged(id=sid, received_at=now, op=op))
            self._save(items)
        return ids

    def pending(self) -> list[Staged]:
        with self._lock:
            return self._load()

    def accept(self, ids: list[str]) -> list[Result]:
        results, done = [], set()
        with self._lock:
            items = self._load()
            by_id = {s.id: s for s in items}
            for sid in dict.fromkeys(ids):  # one apply per id, first-seen order
                staged = by_id.get(sid)
                if staged is None:
                    results.append(Result(id=sid, status="stale", detail="no such staged change"))
                    continue
                try:
                    resp = self.writer.apply([staged.op])
                except Exception as error:  # noqa: BLE001 - keep the entry so the user can retry
                    results.append(Result(id=sid, status="failed", detail=str(error)))
                    continue
                done.add(sid)  # deferred ops sit in the writer's retry queue; skips are permanent
                if resp.skipped:
                    results.append(Result(id=sid, status="failed", detail="; ".join(resp.skipped)))
                elif resp.deferred:
                    detail = "queued; written when the note is free"
                    results.append(Result(id=sid, status="applied", detail=detail))
                else:
                    results.append(Result(id=sid, status="applied", detail=""))
            if done:
                self._save([s for s in items if s.id not in done])
        return results

    def reject(self, ids: list[str]) -> None:
        with self._lock:
            drop = set(ids)
            items = self._load()
            self._save([s for s in items if s.id not in drop])


class Pending(BaseModel):
    items: list[Staged]


def inbox_router(inbox: Inbox, route_class: type[APIRoute]) -> APIRouter:
    """``/inbox`` routes, for the dashboard's router."""
    api = APIRouter(prefix="/inbox", route_class=route_class)

    @api.get("")
    def pending() -> Pending:
        return Pending(items=inbox.pending())

    @api.post("/accept")
    def accept(body: Ids) -> Results:
        return Results(results=inbox.accept(body.ids))

    @api.post("/reject", status_code=204)
    def reject(body: Ids) -> None:
        inbox.reject(body.ids)

    return api
