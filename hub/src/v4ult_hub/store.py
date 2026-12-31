"""SQLite index over parsed notes: FTS5 for keywords, sqlite-vec for vectors.

The index is disposable: the vault is the source of truth.
"""

import json
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import sqlite_vec

from v4ult_hub.notes import CHUNKER_VERSION, ParsedNote, fold_name, jsonable, link_stem

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_log = logging.getLogger(__name__)


@dataclass
class StoredChunk:
    id: int
    note_path: str
    heading_path: str
    text: str
    frontmatter: dict
    type: str | None
    links: list[str]


@dataclass
class NoteMeta:
    path: str
    title: str
    type: str | None
    created: str | None
    updated: str | None


def _iso(value: object) -> str | None:
    """An ISO date or datetime string, else None so it cannot break date filters."""
    value = jsonable(value)
    return value if isinstance(value, str) and _ISO_DATE.match(value) else None


def _folder_sql(column: str, folder: str) -> tuple[str, list[str]]:
    # Not LIKE: it ignores ASCII case and treats "_" and "%" as wildcards.
    prefix = folder.rstrip("/") + "/"
    return f"substr({column}, 1, length(?)) = ?", [prefix, prefix]


def _filters(types: list[str] | None, folder: str | None) -> tuple[list[str], list[str]]:
    where: list[str] = []
    params: list[str] = []
    if types is not None:
        where.append(f"n.type IN ({','.join('?' * len(types))})")
        params += types
    if folder:
        clause, values = _folder_sql("n.path", folder)
        where.append(clause)
        params += values
    return where, params


class Store:
    def __init__(self, db_path: Path, dim: int, embed_model: str) -> None:
        self._dim = dim
        self._embed_model = embed_model
        # One connection shared by the watcher, retry and request threads.
        self._lock = threading.RLock()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.enable_load_extension(True)
        sqlite_vec.load(self._db)
        self._db.enable_load_extension(False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    def _create_schema(self) -> None:
        self._db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        # Vectors from another model or size are useless, and vec0 has a fixed size.
        # meta keeps the old model until the next upsert, so the indexer can see the change.
        if (self.stored_embed_model(), self._meta("dim")) != (self._embed_model, str(self._dim)):
            for table in ("vec_chunks", "chunks_fts", "chunks", "notes", "links"):
                self._db.execute(f"DROP TABLE IF EXISTS {table}")
        self._db.executescript(f"""
            CREATE TABLE IF NOT EXISTS notes(
                path TEXT PRIMARY KEY, mtime REAL, frontmatter TEXT, type TEXT,
                stem TEXT,  -- casefolded
                folder TEXT, aliases TEXT, created TEXT, updated TEXT, title TEXT);
            CREATE INDEX IF NOT EXISTS notes_stem ON notes(stem);
            CREATE TABLE IF NOT EXISTS chunks(
                id INTEGER PRIMARY KEY, path TEXT, heading TEXT, text TEXT, links TEXT);
            CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path);
            CREATE TABLE IF NOT EXISTS links(source TEXT, stem TEXT, target TEXT);
            CREATE INDEX IF NOT EXISTS links_stem ON links(stem);
            CREATE INDEX IF NOT EXISTS links_source ON links(source);
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                heading, text, content='chunks', content_rowid='id',
                tokenize='unicode61 remove_diacritics 2');
            CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(
                embedding float[{int(self._dim)}]);
        """)
        # "dim" must describe the table just created, even if nothing is ever upserted.
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO meta VALUES ('dim', ?)", (str(self._dim),))
            # Rebuilt at every start from what the chunks hold: an index made before this
            # table, or touched by such a hub since, needs no re-embedding.
            self._db.execute("DELETE FROM links")
            for path, links in self._db.execute("SELECT path, links FROM chunks").fetchall():
                try:
                    self._add_links(path, json.loads(links))
                except (ValueError, TypeError, AttributeError):  # must not stop the hub
                    _log.warning("ignoring unreadable links of %r", path)

    def _add_links(self, source: str, targets: list[str]) -> None:
        if not isinstance(targets, list):
            raise TypeError("links are not a list")
        self._db.executemany(
            "INSERT INTO links VALUES (?,?,?)",
            [(source, link_stem(target), target) for target in targets],
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _meta(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def stored_embed_model(self) -> str | None:
        return self._meta("embed_model")

    def stored_chunker(self) -> str | None:
        """The chunker version the index was built with; None before chunker 2."""
        return self._meta("chunker")

    def upsert_note(self, note: ParsedNote, mtime: float, embeddings: list[list[float]]) -> None:
        path = PurePosixPath(note.note_path)
        folder = "" if str(path.parent) == "." else str(path.parent)
        row = (
            note.note_path,
            mtime,
            json.dumps(jsonable(note.frontmatter)),
            note.type,
            path.stem.casefold(),
            folder,
            json.dumps(note.aliases),
            _iso(note.frontmatter.get("created")),
            _iso(note.frontmatter.get("updated")),
            note.title or path.stem,
        )
        with self._lock, self._db:
            self._remove(note.note_path)
            self._db.execute("INSERT INTO notes VALUES (?,?,?,?,?,?,?,?,?,?)", row)
            for chunk, vector in zip(note.chunks, embeddings, strict=True):
                chunk_id = self._db.execute(
                    "INSERT INTO chunks(path, heading, text, links) VALUES (?,?,?,?)",
                    (note.note_path, chunk.heading_path, chunk.text, json.dumps(chunk.links)),
                ).lastrowid
                self._db.execute(
                    "INSERT INTO chunks_fts(rowid, heading, text) VALUES (?,?,?)",
                    (chunk_id, chunk.heading_path, chunk.text),
                )
                self._db.execute(
                    "INSERT INTO vec_chunks(rowid, embedding) VALUES (?,?)",
                    (chunk_id, sqlite_vec.serialize_float32(vector)),
                )
                self._add_links(note.note_path, chunk.links)
            self._db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('embed_model', ?)", (self._embed_model,)
            )
            self._db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('chunker', ?)", (CHUNKER_VERSION,)
            )

    def delete_note(self, note_path: str) -> None:
        with self._lock, self._db:
            self._remove(note_path)

    def _remove(self, note_path: str) -> None:
        # An external-content FTS table needs the old values to forget a row.
        self._db.execute(
            "INSERT INTO chunks_fts(chunks_fts, rowid, heading, text) "
            "SELECT 'delete', id, heading, text FROM chunks WHERE path = ?",
            (note_path,),
        )
        ids = self._db.execute("SELECT id FROM chunks WHERE path = ?", (note_path,)).fetchall()
        self._db.executemany("DELETE FROM vec_chunks WHERE rowid = ?", ids)
        self._db.execute("DELETE FROM chunks WHERE path = ?", (note_path,))
        self._db.execute("DELETE FROM links WHERE source = ?", (note_path,))
        self._db.execute("DELETE FROM notes WHERE path = ?", (note_path,))

    def _query(self, sql: str, params: list | tuple = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def fts_candidates(
        self, query: str, n: int, types: list[str] | None, folder: str | None = None
    ) -> list[int]:
        # Every token is quoted, so user text is never read as FTS5 syntax.
        match = " OR ".join(f'"{token}"' for token in re.findall(r"\w+", query))
        if not match:
            return []
        where, params = _filters(types, folder)
        sql = (
            "SELECT c.id FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
            "JOIN notes n ON n.path = c.path WHERE "
            + " AND ".join(["chunks_fts MATCH ?", *where])
            + " ORDER BY chunks_fts.rank LIMIT ?"
        )
        return [row[0] for row in self._query(sql, [match, *params, n])]

    def vec_candidates(
        self, vector: list[float], n: int, types: list[str] | None, folder: str | None = None
    ) -> list[int]:
        return [i for i, _ in self.vec_scored(vector, n, types, folder)]

    def vec_scored(
        self, vector: list[float], n: int, types: list[str] | None, folder: str | None = None
    ) -> list[tuple[int, float]]:
        """``(id, distance)`` nearest first."""
        sql = "SELECT rowid, distance FROM vec_chunks WHERE embedding MATCH ? AND k = ?"
        where, params = _filters(types, folder)
        if where:
            # Must restrict inside the KNN: filtering its result would return fewer than n.
            sql += (
                " AND rowid IN (SELECT c.id FROM chunks c JOIN notes n ON n.path = c.path WHERE "
                + " AND ".join(where)
                + ")"
            )
        blob = sqlite_vec.serialize_float32(vector)
        rows = self._query(sql + " ORDER BY distance", [blob, n, *params])
        return [(row[0], row[1]) for row in rows]

    def get_chunks(self, ids: list[int]) -> list[StoredChunk]:
        """Chunks in the order of ``ids``; unknown ids are skipped."""
        rows = self._query(
            "SELECT c.id, c.path, c.heading, c.text, n.frontmatter, n.type, c.links "
            "FROM chunks c JOIN notes n ON n.path = c.path "
            f"WHERE c.id IN ({','.join('?' * len(ids))})",
            ids,
        )
        found = {
            row[0]: StoredChunk(*row[:4], json.loads(row[4]), row[5], json.loads(row[6]))
            for row in rows
        }
        return [found[i] for i in ids if i in found]

    def first_chunk(self, note_path: str) -> StoredChunk | None:
        rows = self._query("SELECT min(id) FROM chunks WHERE path = ?", (note_path,))
        chunks = self.get_chunks([rows[0][0]])
        return chunks[0] if chunks else None

    def resolve_link(self, target: str) -> str | None:
        """Match by filename; a note at exactly the linked path wins over its namesakes."""
        rows = self._query(
            # shortcut: lower() folds ASCII only, so a non-ASCII folder must match case.
            "SELECT path FROM notes WHERE stem = ? "
            "ORDER BY lower(path) = lower(?) DESC, path LIMIT 1",
            (link_stem(target), target.lower().removesuffix(".md") + ".md"),
        )
        return rows[0][0] if rows else None

    def count_stem(self, stem: str) -> int:
        """How many notes, in any folder, have this filename."""
        return self._query("SELECT count(*) FROM notes WHERE stem = ?", (stem.casefold(),))[0][0]

    def note_meta(self, note_path: str) -> NoteMeta | None:
        rows = self._query(
            "SELECT path, title, type, created, updated FROM notes WHERE path = ?", (note_path,)
        )
        return NoteMeta(*rows[0]) if rows else None

    def links(self, note_path: str) -> list[str]:
        """The link targets of a note as typed, unique, in the order they appear."""
        rows = self._query("SELECT target FROM links WHERE source = ? ORDER BY rowid", (note_path,))
        return list(dict.fromkeys(row[0] for row in rows))

    def backlinks(self, note_path: str) -> list[str]:
        """Other notes holding a link that ``resolve_link`` sends to ``note_path``, sorted."""
        rows = self._query(
            "SELECT DISTINCT source, target FROM links WHERE stem = ? AND source != ? "
            "ORDER BY source",
            (PurePosixPath(note_path).stem.casefold(), note_path),
        )
        # Many links share a spelling: resolve each once.
        resolved = {target: self.resolve_link(target) for target in {t for _, t in rows}}
        return list(dict.fromkeys(s for s, target in rows if resolved[target] == note_path))

    def changes(self) -> int:
        """Rows written since this hub started: the same number means nothing was."""
        with self._lock:
            return self._db.total_changes

    def graph(self) -> tuple[list[str], list[tuple[str, str]]]:
        """Every note's path, sorted, and each link between two of them, by ``resolve_link``."""
        with self._lock:  # held throughout, so no link names a note that has just gone
            notes = [row[0] for row in self._query("SELECT path FROM notes ORDER BY path")]
            known = set(notes)
            rows = self._query("SELECT DISTINCT source, target FROM links")
            ends = {target: self.resolve_link(target) for target in {t for _, t in rows}}
        found = [(source, ends[target]) for source, target in rows if source in known]
        return notes, [(a, b) for a, b in found if b is not None and a != b]

    def resolve_entity(self, folder: str, name: str) -> str | None:
        """A note directly in ``folder`` named ``name``, else one listing it as an alias."""
        wanted = fold_name(name)
        rows = self._query(
            "SELECT path, stem, aliases FROM notes WHERE folder = ? ORDER BY path",
            (folder.rstrip("/"),),
        )
        # Folded here, not when indexing: rows already indexed hold names as typed.
        # A stable sort: the stem exactly as asked wins over its look-alikes.
        for path, stem, _ in sorted(rows, key=lambda row: row[1] != name.casefold()):
            if fold_name(stem) == wanted:
                return path
        for path, _, aliases in rows:
            if wanted in map(fold_name, json.loads(aliases)):
                return path
        return None

    def entity_notes(self, folders: list[str]) -> list[tuple[str, list[str]]]:
        """``(path, aliases)`` of the notes directly in ``folders``."""
        rows = self._query(
            f"SELECT path, aliases FROM notes WHERE folder IN ({','.join('?' * len(folders))}) "
            "ORDER BY path",
            folders,
        )
        return [(path, json.loads(aliases)) for path, aliases in rows]

    def list_notes(
        self,
        folder: str | None,
        type: str | None,
        since: str | None,
        until: str | None,
        limit: int,
    ) -> list[NoteMeta]:
        """Newest effective date first: the later of ``updated`` and the mtime's local date.

        An edit by hand or in the dashboard leaves ``updated`` as it was, so it alone would hide
        one. ``updated`` in the result is the effective date.
        ``since``/``until`` are inclusive; only their date part counts.
        """
        # The two-argument max() is NULL if either is.
        effective = (
            "max(COALESCE(substr(updated, 1, 10), ''), date(mtime, 'unixepoch', 'localtime'))"
        )
        where: list[str] = []
        params: list = []
        if folder:
            clause, values = _folder_sql("path", folder)
            where.append(clause)
            params += values
        for clause, value in (
            ("type = ?", type),
            (f"{effective} >= substr(?, 1, 10)", since),
            (f"{effective} <= substr(?, 1, 10)", until),
        ):
            if value is not None:
                where.append(clause)
                params.append(value)
        shown = f"CASE substr(updated, 1, 10) WHEN {effective} THEN updated ELSE {effective} END"
        sql = f"SELECT path, title, type, created, {shown} FROM notes"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY {effective} DESC, mtime DESC, path LIMIT ?"
        return [NoteMeta(*row) for row in self._query(sql, [*params, limit])]

    def note_mtimes(self) -> dict[str, float]:
        return dict(self._query("SELECT path, mtime FROM notes"))

    def count_notes(self) -> int:
        return self._query("SELECT count(*) FROM notes")[0][0]
