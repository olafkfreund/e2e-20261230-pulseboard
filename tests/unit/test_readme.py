# AC#13: README.md explains how to install, start and test the service.
# Verify README.md mentions install, the start command and pytest, and that
# the CLI (pulseboard.__main__.main) parses documented options.
from pathlib import Path

import pytest

from pulseboard.__main__ import main


def _find_readme() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "README.md"
        if candidate.is_file():
            return candidate
    pytest.fail("README.md not found in any parent directory")


@pytest.fixture
def readme_text() -> str:
    return _find_readme().read_text(encoding="utf-8")


def test_readme_mentions_install(readme_text):
    assert "install" in readme_text.lower()


def test_readme_mentions_start_command(readme_text):
    assert "python -m pulseboard" in readme_text


def test_readme_mentions_pytest(readme_text):
    assert "pytest" in readme_text


def test_main_help_option_exits_zero(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0


def test_main_unknown_option_exits_nonzero():
    with pytest.raises(SystemExit) as exc:
        main(["--definitely-not-a-real-option"])
    assert exc.value.code != 0
