"""Laptop preflight: Python can load sqlite-vec and SQLite has FTS5."""

import sqlite3
import sys

import sqlite_vec

conn = sqlite3.connect(":memory:")
conn.enable_load_extension(True)
sqlite_vec.load(conn)
conn.enable_load_extension(False)
print("python", sys.version.split()[0])
print("sqlite", sqlite3.sqlite_version)
print("vec_version", conn.execute("SELECT vec_version()").fetchone()[0])
fts5 = conn.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]
print("fts5", fts5)
sys.exit(0 if fts5 == 1 else 1)
