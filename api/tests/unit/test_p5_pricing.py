from decimal import Decimal

import pytest

from casedesk.llm.client import Usage
from casedesk.llm.pricing import PRICES, list_price_usd, neurons

GEMMA = "@cf/google/gemma-4-26b-a4b-it"


def test_neurons_from_tokens_match_what_the_provider_really_counted() -> None:
    """Three live replies from 30 December 2026."""
    assert neurons(GEMMA, Usage(21, 6)) == pytest.approx(0.35455, abs=0.0001)
    assert neurons(GEMMA, Usage(67, 18)) == pytest.approx(1.1, abs=0.0001)
    assert neurons("@cf/openai/gpt-oss-120b", Usage(75, 25)) == pytest.approx(4.0909, abs=0.0001)


def test_the_providers_own_count_comes_first() -> None:
    assert neurons(GEMMA, Usage(21, 6, 5.5)) == 5.5
    assert neurons(GEMMA, Usage(21, 6, 0.0)) == 0


def test_list_price() -> None:
    assert list_price_usd(GEMMA, Usage(4000, 600)) == Decimal("0.00058")


def test_the_two_price_lists_agree() -> None:
    """The provider sells 1,000 neurons for $0.011."""
    for name, price in PRICES.items():
        for count, usd in ((price.neurons_in, price.usd_in), (price.neurons_out, price.usd_out)):
            assert count * 0.011 / 1000 == pytest.approx(float(usd), rel=0.02), name


def test_a_model_without_a_price_has_no_cost_to_give() -> None:
    with pytest.raises(KeyError):
        neurons("other", Usage(1))
