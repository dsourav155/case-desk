import pytest


@pytest.fixture(autouse=True, scope="session")
def no_internet() -> None:
    """The one place where tests may reach it. This replaces the rule for all other tests."""
