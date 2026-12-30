"""Bodies of the hub's own ``/vault/v1`` API (not part of Kira's contract)."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class DocumentCreate(BaseModel):
    folder: str
    title: str
    type: str | None = None
    body: str = ""
    frontmatter: dict[str, Any] = Field(default_factory=dict)
    source: str


class DocumentAppend(BaseModel):
    text: str | None = None
    items: list[str] = Field(default_factory=list)
    source: str


class DocumentCheck(BaseModel):
    item: str
    done: bool
    source: str


class DocumentRef(BaseModel):
    path: str


class ChecklistItem(BaseModel):
    text: str
    done: bool


class DocumentResponse(BaseModel):
    path: str
    frontmatter: dict[str, Any]
    body: str
    items: list[ChecklistItem]
    version: str  # hash of the bytes this text came from; ``replace`` takes it back


class ReplaceResult(BaseModel):
    path: str
    status: Literal["applied", "conflict", "busy"]
    version: str | None = None
    current: DocumentResponse | None = None  # on conflict


class DocumentMeta(BaseModel):
    path: str
    title: str
    type: str | None
    created: str | None
    updated: str | None


class DocumentList(BaseModel):
    documents: list[DocumentMeta]


class WriteResult(BaseModel):
    path: str
    status: Literal["applied", "deferred", "skipped"]
    reason: str | None = None


class VaultSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=5, ge=1, le=50)
    types: list[str] | None = None
    folder: str | None = None
    expand_links: bool = False


class RelatedNote(BaseModel):
    path: str
    title: str
    type: str | None
    snippet: str


class RelatedResponse(BaseModel):
    path: str
    links: list[RelatedNote]
    backlinks: list[RelatedNote]
    unresolved: list[str]


class DocumentOp(BaseModel):
    """One change to a document, as kept in the deferred queue."""

    action: Literal["create", "append", "check", "delete"]
    path: str
    source: str
    create: DocumentCreate | None = None
    append: DocumentAppend | None = None
    check: DocumentCheck | None = None
    # Delete only: the note's hash when the request arrived. None if there was no note yet.
    expected_hash: str | None = None
