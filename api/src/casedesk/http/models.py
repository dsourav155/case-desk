"""The models for one request. What they cost is counted for its workspace and user."""

from fastapi import Request

from casedesk.db.usage import Meter
from casedesk.http.access import Access
from casedesk.llm.client import ChatModel, Embedder


def models(request: Request, access: Access) -> tuple[Embedder, ChatModel]:
    state = request.app.state
    meter = Meter(
        state.pool, state.app_cap, access.workspace.id, access.user.id, request.state.request_id
    )
    return meter.embedder(state.embedder), meter.chat(state.chat)
