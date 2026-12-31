"""The hub's operations, shared by its front ends."""

import logging
import time
from collections.abc import Callable
from datetime import datetime

from va_contracts.hub import (
    HealthResponse,
    LexiconEntry,
    LexiconResponse,
    NoteResponse,
    ProfileResponse,
    SearchRequest,
    SearchResponse,
    WriteMemoryRequest,
    WriteMemoryResponse,
    validate_note_path,
)
from va_contracts.session import SessionIngest, SessionIngestResponse

from v4ult_hub import vaultio
from v4ult_hub.access_log import AccessLog
from v4ult_hub.autofile import Autofile
from v4ult_hub.calendar import ICloudCalendar
from v4ult_hub.cleanup import Cleanup
from v4ult_hub.config import HubSettings
from v4ult_hub.documents import DocumentWriter
from v4ult_hub.embed import Embedder, FastEmbedder
from v4ult_hub.inbox import Inbox
from v4ult_hub.indexer import Indexer
from v4ult_hub.lexicon import LexiconWriter, read_lexicon
from v4ult_hub.planner import Planner
from v4ult_hub.rerank import Reranker
from v4ult_hub.search import search
from v4ult_hub.sessions import ingest_session
from v4ult_hub.store import Store
from v4ult_hub.vault_layout import PROFILE
from v4ult_hub.writer import MemoryWriter

log = logging.getLogger(__name__)

_LEXICON_SOURCE = "rest/v1"  # the contract's lexicon route carries no source


class HubCore:
    def __init__(
        self,
        settings: HubSettings,
        store: Store,
        embedder: Embedder,
        indexer: Indexer,
        memory: MemoryWriter,
        documents: DocumentWriter,
        lexicon_writer: LexiconWriter,
        inbox: Inbox,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.store = store
        self.embedder = embedder
        self.indexer = indexer
        self.memory = memory
        self.documents = documents
        self.lexicon_writer = lexicon_writer
        self.inbox = inbox
        self._clock = clock
        self.access_log = AccessLog(settings.data_dir / "access.sqlite", clock)
        # Set by build() for a real hub; None (no re-ranking) in tests that wire a core by hand.
        self.reranker: Reranker | None = None
        from v4ult_hub.ask import asker_for
        from v4ult_hub.dashboard_api import cloud_for, organiser_for  # it imports this module
        from v4ult_hub.format import make_labeller

        # One of each: their locks make Clean up, Organise and the weekly pass take turns.
        self.labeller = make_labeller(settings)
        # With the hosted model set, Organise and Ask use it or no model at all. ``labeller``
        # stays for private notes and the fact check, which are never sent.
        self.cloud = cloud_for(settings)
        self.organiser = None if self.cloud else organiser_for(settings) or self.labeller
        self.asker = None if self.cloud else asker_for(settings)
        self.autofile = Autofile(settings, indexer, documents, embedder, clock)
        self.cleanup = Cleanup(
            settings,
            indexer,
            documents,
            clock,
            inbox,
            self.labeller if self.cloud else self.organiser,
            self.autofile,
        )
        self.calendar = ICloudCalendar.from_settings(settings, clock)
        self.planner = Planner(settings.data_dir / "planner.sqlite", self.calendar, clock)
        # The server points this at its watcher thread.
        self.watcher_alive: Callable[[], bool] = lambda: True

    @classmethod
    def build(
        cls,
        settings: HubSettings,
        embedder: Embedder | None = None,
        clock: Callable[[], float] = time.time,
    ) -> "HubCore":
        """Wire up one hub per ``data_dir``. Does not index: call ``indexer.sync``."""
        vault = settings.vault_path
        if settings.data_dir.resolve().is_relative_to(vault.resolve()):
            # Raw transcripts live in data_dir, and everything in the vault is synced.
            raise ValueError(f"data_dir must be outside the vault: {settings.data_dir}")
        vaultio.seed_vault(vault)
        real_models = embedder is None  # a test's stand-in embedder means no model downloads
        embedder = embedder or FastEmbedder(settings.embed_model)
        store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)

        def log_conflict(path: str) -> None:
            vaultio.append_conflict_line(vault, path, clock, indexer=indexer)

        indexer = Indexer(settings, store, embedder, on_conflict=log_conflict, clock=clock)
        memory = MemoryWriter(settings, store, indexer, clock)
        inbox = Inbox(settings.data_dir / "inbox.json", memory, clock)
        documents = DocumentWriter(settings, store, indexer, clock, queue=memory.queue)
        lexicon = LexiconWriter(settings, indexer, clock)
        core = cls(settings, store, embedder, indexer, memory, documents, lexicon, inbox, clock)
        if real_models:
            core.reranker = Reranker(settings.rerank_model)
            core.reranker.start()
        return core

    def search(self, req: SearchRequest) -> SearchResponse:
        return search(self.store, self.embedder, req, reranker=self.reranker)

    def get_note(self, path: str) -> NoteResponse:
        """From disk. ``ValueError`` for an unsafe path, ``OSError`` if it cannot be shown."""
        validate_note_path(path)
        note = self.documents.read(path)
        return NoteResponse(note_path=note.path, frontmatter=note.frontmatter, body=note.body)

    def profile(self) -> ProfileResponse:
        path = self.settings.vault_path / PROFILE
        note = self.documents.read(PROFILE)
        updated = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        return ProfileResponse(markdown=note.body, updated_at=updated)

    def lexicon(self) -> LexiconResponse:
        return LexiconResponse(entries=read_lexicon(self.settings.vault_path))

    def add_lexicon(self, entries: list[LexiconEntry]) -> int:
        """Returns how many rows were written; the rest are retried later."""
        written, pending = self.lexicon_writer.add_terms(entries, _LEXICON_SOURCE)
        if pending:
            log.info("%d lexicon term(s) pending, %d written", pending, written)
        return written

    def write_memory(self, req: WriteMemoryRequest) -> WriteMemoryResponse:
        return self.memory.apply(req.ops)

    def today(self) -> str:
        """The hub's local date, as other dated hub files carry it."""
        return datetime.fromtimestamp(self._clock()).date().isoformat()

    def ingest(self, req: SessionIngest) -> SessionIngestResponse:
        """``ValueError`` if the session id cannot be made into a filename."""
        return ingest_session(
            self.settings,
            self.memory,
            self.indexer,
            req,
            lexicon=self.lexicon_writer,
            clock=self._clock,
        )

    def health(self) -> HealthResponse:
        return HealthResponse(
            status="ok" if self.watcher_alive() and not self.indexer.conflicts() else "degraded",
            notes_indexed=self.store.count_notes(),
            embed_model=self.embedder.name,
        )
