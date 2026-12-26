"""Bodies of the dashboard's ``/app/v1`` API."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class DocMeta(BaseModel):
    path: str
    title: str
    folder: str  # "" for the vault root
    modified: float
    version: str  # SHA-256 of the file's bytes, hex
    read_only: bool


class DocBody(BaseModel):
    path: str
    text: str
    version: str
    read_only: bool


class PutBody(BaseModel):
    text: str
    base_version: str | None  # None expects no file: this is how a note is created


class MoveBody(BaseModel):
    to: str
    base_version: str


class DeleteBody(BaseModel):
    base_version: str


class TickBody(BaseModel):
    done: bool
    base_version: str


class Conflict(BaseModel):
    """The 409 body: the note as it is now, or None if there is none to show."""

    detail: Literal["changed"] = "changed"
    current: DocBody | None


class Uploaded(BaseModel):
    path: str


class TrashEntry(BaseModel):
    id: str
    path: str  # where the note was
    title: str
    deleted_at: str  # ISO 8601 with offset


class RestoreBody(BaseModel):
    id: str


class Restored(BaseModel):
    path: str


class AskBody(BaseModel):
    question: str = Field(min_length=1)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("empty question")
        return value
