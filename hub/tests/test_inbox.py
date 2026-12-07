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


@pytest.mark.parametrize("status", ["deferred", "skipped"])
def test_accept_keeps_an_op_that_was_not_written(inbox, op, writer, status):
    writer.next_status = status
    (sid,) = inbox.stage([op])
    assert inbox.accept([sid])[0].status == "failed" and len(inbox.pending()) == 1


def test_reject_and_unknown_ids(inbox, op):
    (sid,) = inbox.stage([op])
    inbox.reject([sid])
    assert inbox.pending() == [] and inbox.accept([sid])[0].status == "stale"


def test_survives_restart(tmp_path, op, writer):
    Inbox(tmp_path / "inbox.json", writer).stage([op])
    assert len(Inbox(tmp_path / "inbox.json", writer).pending()) == 1
