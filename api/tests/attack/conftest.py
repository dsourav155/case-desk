from collections.abc import Callable, Iterator

import pytest

pytest.register_assert_rewrite("tests.attacks")  # so that a failure says what was wrong

from tests.attacks import Desk, open_desk


@pytest.fixture
def desk(address: Callable[[str], str]) -> Iterator[Desk]:
    with open_desk(address) as desk:
        yield desk
