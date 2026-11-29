"""The hub's tools over MCP (streamable HTTP): the same ``HubCore`` as REST.

Errors reach the agent as short fixed messages: never the text it sent.
"""

import errno
import json
import logging
import re
import traceback
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from va_contracts.hub import MemoryOp, WriteMemoryRequest

from v4ult_hub.access import AccessMiddleware
from v4ult_hub.core import HubCore
from v4ult_hub.search import search_core
from v4ult_hub.vault_models import (
    DocumentAppend,
    DocumentCheck,
    DocumentCreate,
    DocumentRef,
    VaultSearchRequest,
)

log = logging.getLogger(__name__)

_SURROGATE = re.compile("[\ud800-\udfff]")
_ECHOING = ("Parse error", "Validation error")  # the transport appends the input to these


def _has_surrogate(value: object) -> bool:
    pending = [value]
    while pending:  # a loop, so deep nesting cannot overflow the stack
        item = pending.pop()
        if isinstance(item, dict):
            pending += [*item.keys(), *item.values()]
        elif isinstance(item, list):
            pending += item
        elif isinstance(item, str) and _SURROGATE.search(item):
            return True
    return False


def _explain(tool: str, cause: BaseException | None) -> str:
    """What went wrong, in words that hold nothing the caller sent."""
    if isinstance(cause, ValidationError):
        # The first part of a location is the argument's own name; later parts may not be.
        names = sorted({str(error["loc"][0]) for error in cause.errors() if error["loc"]})
        return f"invalid arguments: {', '.join(names)}"
    if isinstance(cause, FileExistsError):
        return "already exists"
    if isinstance(cause, PermissionError):
        return "not allowed"
    if isinstance(cause, FileNotFoundError) or (
        isinstance(cause, OSError) and cause.errno == errno.ENAMETOOLONG
    ):
        return "not found"
    if isinstance(cause, ValueError):
        return "invalid request"
    # Frames and the type only: the exception's text can hold the input.
    frames = "".join(traceback.format_tb(cause.__traceback__)) if cause else ""
    log.error("tool %s failed: %s\n%s", tool, type(cause).__name__, frames)
    return "internal error"


class _HubServer(MCPServer):
    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        tool = self._tool_manager.get_tool(name)
        if tool is None:
            raise ToolError("unknown tool")
        # As the tool will see them: the SDK also parses JSON given as a string.
        if _has_surrogate(tool.fn_metadata.pre_parse_json(arguments)):
            raise ToolError("request text holds a lone surrogate")
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as error:
            raise ToolError(f"{name}: {_explain(name, error.__cause__)}") from None


def build_mcp(core: HubCore) -> MCPServer:
    mcp = _HubServer("v4ult-hub")
    documents = core.documents

    # Plain "def" throughout: the core blocks, so the SDK runs these on worker threads.
    @mcp.tool()
    def search_notes(
        query: str, k: int = 5, types: list[str] | None = None, expand_links: bool = False
    ) -> dict[str, Any]:
        """Search memory, sessions and documents. ``types`` filters by note type."""
        req = VaultSearchRequest(query=query, k=k, types=types, expand_links=expand_links)
        hits = search_core(
            core.store, core.embedder, req.query, req.k, req.types, req.folder, req.expand_links
        )
        fields = ("note_path", "heading", "text", "score", "via_link")  # no frontmatter: tokens
        return {"hits": [{field: getattr(hit, field) for field in fields} for hit in hits]}

    @mcp.tool()
    def get_note(note_path: str) -> dict[str, Any]:
        """Read one note: its frontmatter and body."""
        return core.get_note(note_path).model_dump(mode="json")

    @mcp.tool()
    def get_profile() -> str:
        """The user's profile as Markdown."""
        return core.profile().markdown

    @mcp.tool()
    def write_memory(ops: list[MemoryOp]) -> dict[str, Any]:
        """Add, replace or delete facts about people, places, preferences, events or the user."""
        return core.write_memory(WriteMemoryRequest(ops=ops)).model_dump(mode="json")

    @mcp.tool()
    def list_documents(
        folder: str | None = None,
        type: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Notes newest first. ``since`` and ``until`` are ISO dates."""
        return documents.list(folder, type, since, until, limit).model_dump(mode="json")

    @mcp.tool()
    def read_document(path: str) -> dict[str, Any]:
        """Read any note, with its checklist items."""
        return documents.read(DocumentRef(path=path).path).model_dump(mode="json")

    @mcp.tool()
    def create_document(
        folder: str,
        title: str,
        source: str,
        type: str | None = None,
        body: str = "",
        frontmatter: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a note in a folder such as Notes, Lists or Tasks. ``source`` names you."""
        req = DocumentCreate(
            folder=folder,
            title=title,
            type=type,
            body=body,
            frontmatter=frontmatter or {},
            source=source,
        )
        return documents.create(req).model_dump(mode="json")

    @mcp.tool()
    def append_to_document(
        path: str,
        source: str,
        # Not "str | None": the SDK would parse text that looks like a JSON list.
        text: str = "",
        items: list[str] | None = None,
    ) -> dict[str, Any]:
        """Append text, checklist items, or both. Items already present are skipped."""
        req = DocumentAppend(text=text or None, items=items or [], source=source)
        return documents.append(path, req).model_dump(mode="json")

    @mcp.tool()
    def check_item(path: str, item: str, done: bool, source: str) -> dict[str, Any]:
        """Tick or untick a checklist item, matched by its text."""
        req = DocumentCheck(item=item, done=done, source=source)
        return documents.check(path, req).model_dump(mode="json")

    @mcp.tool()
    def delete_document(path: str, source: str) -> dict[str, Any]:
        """Move a document to the vault's trash."""
        return documents.delete(path, source).model_dump(mode="json")

    return mcp


def _without_echo(app):
    """Cut the transport's protocol errors down to their fixed first words."""

    async def wrapped(scope, receive, send) -> None:
        held = []

        async def filtered(message) -> None:
            if message["type"] == "http.response.start" and message["status"] == 400:
                held.append(message)
            elif held and message["type"] == "http.response.body":
                held.append(message.get("body", b""))
                if not message.get("more_body", False):
                    start, body = held[0], _trimmed(b"".join(held[1:]))
                    headers = [h for h in start["headers"] if h[0].lower() != b"content-length"]
                    headers.append((b"content-length", b"%d" % len(body)))
                    await send(start | {"headers": headers})
                    await send({"type": "http.response.body", "body": body})
                    held.clear()
            else:
                await send(message)

        await app(scope, receive, filtered)

    return wrapped


def _trimmed(body: bytes) -> bytes:
    try:
        reply = json.loads(body)
        message = reply["error"]["message"]
        prefix = next(p for p in _ECHOING if message.startswith(p))
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return body
    reply["error"] = {"code": reply["error"]["code"], "message": prefix}
    return json.dumps(reply).encode()


def create_mcp_app(core: HubCore, token: str):
    """The MCP endpoint ``/mcp`` behind the hub's access rules, with no open path."""
    app = build_mcp(core).streamable_http_app(
        # Stateless: no sessions to lose on a restart, no open streams to hold up shutdown.
        stateless_http=True,
        json_response=True,
        # On a loopback bind the SDK also refuses every other Host header.
        host=core.settings.host,
    )
    return AccessMiddleware(
        _without_echo(app), core.settings.allowed_clients, token, open_paths=set()
    )
