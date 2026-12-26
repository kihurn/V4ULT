"""Images in notes: kept in an ``Attachments`` folder beside the note that shows them."""

import os
import threading
from itertools import count
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from v4ult_hub import vaultio
from v4ult_hub.dashboard_docs import DashboardDocs
from v4ult_hub.dashboard_models import Uploaded
from v4ult_hub.documents import entry_named, relative_path

MAX_BYTES = 15 * 1024 * 1024

_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
_SERVED = {*_TYPES, ".jpeg"}
# Taken off an uploaded name, so that the true extension replaces it.
_IMAGE_SUFFIXES = {*_SERVED, ".svg", ".heic", ".heif", ".bmp", ".tif", ".tiff", ".avif"}
_NAMING = threading.Lock()  # "no such name in any case" and the write are one step


def extension(data: bytes) -> str | None:
    """What the bytes are, whatever the name or header says; None if not served."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


def save(vault: Path, folder: str, name: str, data: bytes, suffix: str) -> str:
    """Write ``data`` in ``folder`` under a free name made from ``name``; its vault path."""
    stem, given = os.path.splitext(name)
    try:
        stem = vaultio.sanitize_name(stem if given.lower() in _IMAGE_SUFFIXES else name)
    except ValueError:
        stem = "image"
    directory = vault / folder
    with _NAMING:
        for number in count(1):
            leaf = f"{stem}{suffix}" if number == 1 else f"{stem} {number}{suffix}"
            if entry_named(directory, leaf) is None and vaultio.create_bytes(
                directory / leaf, data
            ):
                return f"{folder}/{leaf}"


def load(vault: Path, path: str) -> tuple[bytes, str]:
    """The image and its type. ``PermissionError`` if hidden or outside the vault."""
    rel = relative_path(path)
    root = vault.resolve()
    resolved = (vault / rel).resolve()
    if not resolved.is_relative_to(root):
        raise PermissionError(f"path outside the vault: {rel!r}")
    if any(part.startswith(".") for part in (*rel.split("/"), *resolved.relative_to(root).parts)):
        raise PermissionError(f"hidden path: {rel!r}")
    if PurePosixPath(rel).suffix.lower() in _SERVED and resolved.is_file():
        data = resolved.read_bytes()
        kind = extension(data)
        if kind:
            return data, _TYPES[kind]
    raise HTTPException(404, "no such image")


def router(route_class: type, vault: Path, docs: DashboardDocs) -> APIRouter:
    api = APIRouter(route_class=route_class)

    @api.get("/attachments/{path:path}")
    def read(path: str) -> Response:
        data, media_type = load(vault, path)
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"}
        return Response(data, media_type=media_type, headers=headers)

    # The raw stream: a body parameter would be read whole before any limit applied.
    @api.post("/attachments", status_code=201)
    async def upload(request: Request, folder: str = "", name: str = "") -> Uploaded:
        target = await run_in_threadpool(docs.attachment_folder, folder)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_BYTES:
                raise HTTPException(413, "file too large")
        suffix = extension(data)
        if not suffix:
            raise HTTPException(415, "not a png, jpeg, gif or webp image")
        path = await run_in_threadpool(save, vault, target, name, bytes(data), suffix)
        return Uploaded(path=path)

    return api
