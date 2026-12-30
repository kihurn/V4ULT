from v4ult_hub.access_log import AccessLog

DAY = 86400


def rows(log, **kwargs):
    return [(row["id"], row["tool"]) for row in log.since(**kwargs)]


def add(log, tool, paths=()):
    log.record("read", tool, "agent", "alpha", list(paths))


def test_since_returns_oldest_first(tmp_path):
    log = AccessLog(tmp_path / "data" / "access.sqlite", lambda: 1000.0)
    for tool in "abcd":
        add(log, tool)
    assert rows(log, limit=2) == [(3, "c"), (4, "d")]  # the newest
    assert rows(log, after=1, limit=2) == [(2, "b"), (3, "c")]
    assert rows(log, after=4) == []


def test_a_row_holds_what_was_recorded_with_at_most_twenty_paths(tmp_path):
    log = AccessLog(tmp_path / "access.sqlite", lambda: 1000.0)
    add(log, "recall", [f"Notes/{n}.md" for n in range(30)])
    [row] = log.since()
    assert row == {
        "id": 1,
        "at": 1000.0,
        "kind": "read",
        "tool": "recall",
        "client": "agent",
        "project": "alpha",
        "paths": [f"Notes/{n}.md" for n in range(20)],
    }


def test_rows_older_than_90_days_are_removed_at_open_and_every_500_records(tmp_path):
    now = [0.0]
    path = tmp_path / "access.sqlite"
    log = AccessLog(path, lambda: now[0])
    add(log, "old")
    now[0] = 91 * DAY
    assert rows(AccessLog(path, lambda: now[0])) == []
    add(log, "older")
    now[0] += 91 * DAY
    for _ in range(498):  # the 500th record of this object
        add(log, "new")
    assert {row["tool"] for row in log.since(limit=500)} == {"new"}


def test_a_log_that_cannot_be_opened_is_off(tmp_path, caplog):
    (tmp_path / "access.sqlite").mkdir()
    log = AccessLog(tmp_path / "access.sqlite", lambda: 0.0)
    add(log, "recall")
    assert log.since() == []
    assert len(caplog.records) == 1


def test_a_failed_write_warns_once_and_carries_on(tmp_path, caplog):
    log = AccessLog(tmp_path / "access.sqlite", lambda: 0.0)
    add(log, "first")  # opens the file
    log._db.close()
    add(log, "a")
    add(log, "b")
    assert log.since() == []
    assert len([r for r in caplog.records if "record" in r.getMessage()]) == 1
