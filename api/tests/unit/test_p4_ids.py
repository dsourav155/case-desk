import pytest

from casedesk.core.ids import is_id, new_id


def test_new_ids_are_ids() -> None:
    assert is_id(new_id())


@pytest.mark.parametrize(
    "text", ["", "0" * 25, "0" * 27, "0" * 26 + "\n", "o" * 26, "U" * 26, "0" * 25 + "\0"]
)
def test_other_text_is_not(text: str) -> None:
    assert not is_id(text)
