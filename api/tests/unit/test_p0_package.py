import tomllib
from pathlib import Path

import casedesk

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"


def test_version_matches_pyproject() -> None:
    project = tomllib.loads(PYPROJECT.read_text())["project"]
    assert casedesk.__version__ == project["version"]
