"""What models cost. Read on 31 December 2026 from
https://developers.cloudflare.com/workers-ai/platform/pricing/

The provider counts in neurons; 10,000 a day are free. The list price is what the same tokens
would cost beyond that.
"""

from dataclasses import dataclass
from decimal import Decimal

from casedesk.llm.client import Usage

MILLION = 1_000_000


@dataclass(frozen=True)
class Price:
    """For a million tokens."""

    neurons_in: int
    neurons_out: int
    usd_in: Decimal
    usd_out: Decimal


PRICES = {
    "@cf/google/gemma-4-26b-a4b-it": Price(9_091, 27_273, Decimal("0.100"), Decimal("0.300")),
    "@cf/openai/gpt-oss-120b": Price(31_818, 68_182, Decimal("0.350"), Decimal("0.750")),
    "@cf/zai-org/glm-4.7-flash": Price(5_500, 36_400, Decimal("0.060"), Decimal("0.400")),
    "@cf/baai/bge-m3": Price(1_075, 0, Decimal("0.012"), Decimal(0)),
}


def neurons(model: str, usage: Usage) -> float:
    """The provider's own count if it gave one."""
    if usage.neurons is not None:
        return usage.neurons
    price = PRICES[model]
    return (
        usage.input_tokens * price.neurons_in + usage.output_tokens * price.neurons_out
    ) / MILLION


def list_price_usd(model: str, usage: Usage) -> Decimal:
    price = PRICES[model]
    return (usage.input_tokens * price.usd_in + usage.output_tokens * price.usd_out) / MILLION
