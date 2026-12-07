import pytest
from va_contracts.hub import MemoryOp, WriteMemoryResponse

from v4ult_hub.inbox import Inbox


class FakeWriter:
    def __init__(self):
        self.applied: list[list[MemoryOp]] = []
        self.next_status = "applied"

    def apply(self, ops):
        self.applied.append(list(ops))
        if self.next_status == "applied":
            return WriteMemoryResponse(applied=len(ops), deferred=[], skipped=[])
        if self.next_status == "deferred":
            return WriteMemoryResponse(applied=0, deferred=["busy"] * len(ops), skipped=[])
        return WriteMemoryResponse(applied=0, deferred=[], skipped=["no"] * len(ops))


@pytest.fixture
def writer():
    return FakeWriter()


@pytest.fixture
def inbox(tmp_path, writer):
    return Inbox(tmp_path / "inbox.json", writer)


@pytest.fixture
def op():
    return MemoryOp(
        op="upsert", type="person", entity="Alex", fact="likes tea", source="claude-code"
    )


def test_stage_then_pending(inbox, op):
    (sid,) = inbox.stage([op])
    assert [s.id for s in inbox.pending()] == [sid]


def test_staging_the_same_op_twice_keeps_one(inbox, op):
    inbox.stage([op])
    inbox.stage([op.model_copy(update={"source": "codex"})])
    assert len(inbox.pending()) == 1


def test_accept_applies_through_the_writer(inbox, op, writer):
    (sid,) = inbox.stage([op])
    assert [r.status for r in inbox.accept([sid])] == ["applied"]
    assert writer.applied == [[op]] and inbox.pending() == []


def test_accept_drops_a_deferred_op(inbox, op, writer):
    writer.next_status = "deferred"  # the writer queues it and retries itself
    (sid,) = inbox.stage([op])
    (r,) = inbox.accept([sid])
    assert r.status == "applied" and r.detail == "queued; written when the note is free"
    assert inbox.pending() == [] and writer.applied == [[op]]


def test_accept_drops_a_skipped_op_as_failed(inbox, op, writer):
    writer.next_status = "skipped"
    (sid,) = inbox.stage([op])
    (r,) = inbox.accept([sid])
    assert r.status == "failed" and r.detail == "no" and inbox.pending() == []


def test_corrupt_file_is_kept_not_overwritten(tmp_path, op, writer):
    path = tmp_path / "inbox.json"
    path.write_bytes(b"{not json")
    box = Inbox(path, writer, clock=lambda: 1.7e9)
    assert box.pending() == []
    box.stage([op])
    assert (tmp_path / "inbox.json.corrupt-1700000000").read_bytes() == b"{not json"
    assert len(box.pending()) == 1


def test_reject_and_unknown_ids(inbox, op):
    (sid,) = inbox.stage([op])
    inbox.reject([sid])
    assert inbox.pending() == [] and inbox.accept([sid])[0].status == "stale"


def test_survives_restart(tmp_path, op, writer):
    Inbox(tmp_path / "inbox.json", writer).stage([op])
    assert len(Inbox(tmp_path / "inbox.json", writer).pending()) == 1


def test_accept_twice_in_one_call_applies_once(inbox, op, writer):
    (sid,) = inbox.stage([op])
    assert [r.status for r in inbox.accept([sid, sid])] == ["applied"]
    assert writer.applied == [[op]]


def test_inbox_routes(inbox, op):
    from fastapi import FastAPI
    from fastapi.routing import APIRoute
    from fastapi.testclient import TestClient

    from v4ult_hub.inbox import inbox_router

    app = FastAPI()
    app.include_router(inbox_router(inbox, APIRoute), prefix="/app/v1")
    web = TestClient(app)
    (sid,) = inbox.stage([op])
    (item,) = web.get("/app/v1/inbox").json()["items"]
    assert item["id"] == sid and item["op"]["fact"] == "likes tea"
    r = web.post("/app/v1/inbox/accept", json={"ids": [sid]})
    assert [x["status"] for x in r.json()["results"]] == ["applied"]
    assert web.get("/app/v1/inbox").json() == {"items": []}
    assert web.post("/app/v1/inbox/reject", json={"ids": ["nope"]}).status_code == 204
