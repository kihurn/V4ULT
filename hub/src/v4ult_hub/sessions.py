"""Stores a finished voice session: raw transcript, summary note, facts and new terms.

Safe to repeat: facts and terms dedupe, and an existing session note is never rewritten.
"""

import glob
import hashlib
import logging
import time
from collections.abc import Callable

import yaml
from va_contracts.session import SessionIngest, SessionIngestResponse

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer
from v4ult_hub.lexicon import LexiconWriter, replace_file
from v4ult_hub.writer import MemoryWriter

log = logging.getLogger(__name__)


def ingest_session(
    settings: HubSettings,
    writer: MemoryWriter,
    indexer: Indexer,
    req: SessionIngest,
    *,
    lexicon: LexiconWriter,
    clock: Callable[[], float] = time.time,
) -> SessionIngestResponse:
    """``ValueError`` if the session id cannot be made into a filename."""
    vault = settings.vault_path
    stem = _stem(req.session_id)
    day = req.started_at.astimezone().date()  # a naive time is already local
    path = vaultio.safe_join(vault, f"Assistant/Sessions/{day:%Y/%m}", f"{stem}.md")
    transcript = vaultio.safe_join(settings.data_dir, "transcripts", f"{stem}.json")
    source = f"voice-session/{req.session_id}"

    replace_file(transcript, req.model_dump_json().encode("utf-8"))
    # Any month: a resend must find the note even if its start time differs.
    existing = sorted(vault.glob(f"Assistant/Sessions/*/*/{glob.escape(stem)}.md"))
    if existing:
        path = existing[0]
    else:
        head = yaml.safe_dump(
            {"type": "session", "date": day, "source": source},
            sort_keys=False,
            allow_unicode=True,
            width=10**9,
        )
        summary = req.summary.replace("\r\n", "\n").strip()
        text = f"---\n{head}---\n# Session {day}\n\n{summary}\n"
        # No grace check: with no expected hash this can only create, never overwrite.
        if vaultio.atomic_write(path, text, None, indexer, vault=vault):
            try:
                vaultio.append_changelog(
                    vault,
                    "create",
                    f"session/{stem}",
                    "session note",
                    source,
                    clock,
                    indexer=indexer,
                )
            except OSError:
                log.exception("wrote %s but could not log it", path)
        elif not path.is_file():
            raise OSError(f"session note not written: {path}")

    facts = writer.apply(req.facts)
    if facts.skipped:  # the response has no field for these
        log.warning("session %r skipped facts: %s", req.session_id, facts.skipped)
    lexicon.add_terms(req.new_terms, source)
    return SessionIngestResponse(
        session_note_path=path.relative_to(vault).as_posix(),
        facts_applied=facts.applied,
        facts_deferred=len(facts.deferred),
    )


def _stem(session_id: str) -> str:
    """The sanitized id, plus a hash if sanitizing changed it, so two ids never share a file."""
    stem = vaultio.sanitize_name(session_id)
    if stem == session_id:
        return stem
    return f"{stem}-{hashlib.sha256(session_id.encode()).hexdigest()[:8]}"
