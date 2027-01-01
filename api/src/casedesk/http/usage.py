"""What a workspace has used: answers, tokens, time, and what it would have cost."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from casedesk.core.envelope import Envelope, success
from casedesk.db.repo import Times, for_workspace
from casedesk.http.access import Access, Allow
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.request import RequestId

DAYS = 30

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/usage", tags=["usage"])


class TimesView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    median_ms: int = Field(description="Half were faster.")
    p95_ms: int = Field(description="95 of 100 were faster.")


class UsageView(BaseModel):
    today_neurons: int = Field(
        description="Counted today, with what is set aside for calls that are still running."
    )
    daily_neurons: int = Field(description="The most this workspace may use in a day.")
    resets_at: datetime
    days: int = Field(description="How far back everything below goes.")
    calls: int = Field(description="Every call of a model, for searching too.")
    answers: int = Field(description="Newly written ones. A saved answer shown again is free.")
    input_tokens: int
    output_tokens: int
    list_price_usd: float = Field(description="What the calls would have cost without free plans.")
    spent_usd: Literal[0] = Field(description="Only free allowances are used.")
    first_sentence: TimesView | None = Field(
        description="From the question to the first checked sentence. Null if there was none."
    )
    whole_answer: TimesView | None = Field(
        description="From an answer's first call of a model to the end of its last."
    )


def _view(times: Times | None) -> TimesView | None:
    return TimesView.model_validate(times) if times else None


@router.get("", summary="What was used", responses=errors(*IN_WORKSPACE, "FORBIDDEN"))
async def get_totals(
    request: Request,
    access: Annotated[Access, Depends(Allow("usage"))],
    request_id: RequestId,
) -> Envelope[UsageView]:
    """For owners. Only counts and times: no questions, and not who asked."""
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        today = await repo.get_allowance()
        used = await repo.get_usage(DAYS)
    view = UsageView(
        today_neurons=today.used,
        daily_neurons=today.limit,
        resets_at=today.resets_at,
        days=DAYS,
        calls=used.calls if used else 0,
        answers=used.answers if used else 0,
        input_tokens=used.input_tokens if used else 0,
        output_tokens=used.output_tokens if used else 0,
        list_price_usd=float(used.list_price_usd) if used else 0,
        spent_usd=0,
        first_sentence=_view(used.first_sentence) if used else None,
        whole_answer=_view(used.whole_answer) if used else None,
    )
    return success(view, request_id)
