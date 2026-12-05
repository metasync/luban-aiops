from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SessionRecord(BaseModel):
    session_id: str
    user_id: str | None = None
    created_at: datetime
    status: str = "active"
    # SPEC-056 R-1: the birth entry the session belongs to — ``operation``
    # (Chat) or ``development`` (Studio). Written exactly once by the store's
    # create path and never reassigned: immutability has no API surface, so
    # this model is the only carrier of the value and the Pydantic default is
    # what keeps the ephemeral backends and pre-SPEC-056 rows correct with no
    # migration.
    session_type: Literal["operation", "development"] = "operation"
    # SPEC-022 R-1: server-minted title (first user turn, 80-char cap) and
    # last activity marker for workspace ordering; both stay optional so
    # pre-existing sessions and lightweight backends keep working.
    title: str | None = None
    last_active_at: datetime | None = None
    # SPEC-024 R-3: model id pinned on the session by the most recent
    # turn; null when the session never selected a model. Lives on the
    # session record so affinity survives restarts (Q-4).
    model: str | None = None
    # SPEC-081: backend-only export history, never part of the session wire model.
    plan_exports: list[dict] = Field(default_factory=list, exclude=True, repr=False)
    # SPEC-070: backend-only birth metadata, never inferred for legacy sessions.
    requester_namespace: str | None = Field(default=None, min_length=1, max_length=256, frozen=True)
    requester_sub: str | None = Field(default=None, min_length=1, max_length=256, frozen=True)

    @model_validator(mode="after")
    def _requester_pair(self) -> "SessionRecord":
        if (self.requester_namespace is None) != (self.requester_sub is None):
            raise ValueError("incomplete session requester")
        return self


class CreateSessionRequest(BaseModel):
    user_id: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    session_id: str | None = None
    user_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    request_id: str
    response: str
    status: str = "ok"
