"""What a model may do for one question. Decided by code, before anything is read.

Hostile text can talk a model into asking for something, but not add to what is allowed.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from casedesk.core.loop import Tool, ToolRefused
from casedesk.intake.read import clean

type Mode = Literal["documents", "assistant"]
type Run = Callable[[Any], Awaitable[int]]

SEARCH = "search_documents"
HUB_SEARCH = "hub_search"
OPEN_ITEM = "hub_get_item"
HUB_CHANGES = "hub_recent_changes"


def _tidy(text: str) -> str:
    text = " ".join(clean(text).split())
    if not text:
        raise ValueError("must not be blank")
    return text


# Workspace, user and limits are not here: they come from the request, never from the model.
class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Words(_Arguments):
    query: Annotated[str, AfterValidator(_tidy)] = Field(
        max_length=200, description="What to look for, in a few words."
    )


class Item(_Arguments):
    id: str = Field(min_length=1, max_length=64, description="An id from an earlier result.")


class Days(_Arguments):
    days: int = Field(ge=1, le=30, description="How many days to look back, from 1 to 30.")


@dataclass(frozen=True, slots=True)
class Rule:
    arguments: type[BaseModel]
    description: str


RULES: Mapping[str, Rule] = {
    SEARCH: Rule(Words, "Finds the passages of the documents that fit a few words best."),
    HUB_SEARCH: Rule(Words, "Finds live items, such as issues and articles, by a few words."),
    OPEN_ITEM: Rule(Item, "Opens one live item that an earlier result named."),
    HUB_CHANGES: Rule(Days, "Lists the live items that changed lately, newest first."),
}


class Policy:
    """Make a new one for every question."""

    def __init__(self, mode: Mode, *, hub: bool) -> None:
        names: Sequence[str] = ()
        if mode == "assistant":
            names = tuple(RULES) if hub else (SEARCH,)
        self.names = names
        # What the model has read can end up in a query, and the hub is another system. So with
        # the hub, the model that chooses is never shown the documents.
        self.shows_documents = not hub
        self.hub_ids: set[str] = set()  # that the hub named while answering this question

    @property
    def offered(self) -> list[dict[str, object]]:
        """The allowed tools, as the model is told about them."""
        return [_described(name, RULES[name]) for name in self.names]

    @property
    def offered_first(self) -> list[dict[str, object]]:
        """For the first choice. The documents were just searched, and nothing outside is known."""
        names = [name for name in self.names if name in (HUB_SEARCH, HUB_CHANGES)] or self.names
        return [_described(name, RULES[name]) for name in names]

    def tools(self, runs: Mapping[str, Run]) -> dict[str, Tool]:
        """Only what is allowed, whatever else is given. Each checks its arguments first."""
        tools = {name: Tool(RULES[name].arguments, runs[name]) for name in self.names}
        if OPEN_ITEM in tools:
            tools[OPEN_ITEM] = Tool(Item, self._only_named(runs[OPEN_ITEM]))
        return tools

    def _only_named(self, run: Run) -> Run:
        async def checked(item: Item) -> int:
            if item.id not in self.hub_ids:
                raise ToolRefused
            return await run(item)

        return checked


def _described(name: str, rule: Rule) -> dict[str, object]:
    fields = rule.arguments.model_json_schema()["properties"]
    told = {
        field: {"type": shape["type"], "description": shape["description"]}
        for field, shape in fields.items()
    }
    parameters = {
        "type": "object",
        "properties": told,
        "required": list(told),
        "additionalProperties": False,
    }
    function = {"name": name, "description": rule.description, "parameters": parameters}
    return {"type": "function", "function": function}
